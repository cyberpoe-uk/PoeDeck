//@ pragma UseQApplication
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import QtQuick.Effects
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Services.Pipewire
import Quickshell.Services.SystemTray
import Quickshell.Services.UPower
import Quickshell.Wayland
import Quickshell.Widgets

ShellRoot {
    id: shell
    readonly property string root: Quickshell.env("POEDECK_ROOT")
    readonly property bool hyprland: (Quickshell.env("HYPRLAND_INSTANCE_SIGNATURE") || "").length > 0
    readonly property bool sway: (Quickshell.env("SWAYSOCK") || "").length > 0
    readonly property bool hasBrightness: Quickshell.env("POEDECK_HAS_BRIGHTNESS") === "1"
    readonly property var audio: Pipewire.defaultAudioSink ? Pipewire.defaultAudioSink.audio : null
    property var dashboard: ({})
    property var update: ({})
    property var packages: ({})
    property var profile: ({})
    property var notification: ({})
    property var swayWorkspaces: []
    property var barState: ({})
    property string barSnapshot: ""
    property string requestedProfile: ""
    property string profileError: ""
    readonly property var barPreferences: dashboard.barPreferences || ({})
    readonly property var groups: barPreferences.groups || ({
        left: ["workspaces"], center: ["dashboard", "poedeck-update", "clock", "now-playing"],
        right: ["notifications", "system-updates", "battery", "profile", "volume", "tray", "menu", "session-power"]
    })
    readonly property bool sleek: barPreferences.sleek === true
    readonly property int densityStep: barPreferences.density === "compact" ? -1
                                       : barPreferences.density === "spacious" ? 1 : 0
    readonly property var controlPalette: sleek ? Object.assign({}, palette, {sleek: true}) : palette
    readonly property int barHeight: barPreferences.height || 38
    readonly property int buttonSize: barPreferences.buttonSize || barPreferences.workspaceSize || 34
    readonly property int buttonHeight: Math.min(barHeight - 4, Math.max(sleek ? buttonSize : buttonSize - 4, Math.ceil(textSize * 1.5) + 4))
    readonly property int iconSize: Math.min(buttonHeight - 4, Math.round(buttonSize * (sleek ? .6 : .5)))
    readonly property int textSize: Math.min(barPreferences.textSize || 14, Math.floor((barHeight - 8) / 1.5))
    readonly property bool blurEnabled: hyprland || barPreferences.blur === true
    readonly property int frameBlurSize: barPreferences.blurSize || 0
    readonly property var laptopBatteries: UPower.devices.values.filter(device => device.isLaptopBattery && device.isPresent)
    readonly property var displayBattery: UPower.displayDevice
    readonly property var battery: laptopBatteries.length
                                   ? (displayBattery && displayBattery.isPresent ? displayBattery : laptopBatteries[0])
                                   : null
    // Runtime layer rules disappear when the compositor reloads its configuration.
    // Coalesce wallpaper palette updates and reloads before restoring the rule.
    readonly property string blurPalette: JSON.stringify(palette.wallpaperTop || []) + (palette.surface || "")
    onBlurEnabledChanged: if (hyprland && root) blurRefresh.restart()
    onFrameBlurSizeChanged: if (hyprland && root) blurRefresh.restart()
    onBlurPaletteChanged: if (hyprland && root && blurEnabled) blurRefresh.restart()
    Component.onCompleted: if (hyprland && root) blurRefresh.restart()
    Connections {
        target: shell.hyprland ? Hyprland : null
        function onRawEvent(event) {
            if (event.name === "configreloaded") {
                if (shell.blurEnabled) blurRefresh.restart()
            }
        }
    }
    Timer {
        id: blurRefresh
        interval: 250
        onTriggered: shell.actionBlur()
    }
    function actionBlur() {
        Quickshell.execDetached(["/usr/bin/python3", root + "/scripts/quicklauncher.py", "bar-blur",
                                blurEnabled ? "on" : "off"])
    }
    readonly property bool autoHide: barPreferences.autoHide === true
    readonly property var palette: barState.palette || ({})
    readonly property var workspaces: workspaceItems()
    signal profileApplied()

    function showButton(key) {
        return !(barPreferences.hidden || []).includes(key)
    }

    function buttonGroup(key) {
        return groups.left.includes(key) ? "left" : groups.center.includes(key) ? "center" : "right"
    }

    function buttonIndex(key) {
        return groups[buttonGroup(key)].indexOf(key)
    }

    function workspaceItems() {
        if (!hyprland && !sway)
            return []
        const state = barState.workspaces || {}
        const source = hyprland ? (state.items || []) : swayWorkspaces.map(item => ({
            key: item.num > 0 ? String(item.num) : "name:" + item.name,
            name: item.name, apps: [], focused: item.focused
        }))
        const items = new Map(source.map(item => [item.key, item]))
        for (let i = 1; i <= 5; i++) {
            const key = String(i)
            if (!items.has(key))
                items.set(key, {key: key, name: key, apps: []})
        }
        return Array.from(items.values()).sort((a, b) => {
            const first = Number(a.key)
            const second = Number(b.key)
            if (first > 0 && second > 0)
                return first - second
            if (first > 0 || second > 0)
                return first > 0 ? -1 : 1
            return a.name.localeCompare(b.name)
        })
    }

    function tint(surface, accent, amount, alpha) {
        return Qt.rgba(surface.r * (1 - amount) + accent.r * amount,
                       surface.g * (1 - amount) + accent.g * amount,
                       surface.b * (1 - amount) + accent.b * amount, alpha)
    }

    function setProfile(name) {
        if (profileChange.running || name === profile.name)
            return
        profileError = ""
        requestedProfile = name
        profileChange.running = true
    }
    property string clockTime: Qt.formatTime(new Date(), "HH:mm")
    property string clockDate: Qt.formatDate(new Date(), "dddd, d MMMM yyyy")

    function action(name) {
        Quickshell.execDetached(["/usr/bin/python3", root + "/scripts/quicklauncher.py", name])
    }

    function dashboardAction(name) {
        Quickshell.execDetached(["/usr/bin/python3", root + "/scripts/dashboard-control.py", "--root", root, name])
    }

    function parse(value, fallback) {
        try { return JSON.parse(value) } catch (error) { return fallback }
    }

    function trayPage(item) {
        const identity = String(item.id).toLowerCase()
        const icon = String(item.icon).toLowerCase()
        if (/blueman|bluetooth/.test(identity + " " + icon)) return "bluetooth"
        if (/networkmanager|nm-applet/.test(identity) || /nm-device|nm-signal|network-(wired|wireless|offline)/.test(icon))
            return "network"
        if (/^spotify([.-]|$)/.test(identity)) return "spotify"
        return "tray"
    }

    function trayIcon(item) {
        const page = trayPage(item)
        const icon = String(item.icon).toLowerCase()
        if (page === "bluetooth")
            return Qt.resolvedUrl(sleek ? "icons/lucide/bluetooth.svg" : "icons/bluetooth-symbolic.svg")
        if (page === "network") {
            if (/offline|disconnected|no-connection/.test(icon))
                return Qt.resolvedUrl(sleek ? "icons/lucide/wifi-off.svg" : "icons/network-offline-symbolic.svg");
            if (/wireless|wifi|wlan|signal/.test(icon))
                return Qt.resolvedUrl(sleek ? "icons/lucide/wifi.svg" : "icons/network-wireless-symbolic.svg");
            return Qt.resolvedUrl(sleek ? "icons/lucide/ethernet-port.svg" : "icons/network-wired-symbolic.svg");
        }
        return item.icon;
    }

    IpcHandler {
        target: "poedeck-bar"
        function status(): string {
            return JSON.stringify({
                screens: Quickshell.screens.length,
                sleek: shell.sleek, density: shell.barPreferences.density || "comfortable",
                buttonSize: shell.buttonSize, iconSize: shell.iconSize, textSize: shell.textSize, barHeight: shell.barHeight,
                workspaces: shell.workspaces.length,
                workspaceApps: shell.workspaces.map(item => ({key: item.key, apps: item.apps.length})),
                profile: shell.profile,
                trayItems: SystemTray.items.values.length,
                audio: shell.audio !== null
            })
        }
    }

    PwObjectTracker { objects: [Pipewire.defaultAudioSink] }

    Process {
        id: dashboardStatus
        command: ["/usr/bin/python3", shell.root + "/scripts/quicklauncher.py", "dashboard-status"]
        running: true
        stdout: StdioCollector { onStreamFinished: shell.dashboard = shell.parse(text, shell.dashboard) }
    }
    Process {
        id: notificationStatus
        command: ["/usr/bin/python3", shell.root + "/scripts/quicklauncher.py", "notification-status"]
        running: true
        stdout: StdioCollector { onStreamFinished: shell.notification = shell.parse(text, {}) }
    }
    Process {
        id: updateStatus
        command: ["/usr/bin/python3", shell.root + "/scripts/quicklauncher.py", "update-status"]
        running: true
        stdout: StdioCollector { onStreamFinished: shell.update = shell.parse(text, {}) }
    }
    Process {
        id: packageStatus
        command: ["/usr/bin/python3", shell.root + "/scripts/quicklauncher.py", "package-status"]
        running: true
        stdout: StdioCollector { onStreamFinished: shell.packages = shell.parse(text, {}) }
    }
    Process {
        id: profileStatus
        command: ["/usr/bin/python3", shell.root + "/scripts/quicklauncher.py", "profile-status"]
        running: true
        stdout: StdioCollector {
            onStreamFinished: {
                const profile = shell.parse(text, {})
                if (JSON.stringify(profile) !== JSON.stringify(shell.profile))
                    shell.profile = profile
            }
        }
    }
    Process {
        id: profileChange
        command: ["/usr/bin/python3", shell.root + "/scripts/quicklauncher.py", "profile-set", shell.requestedProfile]
        onExited: (code, status) => {
            const applied = code === 0 && status === 0
            shell.profileError = applied ? "" : "Could not apply power profile"
            if (applied) {
                shell.profile = {name: shell.requestedProfile, available: shell.profile.available}
                shell.profileApplied()
            }
            profileStatus.running = true
        }
    }
    Process {
        id: barStatus
        command: ["/usr/bin/python3", shell.root + "/scripts/quicklauncher.py", "bar-state"]
        running: true
        stdout: StdioCollector {
            onStreamFinished: {
                if (text.length && text !== shell.barSnapshot) {
                    shell.barSnapshot = text
                    const state = shell.parse(text, null)
                    if (state && state.workspaces)
                        shell.barState = state
                }
            }
        }
    }
    Process {
        id: swayStatus
        command: ["swaymsg", "-t", "get_workspaces", "-r"]
        running: shell.sway
        stdout: StdioCollector { onStreamFinished: shell.swayWorkspaces = shell.parse(text, []) }
    }
    Timer {
        interval: 1000
        running: true
        repeat: true
        onTriggered: {
            shell.clockTime = Qt.formatTime(new Date(), "HH:mm")
            shell.clockDate = Qt.formatDate(new Date(), "dddd, d MMMM yyyy")
            dashboardStatus.running = true
            updateStatus.running = true
            barStatus.running = true
            notificationStatus.running = true
            if (shell.sway)
                swayStatus.running = true
        }
    }
    Timer {
        interval: 5000
        running: true
        repeat: true
        onTriggered: profileStatus.running = true
    }
    Timer {
        interval: 300000
        running: true
        repeat: true
        onTriggered: packageStatus.running = true
    }

    Variants {
        model: Quickshell.screens
        Scope {
            id: screenScope
            required property var modelData
            readonly property var preferences: Object.assign({}, shell.barPreferences,
                shell.barPreferences.monitorOverrides?.[modelData.name] || {})
            readonly property int barHeight: preferences.height || shell.barHeight
            readonly property bool autoHide: preferences.autoHide === true

            // One glass surface owns the whole joined Frame. The GTK rail and
            // the top controls are transparent above it, so blur is applied once.
            PanelWindow {
                screen: screenScope.modelData
                anchors { top: true; bottom: true; left: true; right: true }
                exclusiveZone: -1
                WlrLayershell.namespace: "poedeck-quicklauncher"
                WlrLayershell.layer: WlrLayer.Bottom
                color: "transparent"
                mask: Region {}
                visible: panel.ownsRail && !panel.autoHide
                Canvas {
                    id: frameGlass
                    anchors.fill: parent
                    readonly property var palette: shell.palette
                    readonly property int railWidth: panel.rail.width || 0
                    readonly property bool rightSide: panel.rightJoin
                    readonly property int barHeight: panel.barHeight
                    readonly property real alpha: barBody.menuOpacity
                    readonly property int elbow: panel.elbow
                    onPaletteChanged: requestPaint()
                    onRailWidthChanged: requestPaint()
                    onRightSideChanged: requestPaint()
                    onBarHeightChanged: requestPaint()
                    onAlphaChanged: requestPaint()
                    onElbowChanged: requestPaint()
                    onWidthChanged: requestPaint()
                    onHeightChanged: requestPaint()
                    onVisibleChanged: requestPaint()
                    onPaint: {
                        const ctx = getContext("2d")
                        ctx.clearRect(0, 0, width, height)
                        if (!visible || railWidth <= 0) return
                        ctx.save()
                        if (rightSide) { ctx.translate(width, 0); ctx.scale(-1, 1) }
                        const r = elbow
                        ctx.beginPath()
                        ctx.moveTo(0, 0)
                        ctx.lineTo(width, 0)
                        ctx.lineTo(width, barHeight)
                        ctx.lineTo(railWidth + r, barHeight)
                        ctx.arcTo(railWidth, barHeight, railWidth, barHeight + r, r)
                        ctx.lineTo(railWidth, height)
                        ctx.lineTo(0, height)
                        ctx.closePath()
                        const fills = palette.fills || [palette.surface || "#211c2f"]
                        const gradient = palette.vertical
                            ? ctx.createLinearGradient(0, 0, 0, height)
                            : ctx.createLinearGradient(rightSide ? width : 0, 0, rightSide ? 0 : width, 0)
                        for (let i = 0; i < fills.length; i++) {
                            const c = Qt.color(fills[i])
                            gradient.addColorStop(i / Math.max(1, fills.length - 1), Qt.rgba(c.r, c.g, c.b, alpha))
                        }
                        ctx.fillStyle = gradient
                        ctx.fill()
                        ctx.restore()
                    }
                }
            }

            PanelWindow {
                screen: screenScope.modelData
                anchors { top: true; left: true; right: true }
                implicitHeight: screenScope.barHeight
                visible: !screenScope.autoHide
                exclusiveZone: screenScope.barHeight
                WlrLayershell.namespace: "poedeck-bar-reservation"
                WlrLayershell.layer: WlrLayer.Background
                color: "transparent"
                mask: Region {}
            }

            PanelWindow {
                id: panel
                readonly property var preferences: screenScope.preferences
                readonly property int barHeight: screenScope.barHeight
                readonly property bool autoHide: screenScope.autoHide
                readonly property int buttonSize: preferences.buttonSize || shell.buttonSize
                readonly property int textSize: Math.min(preferences.textSize || shell.textSize,
                    Math.floor((barHeight - 8) / 1.5))
                readonly property int buttonHeight: Math.min(barHeight - 4,
                    Math.max(shell.sleek ? buttonSize : buttonSize - 4, Math.ceil(textSize * 1.5) + 4))
                readonly property int iconSize: Math.min(buttonHeight - 4,
                    Math.round(buttonSize * (shell.sleek ? .6 : .5)))
                property real lastVolume: -1
                property real lastBrightness: -1
                screen: screenScope.modelData
                anchors { top: true; left: true; right: true }
                implicitHeight: panel.barHeight + elbow
                exclusiveZone: -1
                WlrLayershell.namespace: "poedeck-quicklauncher"
                WlrLayershell.layer: WlrLayer.Overlay
                color: "transparent"
                StatusOsd {
                    id: statusOsd
                    bar: panel
                    palette: shell.palette
                    surfaceAlpha: barBody.menuOpacity
                }
                Connections {
                    target: shell.audio
                    function onVolumeChanged() {
                        if (panel.lastVolume >= 0 && Math.abs(shell.audio.volume - panel.lastVolume) >= .009)
                            statusOsd.showLevel("Volume", shell.audio.volume)
                        panel.lastVolume = shell.audio.volume
                    }
                    function onMutedChanged() {
                        if (panel.lastVolume >= 0)
                            statusOsd.showLevel(shell.audio.muted ? "Muted" : "Volume", shell.audio.volume)
                    }
                }
                Process {
                    id: brightnessReader
                    command: ["/usr/bin/env", "brightnessctl", "-m"]
                    stdout: StdioCollector {
                        onStreamFinished: {
                            const match = text.match(/([0-9]+)%/)
                            if (!match) return
                            const amount = Number(match[1]) / 100
                            if (panel.lastBrightness >= 0 && Math.abs(amount - panel.lastBrightness) >= .01)
                                statusOsd.showLevel("Brightness", amount)
                            panel.lastBrightness = amount
                        }
                    }
                }
                Timer {
                    interval: 800
                    running: shell.hasBrightness
                    repeat: true
                    onTriggered: if (!brightnessReader.running) brightnessReader.running = true
                }
                readonly property color accentStart: shell.palette.start || "#7886be"
                readonly property color accentEnd: shell.palette.end || "#933e9e"
                function linear(channel) {
                    return channel <= .04045 ? channel / 12.92 : Math.pow((channel + .055) / 1.055, 2.4)
                }

                function controlInk(key) {
                    const group = shell.buttonGroup(key)
                    const zone = group === "left" ? 0 : group === "right" ? 2 : 1
                    const wall = Qt.color(shell.palette.wallpaperTop?.[zone] || shell.palette.surface || "#211c2f")
                    const stops = shell.palette.fills || [accentStart, accentEnd]
                    const at = (shell.palette.vertical ? .5 : .1 + zone * .4) * (stops.length - 1)
                    const fill = shell.tint(Qt.color(stops[Math.floor(at)]), Qt.color(stops[Math.ceil(at)]), at % 1, 1)
                    const behind = shell.tint(wall, Qt.color(shell.palette.surface || "#211c2f"),
                                              shell.barState.dashboardOpacity || 0, 1)
                    const bg = shell.tint(behind, fill, barBody.backgroundOpacity, 1)
                    const luminance = .2126 * linear(bg.r) + .7152 * linear(bg.g) + .0722 * linear(bg.b)
                    // Choose the larger of the black and white contrast ratios.
                    return luminance > .179 ? "#000000" : "#ffffff"
                }

                function section(key) {
                    const position = shell.buttonGroup(key)
                    return position === "left" ? leftControls : position === "center" ? centerControls : rightControls
                }

                readonly property var rail: shell.barState.rail || ({})
                readonly property bool ownsRail: !!rail.side && (Quickshell.screens.length === 1 || rail.monitor === screen.name)
                readonly property bool leftJoin: ownsRail && rail.side === "left"
                readonly property bool rightJoin: ownsRail && rail.side === "right"
                readonly property int elbow: ownsRail ? rail.shoulder || 0 : 0
                readonly property bool overlayJoin: ownsRail && panel.autoHide && revealed
                onOverlayJoinChanged: {
                    if (ownsRail)
                        shell.action(overlayJoin ? "bar-show" : "bar-hide")
                }
                property bool revealed: false
                readonly property bool barVisible: !panel.autoHide || revealed

                function queueHide() {
                    if (panel.autoHide && !barHover.hovered && !edgeHover.hovered &&
                        !quickMenu.visible)
                        hideTimer.restart()
                    else
                        hideTimer.stop()
                }

                mask: Region { item: panel.barVisible ? barBody : revealStrip }

                Timer {
                    id: hideTimer
                    interval: 450
                    onTriggered: panel.revealed = false
                }

                Item {
                    id: revealStrip
                    anchors { top: parent.top; left: parent.left; right: parent.right }
                    height: 3
                    visible: panel.autoHide
                    HoverHandler {
                        id: edgeHover
                        blocking: false
                        onHoveredChanged: {
                            if (hovered)
                                panel.revealed = true
                            panel.queueHide()
                        }
                    }
                }

                Connections {
                    target: shell
                    function onAutoHideChanged() {
                        if (panel.autoHide) {
                            panel.revealed = barHover.hovered || quickMenu.visible
                            panel.queueHide()
                        } else {
                            hideTimer.stop()
                        }
                    }
                }

                RailCorner {
                    visible: panel.barVisible && panel.elbow > 0 && panel.autoHide
                    width: panel.elbow + 1
                    height: width
                    x: panel.leftJoin ? panel.rail.width - 1 : panel.width - (panel.rail.width || 0) - panel.elbow
                    y: panel.barHeight - 1
                    mirrorSide: panel.rightJoin
                    readonly property bool last: panel.rightJoin || shell.palette.vertical === true
                    readonly property var fills: shell.palette.fills || [shell.palette.surface || "#211c2f"]
                    fillColor: shell.palette.joinColor || fills[last ? fills.length - 1 : 0]
                    edgeColor: barEdge.colors[last ? barEdge.colors.length - 1 : 0]
                    topAlpha: barFill.alpha
                    topEdge: barEdge.visible ? barEdge.strokeOpacity : 0
                }

                Item {
                    anchors.fill: barBody
                    clip: true
                    visible: barBody.visible && !shell.hyprland && shell.blurEnabled &&
                             !!shell.palette.blurWallpaper && shell.barPreferences.blurSize > 0
                    Image {
                        source: parent.visible ? shell.palette.blurWallpaper : ""
                        asynchronous: true
                        smooth: true
                        x: -barBody.x
                        width: panel.screen.width
                        height: panel.screen.height
                        fillMode: Image.PreserveAspectCrop
                        sourceSize.width: Math.max(2, width / (2 * (shell.barPreferences.blurSize || 1)))
                    }
                }

                Rectangle {
                    id: barBody
                    // Compact the gaps on small displays without moving the centre group.
                    readonly property int baseGap: shell.sleek ? Math.round(Math.max(4, Math.min(14, (width - 960) / 48))) : 4
                    readonly property int extra: shell.densityStep > 0 && width < 1200 ? 0 : shell.densityStep
                    readonly property int gap: Math.max(2, baseGap + extra * (shell.sleek ? 5 : 3))
                    readonly property int inset: (shell.sleek ? Math.min(16, 6 + baseGap) : 10) + 4 * extra
                    readonly property int itemGap: (shell.sleek ? 6 : 4) + 2 * extra
                    visible: panel.barVisible
                    HoverHandler {
                        id: barHover
                        blocking: false
                        onHoveredChanged: panel.queueHide()
                    }
                    x: panel.leftJoin ? 0 : panel.rightJoin ? parent.width - width : Math.round((parent.width - width) / 2)
                    readonly property int leftInset: panel.leftJoin ? panel.rail.width + panel.elbow : radius
                    readonly property int rightInset: panel.rightJoin ? panel.rail.width + panel.elbow : radius
                    bottomLeftRadius: panel.leftJoin ? 0 : radius
                    bottomRightRadius: panel.rightJoin ? 0 : radius
                    width: Math.round(parent.width * (panel.preferences.width || 100) / 100)
                    height: panel.barHeight
                    radius: Math.min(height / 2, shell.palette.systemRadius ?? shell.barPreferences.rounding ?? 0)
                    readonly property real backgroundOpacity: (shell.palette.style?.bar ?? panel.preferences.opacity ?? 88) / 100
                    readonly property real menuOpacity: shell.hyprland && shell.blurEnabled
                        ? Math.max(.03, backgroundOpacity) : backgroundOpacity

                    gradient: SurfaceGradient {
                        id: barFill
                        palette: shell.palette
                        // Hyprland skips pixels at or below the layer rule's .02 alpha cutoff.
                        alpha: panel.ownsRail && !panel.autoHide ? 0 : barBody.menuOpacity
                        Behavior on alpha { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                    }

                    MouseArea {
                        anchors.fill: parent
                        acceptedButtons: Qt.RightButton
                        onPressed: event => {
                            for (const group of [leftControls, centerControls, rightControls]) {
                                for (const control of group.children) {
                                    if (control.visible && control.contains(control.mapFromItem(barBody, event.x, event.y))) {
                                        event.accepted = false
                                        return
                                    }
                                }
                            }
                            const point = barBody.mapToItem(null, event.x, event.y)
                            quickMenu.openAt(point.x, point.y)
                        }
                    }

                    GridLayout {
                        id: leftControls
                        anchors.left: parent.left
                        anchors.leftMargin: barBody.inset
                        anchors.verticalCenter: parent.verticalCenter
                        rows: 1
                        columnSpacing: barBody.gap
                    }
                    GridLayout {
                        id: centerControls
                        anchors.centerIn: parent
                        rows: 1
                        columnSpacing: barBody.gap
                    }
                    GridLayout {
                        id: rightControls
                        anchors.right: parent.right
                        anchors.rightMargin: barBody.inset
                        anchors.verticalCenter: parent.verticalCenter
                        rows: 1
                        columnSpacing: barBody.gap
                    }

                    Canvas {
                        id: barEdge
                        anchors.fill: parent
                        readonly property real railSpan: panel.ownsRail ? panel.rail.width * (panel.leftJoin ? 1 : -1) : 0
                        readonly property int elbow: panel.elbow
                        onElbowChanged: requestPaint()
                        onRailSpanChanged: requestPaint()
                        readonly property real joinWidth: quickMenu.visible && quickMenu.connected ? quickMenu.width : 0
                        readonly property real joinX: quickMenu.joinX
                        onJoinWidthChanged: requestPaint()
                        onJoinXChanged: if (joinWidth) requestPaint()
                        visible: shell.barPreferences.edgeHighlight !== false
                        readonly property var colors: shell.palette.stops || [panel.accentStart, panel.accentEnd]
                        readonly property bool vertical: shell.palette.vertical === true
                        readonly property real rounding: barBody.radius
                        readonly property real strokeOpacity: shell.barPreferences.transparentBorder
                                                              ? barBody.backgroundOpacity : 1
                        onStrokeOpacityChanged: requestPaint()
                        onColorsChanged: requestPaint()
                        onVerticalChanged: requestPaint()
                        onRoundingChanged: requestPaint()
                        onWidthChanged: requestPaint()
                        onHeightChanged: requestPaint()
                        onVisibleChanged: requestPaint()
                        onPaint: {
                            const ctx = getContext("2d")
                            ctx.clearRect(0, 0, width, height)
                            if (!visible)
                                return
                            const stroke = ctx.createLinearGradient(0, 0, vertical ? 0 : width, vertical ? height : 0)
                            ctx.globalAlpha = strokeOpacity
                            colors.forEach((color, i) => stroke.addColorStop(i / (colors.length - 1), color))
                            ctx.strokeStyle = stroke
                            ctx.lineWidth = 1
                            ctx.beginPath()
                            if (railSpan && !rounding) {
                                // Screen edges need no frame. Keep an exposed end on shorter bars.
                                const left = railSpan > 0
                                const end = left ? width : 0
                                const y = height - .5
                                if (width < panel.width) {
                                    const x = left ? width - .5 : .5
                                    ctx.moveTo(x, 0)
                                    ctx.lineTo(x, y)
                                } else {
                                    ctx.moveTo(end, y)
                                }
                                ctx.lineTo(left ? railSpan + elbow : width + railSpan - elbow, y)
                            } else if (railSpan) {
                                // Mirror the open path for a right-hand rail.
                                ctx.save()
                                if (railSpan < 0) {
                                    ctx.translate(width, 0)
                                    ctx.scale(-1, 1)
                                }
                                const r = Math.max(0, rounding - .5)
                                const w = width - .5, h = height - .5
                                ctx.moveTo(.5, height)
                                ctx.lineTo(.5, r + .5)
                                ctx.arcTo(.5, .5, r + .5, .5, r)
                                ctx.lineTo(w - r, .5)
                                ctx.arcTo(w, .5, w, r + .5, r)
                                ctx.lineTo(w, h - r)
                                ctx.arcTo(w, h, w - r, h, r)
                                ctx.lineTo(Math.abs(railSpan) + elbow, h)
                                ctx.restore()
                            } else if (rounding > 0)
                                ctx.roundedRect(.5, .5, width - 1, height - 1, rounding, rounding)
                            else
                                ctx.rect(.5, .5, width - 1, height - 1)
                            ctx.stroke()
                            if (joinWidth > 0)
                                ctx.clearRect(joinX, height - 1, joinWidth, 1)
                        }
                    }
                }

                QuickMenu {
                    id: quickMenu
                    blurEnabled: shell.hyprland && shell.blurEnabled
                    onVisibleChanged: panel.queueHide()
                    bar: panel
                    barSurface: barBody
                    sleek: shell.sleek
                    densityStep: shell.densityStep
                    edgeAlpha: barEdge.visible ? barEdge.strokeOpacity : 0
                    hyprland: shell.hyprland
                    root: shell.root
                    profile: shell.profile
                    profileError: shell.profileError
                    profileBusy: profileChange.running
                    palette: shell.palette
                    onProfileRequested: name => shell.setProfile(name)
                }

                Connections {
                    target: shell
                    function onProfileApplied() {
                        if (quickMenu.page === "profiles" || quickMenu.page === "power")
                            quickMenu.close()
                    }
                }

                Flickable {
                    id: workspaceStrip
                    parent: panel.section("workspaces")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("workspaces")
                    visible: shell.showButton("workspaces")
                    Layout.preferredHeight: panel.barHeight
                    Layout.preferredWidth: Math.min(workspaceRow.width, barBody.width * .36)
                    contentWidth: workspaceRow.width
                    contentHeight: height
                    flickableDirection: Flickable.HorizontalFlick
                    boundsBehavior: Flickable.StopAtBounds
                    clip: true

                    WheelHandler {
                        onWheel: event => {
                            const delta = event.angleDelta.x || event.angleDelta.y
                            workspaceStrip.contentX = Math.max(0, Math.min(workspaceStrip.contentWidth - workspaceStrip.width,
                                                                          workspaceStrip.contentX - delta / 2))
                        }
                    }

                    Row {
                        id: workspaceRow
                        visible: shell.showButton("workspaces")
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: barBody.itemGap

                        Repeater {
                            model: shell.workspaces
                            delegate: WorkspaceButton {
                                required property var modelData
                                text: modelData.name
                                apps: modelData.key === "1" && shell.hyprland && shell.dashboard.class === "on"
                                      ? [{name: "PoeDeck", icon: shell.root + (selected ? "/workspace-logo-dark.png" : "/workspace-logo-light.png")}]
                                      : modelData.apps
                                iconLimit: shell.barPreferences.workspaceIconLimit || 0
                                workspaceStyle: shell.barPreferences.workspaceStyle || "classic"
                                showApps: shell.barPreferences.appIcons !== false
                                buttonSize: panel.buttonSize
                                textSize: panel.textSize
                                maximumHeight: panel.barHeight - 4
                                selected: shell.hyprland
                                          ? modelData.key === (shell.barState.workspaces || {}).active
                                          : !!modelData.focused
                                poePalette: shell.controlPalette
                                foreground: panel.controlInk("workspaces")
                                onHoveredChanged: {
                                    if (hovered) workspacePreview.open(modelData, this)
                                    else if (workspacePreview.trigger === this) workspacePreview.scheduleClose()
                                }
                                onClicked: {
                                    if (shell.hyprland)
                                        Quickshell.execDetached(["/usr/bin/python3", shell.root + "/scripts/desktop.py",
                                                                "workspace", modelData.key])
                                    else
                                        Quickshell.execDetached(["swaymsg", "workspace", JSON.stringify(modelData.name)])
                                }
                            }
                        }
                    }
                }

                WorkspacePreview {
                    id: workspacePreview
                    bar: panel
                    palette: shell.palette
                    surfaceAlpha: barBody.menuOpacity
                }

                BarButton {
                    buttonSize: panel.buttonSize
                    textSize: panel.textSize
                    maximumHeight: panel.barHeight - 4
                    poePalette: shell.controlPalette
                    flat: true
                    foreground: panel.controlInk("dashboard")
                    parent: panel.section("dashboard")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("dashboard")
                    visible: shell.showButton("dashboard")
                    iconName: "video-display-symbolic"
                    selected: shell.dashboard.class === "on"
                    explanation: shell.dashboard.tooltip || "Toggle PoeDeck"
                    onClicked: shell.dashboardAction("toggle")
                }
                BarButton {
                    buttonSize: panel.buttonSize
                    textSize: panel.textSize
                    maximumHeight: panel.barHeight - 4
                    poePalette: shell.controlPalette
                    flat: true
                    id: maintenanceButton
                    foreground: panel.controlInk("poedeck-update")
                    parent: panel.section("poedeck-update")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("poedeck-update")
                    visible: shell.showButton("poedeck-update")
                    iconName: "view-refresh-symbolic"
                    text: shell.update.class === "running" ? (shell.update.text || "").trim() : ""
                    readonly property bool updating: shell.update.class === "running"
                    selected: updating || (quickMenu.visible && quickMenu.page === "maintenance")
                    explanation: updating ? shell.update.tooltip : "Reload or update PoeDeck"
                    onClicked: if (!updating) quickMenu.toggle("maintenance", maintenanceButton)
                }
                ClockCapsule {
                    id: clockCapsule
                    parent: panel.section("clock")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("clock")
                    visible: shell.showButton("clock")
                    time: shell.clockTime
                    date: shell.clockDate
                    ink: panel.controlInk("clock")
                    palette: shell.controlPalette
                    textSize: panel.textSize
                    buttonSize: panel.buttonSize
                    barHeight: panel.barHeight
                    showMedia: visible && shell.barPreferences.nowPlaying !== false
                    availableWidth: {
                        // Measure siblings only, so the capsule never feeds its size back into the limit.
                        let free = barBody.width - 2 * (barBody.inset + barBody.gap)
                        if (parent === centerControls)
                            free -= 2 * Math.max(leftControls.implicitWidth, rightControls.implicitWidth)
                        else
                            free = (free - centerControls.implicitWidth) / 2
                        for (const item of parent.children) {
                            if (item !== clockCapsule && item.visible)
                                free -= (item === workspaceStrip ? item.Layout.preferredWidth : item.implicitWidth) + barBody.gap
                        }
                        return Math.max(0, free)
                    }
                }
                MediaCapsule {
                    id: mediaCapsule
                    parent: panel.section("now-playing")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("now-playing")
                    Layout.leftMargin: 12
                    root: shell.root
                    palette: shell.controlPalette
                    ink: panel.controlInk("now-playing")
                    textSize: panel.textSize
                    barHeight: panel.barHeight
                    maxWidth: Math.max(220, Math.min(420, barBody.width * .32))
                    visible: shell.barPreferences.nowPlaying !== false && shell.showButton("now-playing") && !!player
                    onClicked: quickMenu.toggle("media", mediaCapsule)
                }
                BarButton {
                    buttonSize: panel.buttonSize
                    textSize: panel.textSize
                    maximumHeight: panel.barHeight - 4
                    poePalette: shell.controlPalette
                    flat: true
                    foreground: panel.controlInk("notifications")
                    parent: panel.section("notifications")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("notifications")
                    visible: shell.showButton("notifications")
                    iconName: "preferences-system-notifications-symbolic"
                    text: shell.notification.count > 0 ? String(shell.notification.count) : ""
                    selected: !!shell.notification.dnd
                    explanation: shell.notification.dnd ? "Notifications · Do not disturb" : "Notifications"
                    onClicked: shell.action("notifications")
                }
                BarButton {
                    buttonSize: panel.buttonSize
                    textSize: panel.textSize
                    maximumHeight: panel.barHeight - 4
                    poePalette: shell.controlPalette
                    flat: true
                    parent: panel.section("system-updates")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("system-updates")
                    visible: shell.showButton("system-updates")
                    iconName: "software-update-available-symbolic"
                    text: (shell.packages.text || "").trim()
                    explanation: shell.packages.tooltip || "System updates"
                    statusInk: ["critical", "pending"].includes(shell.packages.class)
                    foreground: ({"critical": "#ff5c68", "pending": "#ffab40"})[shell.packages.class]
                                || panel.controlInk("system-updates")
                    onClicked: Quickshell.execDetached([shell.root + "/scripts/launch.sh", "system-upgrade"])
                    TapHandler {
                        acceptedButtons: Qt.RightButton
                        onTapped: Quickshell.execDetached(["/usr/bin/python3",
                                                          shell.root + "/scripts/packages.py", "launch"])
                    }
                }
                BarButton {
                    buttonSize: panel.buttonSize
                    textSize: panel.textSize
                    maximumHeight: panel.barHeight - 4
                    poePalette: shell.controlPalette
                    actionable: false
                    readonly property var battery: shell.battery
                    flat: true
                    foreground: panel.controlInk("battery")
                    parent: panel.section("battery")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("battery")
                    visible: shell.showButton("battery") && battery !== null
                    iconName: battery && battery.state === UPowerDeviceState.Charging ? "battery-level-100-charged-symbolic" : "battery-level-100-symbolic"
                    text: visible ? Math.round(battery.percentage * 100) + "%" : ""
                    explanation: "Battery " + text
                }
                BarButton {
                    buttonSize: panel.buttonSize
                    textSize: panel.textSize
                    maximumHeight: panel.barHeight - 4
                    poePalette: shell.controlPalette
                    id: profileButton
                    flat: true
                    foreground: panel.controlInk("profile")
                    parent: panel.section("profile")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("profile")
                    visible: shell.showButton("profile") && Boolean(shell.profile.name)
                    iconName: "power-profile-" + (shell.profile.name || "balanced") + "-symbolic"
                    explanation: shell.profile.name ? "Power profile: " + shell.profile.name : "Power profile"
                    selected: quickMenu.visible && quickMenu.page === "profiles"
                    onClicked: {
                        shell.profileError = ""
                        quickMenu.toggle("profiles", profileButton)
                    }
                }
                BarButton {
                    buttonSize: panel.buttonSize
                    textSize: panel.textSize
                    maximumHeight: panel.barHeight - 4
                    poePalette: shell.controlPalette
                    flat: true
                    foreground: panel.controlInk("volume")
                    parent: panel.section("volume")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("volume")
                    visible: shell.showButton("volume") && (shell.audio !== null || !!Pipewire.defaultAudioSource)
                    iconName: shell.audio && shell.audio.muted ? "audio-volume-muted-symbolic" : "audio-volume-high-symbolic"
                    text: shell.audio && !shell.audio.muted ? Math.round(shell.audio.volume * 100) + "%" : ""
                    explanation: shell.audio && shell.audio.muted ? "Volume muted" : "Volume " + text
                    id: audioButton
                    selected: quickMenu.visible && quickMenu.page === "audio"
                    onClicked: quickMenu.toggle("audio", audioButton)
                    WheelHandler {
                        onWheel: event => {
                            if (shell.audio)
                                shell.audio.volume = Math.max(0, Math.min(1, shell.audio.volume + (event.angleDelta.y > 0 ? .05 : -.05)))
                        }
                    }
                }
                Row {
                    parent: panel.section("tray")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("tray")
                    visible: shell.showButton("tray")
                    spacing: barBody.itemGap
                    Repeater {
                        model: shell.showButton("tray") ? SystemTray.items : []
                        delegate: Item {
                            id: tray
                            readonly property bool activeMenu: quickMenu.visible && quickMenu.trigger === tray
                            Component.onDestruction: if (quickMenu.trigger === tray) quickMenu.close()
                            required property var modelData
                            implicitWidth: panel.buttonSize
                            implicitHeight: shell.buttonHeight
                            Rectangle {
                                anchors.fill: parent
                                radius: shell.sleek ? height / 2 : (shell.palette.style?.button ?? 8)
                                readonly property color ink: panel.controlInk("tray")
                                readonly property bool lit: trayPointer.pressed || tray.activeMenu || trayPointer.containsMouse
                                color: ink
                                border.width: 1
                                border.color: ink
                                opacity: lit ? .27 : .07
                                Behavior on opacity { NumberAnimation { duration: 350; easing.type: Easing.OutQuint } }
                                gradient: shell.palette.buttons?.custom ? trayGradient : null
                                SurfaceGradient {
                                    id: trayGradient
                                    palette: ({
                                        vertical: shell.palette.buttons?.vertical,
                                        fills: trayPointer.pressed || tray.activeMenu ? shell.palette.buttons?.selected
                                               : trayPointer.containsMouse ? shell.palette.buttons?.hover
                                               : shell.palette.buttons?.normal
                                    })
                                }
                            }
                            IconImage {
                                anchors.centerIn: parent
                                implicitSize: panel.iconSize
                                source: shell.trayIcon(tray.modelData)
                                layer.enabled: shell.sleek && String(source).includes("/icons/lucide/")
                                layer.effect: MultiEffect {
                                    colorization: 1
                                    colorizationColor: (trayPointer.containsMouse || tray.activeMenu) && shell.palette.buttons?.custom
                                                       ? shell.palette.buttons.ink : panel.controlInk("tray")
                                }
                            }
                            MouseArea {
                                anchors.fill: parent
                                id: trayPointer
                                hoverEnabled: true
                                Accessible.name: tray.modelData.tooltipTitle || tray.modelData.title || tray.modelData.id
                                cursorShape: Qt.PointingHandCursor
                                acceptedButtons: Qt.LeftButton | Qt.RightButton | Qt.MiddleButton
                                onClicked: event => {
                                    const item = tray.modelData
                                    const page = shell.trayPage(item)
                                    if (event.button === Qt.MiddleButton)
                                        item.secondaryActivate()
                                    else if (item.hasMenu && (page !== "tray" || item.onlyMenu || event.button === Qt.RightButton))
                                        quickMenu.toggle(page, tray)
                                    else if (event.button === Qt.LeftButton)
                                        item.activate()
                                }
                                onWheel: event => {
                                    const horizontal = Math.abs(event.angleDelta.x) > Math.abs(event.angleDelta.y)
                                    tray.modelData.scroll(horizontal ? event.angleDelta.x : event.angleDelta.y, horizontal)
                                }
                            }
                        }
                    }
                }
                BarButton {
                    buttonSize: panel.buttonSize
                    textSize: panel.textSize
                    maximumHeight: panel.barHeight - 4
                    poePalette: shell.controlPalette
                    id: sidebarButton
                    flat: true
                    foreground: panel.controlInk("menu")
                    parent: panel.section("menu")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("menu")
                    iconName: "open-menu-symbolic"
                    explanation: "PoeDeck sidebar"
                    selected: quickMenu.visible && quickMenu.page === "sidebar"
                    onClicked: quickMenu.toggle("sidebar", sidebarButton)
                }
                BarButton {
                    buttonSize: panel.buttonSize
                    textSize: panel.textSize
                    maximumHeight: panel.barHeight - 4
                    poePalette: shell.controlPalette
                    id: powerButton
                    flat: true
                    foreground: panel.controlInk("session-power")
                    parent: panel.section("session-power")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("session-power")
                    visible: shell.showButton("session-power")
                    iconName: "system-shutdown-symbolic"
                    explanation: "Power menu"
                    selected: quickMenu.visible && quickMenu.page === "power"
                    onClicked: quickMenu.toggle("power", powerButton)
                }
            }
        }
    }
}
