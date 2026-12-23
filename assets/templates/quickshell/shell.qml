//@ pragma UseQApplication
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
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
        left: ["workspaces"], center: ["dashboard", "poedeck-update", "clock", "notifications"],
        right: ["system-updates", "battery", "profile", "volume", "tray", "menu", "session-power"]
    })
    readonly property int barHeight: barPreferences.height || 38
    readonly property int buttonSize: barPreferences.buttonSize || barPreferences.workspaceSize || 34
    readonly property int buttonHeight: Math.min(barHeight - 4, Math.max(buttonSize - 4, Math.ceil(textSize * 1.5) + 4))
    readonly property int iconSize: Math.min(buttonHeight - 4, Math.round(buttonSize * .5))
    readonly property int textSize: Math.min(barPreferences.textSize || 14, Math.floor((barHeight - 8) / 1.5))
    readonly property bool blurEnabled: barPreferences.blur === true
    readonly property var laptopBatteries: UPower.devices.values.filter(device => device.isLaptopBattery && device.isPresent)
    readonly property var displayBattery: UPower.displayDevice
    readonly property var battery: laptopBatteries.length
                                   ? (displayBattery && displayBattery.isPresent ? displayBattery : laptopBatteries[0])
                                   : null
    // Runtime layer rules disappear when the compositor reloads its configuration.
    // Coalesce wallpaper palette updates and reloads before restoring the rule.
    readonly property string blurPalette: JSON.stringify(palette.wallpaperTop || []) + (palette.surface || "")
    onBlurEnabledChanged: if (hyprland && root) blurRefresh.restart()
    onBlurPaletteChanged: if (hyprland && root && blurEnabled) blurRefresh.restart()
    Connections {
        target: shell.hyprland ? Hyprland : null
        function onRawEvent(event) {
            if (event.name === "configreloaded" && shell.blurEnabled)
                blurRefresh.restart()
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

    function trayIcon(item) {
        const identity = String(item.id).toLowerCase();
        const icon = String(item.icon).toLowerCase();
        if (/blueman|bluetooth/.test(identity + " " + icon))
            return Qt.resolvedUrl("icons/bluetooth-symbolic.svg");
        if (/networkmanager|nm-applet/.test(identity) || /nm-device|nm-signal|network-(wired|wireless|offline)/.test(icon)) {
            if (/offline|disconnected|no-connection/.test(icon))
                return Qt.resolvedUrl("icons/network-offline-symbolic.svg");
            if (/wireless|wifi|wlan|signal/.test(icon))
                return Qt.resolvedUrl("icons/network-wireless-symbolic.svg");
            return Qt.resolvedUrl("icons/network-wired-symbolic.svg");
        }
        return item.icon;
    }

    IpcHandler {
        target: "poedeck-bar"
        function status(): string {
            return JSON.stringify({
                screens: Quickshell.screens.length,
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

            PanelWindow {
                screen: screenScope.modelData
                anchors { top: true; left: true; right: true }
                implicitHeight: shell.barHeight
                visible: !shell.autoHide
                exclusiveZone: shell.barHeight
                WlrLayershell.namespace: "poedeck-bar-reservation"
                WlrLayershell.layer: WlrLayer.Background
                color: "transparent"
                mask: Region {}
            }

            PanelWindow {
                id: panel
                screen: screenScope.modelData
                anchors { top: true; left: true; right: true }
                implicitHeight: shell.barHeight
                exclusiveZone: -1
                WlrLayershell.namespace: "poedeck-quicklauncher"
                WlrLayershell.layer: WlrLayer.Overlay
                color: "transparent"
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

                property bool revealed: false
                readonly property bool barVisible: !shell.autoHide || revealed
                property int openTrayMenus: 0

                function queueHide() {
                    if (shell.autoHide && !barHover.hovered && !edgeHover.hovered &&
                        !quickMenu.visible && openTrayMenus === 0)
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
                    visible: shell.autoHide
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
                        if (shell.autoHide) {
                            panel.revealed = barHover.hovered || quickMenu.visible || panel.openTrayMenus > 0
                            panel.queueHide()
                        } else {
                            hideTimer.stop()
                        }
                    }
                }

                Rectangle {
                    id: barBody
                    visible: panel.barVisible
                    HoverHandler {
                        id: barHover
                        blocking: false
                        onHoveredChanged: panel.queueHide()
                    }
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: Math.round(parent.width * (shell.barPreferences.width || 100) / 100)
                    height: parent.height
                    radius: Math.min(height / 2, shell.palette.style?.barRadius ?? shell.barPreferences.rounding ?? 0)
                    readonly property real backgroundOpacity: (shell.palette.style?.bar ?? shell.barPreferences.opacity ?? 88) / 100

                    gradient: SurfaceGradient {
                        palette: shell.palette
                        // Hyprland skips pixels at or below the layer rule's .02 alpha cutoff.
                        alpha: shell.hyprland && shell.blurEnabled
                               ? Math.max(.03, barBody.backgroundOpacity) : barBody.backgroundOpacity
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
                        anchors.leftMargin: 10
                        anchors.verticalCenter: parent.verticalCenter
                        rows: 1
                        columnSpacing: 4
                    }
                    GridLayout {
                        id: centerControls
                        anchors.centerIn: parent
                        rows: 1
                        columnSpacing: 4
                    }
                    GridLayout {
                        id: rightControls
                        anchors.right: parent.right
                        anchors.rightMargin: 10
                        anchors.verticalCenter: parent.verticalCenter
                        rows: 1
                        columnSpacing: 4
                    }

                    Canvas {
                        anchors.fill: parent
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
                            if (rounding > 0)
                                ctx.roundedRect(.5, .5, width - 1, height - 1, rounding, rounding)
                            else
                                ctx.rect(.5, .5, width - 1, height - 1)
                            ctx.stroke()
                        }
                    }
                }

                QuickMenu {
                    id: quickMenu
                    onVisibleChanged: panel.queueHide()
                    bar: panel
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
                    Layout.preferredHeight: panel.height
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
                        spacing: 4

                        Repeater {
                            model: shell.workspaces
                            delegate: WorkspaceButton {
                                required property var modelData
                                text: modelData.name
                                apps: modelData.key === "1" && shell.hyprland && shell.dashboard.class === "on"
                                      ? [{name: "PoeDeck", icon: shell.root + (selected ? "/workspace-logo-dark.png" : "/workspace-logo-light.png")}]
                                      : modelData.apps
                                showApps: shell.barPreferences.appIcons !== false
                                buttonSize: shell.buttonSize
                                textSize: shell.textSize
                                maximumHeight: shell.barHeight - 4
                                selected: shell.hyprland
                                          ? modelData.key === (shell.barState.workspaces || {}).active
                                          : !!modelData.focused
                                poePalette: shell.palette
                                foreground: panel.controlInk("workspaces")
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

                BarButton {
                    buttonSize: shell.buttonSize
                    textSize: shell.textSize
                    maximumHeight: shell.barHeight - 4
                    poePalette: shell.palette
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
                    buttonSize: shell.buttonSize
                    textSize: shell.textSize
                    maximumHeight: shell.barHeight - 4
                    poePalette: shell.palette
                    flat: true
                    id: maintenanceButton
                    foreground: panel.controlInk("poedeck-update")
                    parent: panel.section("poedeck-update")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("poedeck-update")
                    visible: shell.showButton("poedeck-update")
                    iconName: "view-refresh-symbolic"
                    text: shell.update.class === "running" ? (shell.update.text || "").trim() : ""
                    selected: shell.update.class === "running"
                    explanation: selected ? shell.update.tooltip : "Reload or update PoeDeck"
                    onClicked: if (!selected) quickMenu.toggle("maintenance", maintenanceButton)
                }
                BarText {
                    parent: panel.section("clock")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("clock")
                    visible: shell.showButton("clock")
                    text: shell.clockTime
                    Accessible.name: shell.clockDate + " " + text
                    color: panel.controlInk("clock")
                    dashboardPalette: shell.palette
                    textSize: shell.textSize
                    leftPadding: 7
                    rightPadding: 7
                }
                BarButton {
                    buttonSize: shell.buttonSize
                    textSize: shell.textSize
                    maximumHeight: shell.barHeight - 4
                    poePalette: shell.palette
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
                    buttonSize: shell.buttonSize
                    textSize: shell.textSize
                    maximumHeight: shell.barHeight - 4
                    poePalette: shell.palette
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
                    buttonSize: shell.buttonSize
                    textSize: shell.textSize
                    maximumHeight: shell.barHeight - 4
                    poePalette: shell.palette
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
                    buttonSize: shell.buttonSize
                    textSize: shell.textSize
                    maximumHeight: shell.barHeight - 4
                    poePalette: shell.palette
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
                    onClicked: quickMenu.toggle("profiles", profileButton)
                }
                BarButton {
                    buttonSize: shell.buttonSize
                    textSize: shell.textSize
                    maximumHeight: shell.barHeight - 4
                    poePalette: shell.palette
                    flat: true
                    foreground: panel.controlInk("volume")
                    parent: panel.section("volume")
                    Layout.row: 0
                    Layout.column: shell.buttonIndex("volume")
                    visible: shell.showButton("volume") && shell.audio !== null
                    iconName: shell.audio && shell.audio.muted ? "audio-volume-muted-symbolic" : "audio-volume-high-symbolic"
                    text: shell.audio && !shell.audio.muted ? Math.round(shell.audio.volume * 100) + "%" : ""
                    explanation: shell.audio && shell.audio.muted ? "Volume muted" : "Volume " + text
                    onClicked: shell.action("volume")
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
                    spacing: 4
                    Repeater {
                        model: shell.showButton("tray") ? SystemTray.items : []
                        delegate: Item {
                            id: tray
                            required property var modelData
                            implicitWidth: shell.buttonSize
                            implicitHeight: shell.buttonHeight
                            Rectangle {
                                anchors.fill: parent
                                radius: shell.palette.style?.button ?? 8
                                visible: shell.palette.buttons?.custom === true
                                gradient: SurfaceGradient {
                                    palette: ({
                                        vertical: shell.palette.buttons?.vertical,
                                        fills: trayPointer.pressed || trayMenu.visible ? shell.palette.buttons?.selected
                                               : trayPointer.containsMouse ? shell.palette.buttons?.hover
                                               : shell.palette.buttons?.normal
                                    })
                                }
                            }
                            IconImage {
                                anchors.centerIn: parent
                                implicitSize: shell.iconSize
                                source: shell.trayIcon(tray.modelData)
                            }
                            QsMenuAnchor {
                                id: trayMenu
                                onVisibleChanged: {
                                    panel.openTrayMenus += visible ? 1 : -1
                                    panel.queueHide()
                                }
                                Component.onDestruction: {
                                    if (visible) {
                                        panel.openTrayMenus -= 1
                                        panel.queueHide()
                                    }
                                }
                                menu: tray.modelData.menu
                                anchor.item: tray
                                anchor.edges: Edges.Bottom
                                anchor.gravity: Edges.Bottom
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
                                    const settingsApplet = /^(nm-applet|networkmanager|blueman)([-.]|$)/i.test(item.id)
                                    if (event.button === Qt.MiddleButton)
                                        item.secondaryActivate()
                                    else if (item.hasMenu && (event.button === Qt.RightButton || item.onlyMenu || settingsApplet))
                                        trayMenu.open()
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
                    buttonSize: shell.buttonSize
                    textSize: shell.textSize
                    maximumHeight: shell.barHeight - 4
                    poePalette: shell.palette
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
                    buttonSize: shell.buttonSize
                    textSize: shell.textSize
                    maximumHeight: shell.barHeight - 4
                    poePalette: shell.palette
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
