pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import Quickshell

PopupWindow {
    id: menu
    required property var bar
    required property bool hyprland
    required property string root
    required property var profile
    required property bool profileBusy
    required property string profileError
    signal profileRequested(string name)
    required property var palette
    required property Item barSurface
    required property bool sleek
    property bool blurEnabled: false
    property int densityStep: 0
    readonly property int rowGap: 7 + densityStep * 2
    readonly property int rowHeight: (connected ? 34 : 25) + densityStep * 4
    readonly property int padding: 9 + densityStep * 3
    required property real edgeAlpha
    readonly property bool connected: page !== "" && barSurface.width >= 286 + barSurface.leftInset + barSurface.rightInset
    readonly property real joinX: anchor.rect.x - barSurface.x
    readonly property var entryPalette: connected ? Object.assign({}, palette, {sleek:true}) : palette
    property real reveal: 0
    property Item trigger
    property real clickX: -1
    property real clickY: -1
    property string page: ""
    property string pendingPower: ""

    function toggle(target, button) {
        if (visible && page === target && trigger === button && !fold.running) {
            close()
            return
        }
        if (fold.running) {
            fold.stop()
            unfold.restart()
        }
        deviceList.contentY = 0
        clickX = -1
        clickY = -1
        if (button)
            trigger = button
        pendingPower = ""
        page = target
        visible = true
    }

    function openAt(x, y) {
        trigger = null
        clickX = x
        clickY = y
        pendingPower = ""
        page = "bar"
        visible = true
    }

    function close() {
        if (connected && visible) {
            unfold.stop()
            fold.restart()
            return
        }
        visible = false
        pendingPower = ""
        page = ""
    }

    function launch(command) {
        close()
        Quickshell.execDetached(command)
    }

    function action(name) {
        launch(["/usr/bin/python3", root + "/scripts/quicklauncher.py", name])
    }

    visible: false
    grabFocus: true
    color: "transparent"
    implicitWidth: (page === "audio" ? Math.max(254, Math.min(330, barSurface.width - barSurface.leftInset - barSurface.rightInset - 32))
                                     : 254) + (connected ? drawer.shoulder * 2 : 0)
    implicitHeight: page === "media" ? Math.min(520, (bar.screen?.height || 720) - barSurface.height - 16)
                                     : content.implicitHeight + 2 * padding
    width: implicitWidth
    height: implicitHeight
    anchor.window: bar
    anchor.rect.x: {
        const midpoint = trigger ? trigger.mapToItem(null, trigger.width / 2, 0).x : bar.width / 2
        const x = clickX >= 0 ? clickX - (connected ? width / 2 : 0) : midpoint - width / 2
        const inset = connected ? barSurface.x + barSurface.leftInset : 4
        return Math.round(Math.max(inset, Math.min((connected ? barSurface.x + barSurface.width - barSurface.rightInset : bar.width - 4) - width, x)))
    }
    anchor.rect.y: {
        const y = clickY >= 0 && !connected ? clickY : barSurface.height
        return Math.round(Math.max(0, Math.min(bar.screen ? bar.screen.height - height : y, y)))
    }
    onVisibleChanged: {
        unfold.stop()
        fold.stop()
        if (visible) {
            background.forceActiveFocus()
            reveal = connected ? 0 : 1
            if (connected) unfold.start()
        } else {
            reveal = 0
            page = ""
            pendingPower = ""
            trigger = null
        }
    }

    NumberAnimation {
        id: unfold
        target: menu; property: "reveal"
        to: 1; duration: 380; easing.type: Easing.OutCubic
    }
    NumberAnimation {
        id: fold
        target: menu; property: "reveal"
        to: 0; duration: 140; easing.type: Easing.InCubic
        onFinished: menu.visible = false
    }

    Rectangle {
        id: background
        width: parent.width
        height: menu.connected ? Math.round(menu.height * menu.reveal) : menu.height
        clip: menu.connected
        color: "transparent"
        gradient: menu.connected ? null : standardFill
        SurfaceGradient { id: standardFill; palette: menu.palette; alpha: menu.barSurface.menuOpacity }
        DrawerSurface {
            id: drawer
            blurEnabled: menu.blurEnabled
            visible: menu.connected
            width: parent.width
            height: menu.height
            palette: menu.palette
            offset: menu.joinX
            span: menu.barSurface.width
            rounding: menu.barSurface.radius
            barAlpha: menu.barSurface.menuOpacity
            edgeAlpha: menu.edgeAlpha
        }
        radius: menu.palette.style?.radius ?? 10
        border.width: menu.connected ? 0 : 1
        border.color: menu.palette.border || "#66537d"
        focus: true
        Keys.onEscapePressed: menu.close()

        ColumnLayout {
            id: content
            anchors { left: parent.left; right: parent.right; margins: menu.padding + (menu.connected ? drawer.shoulder + 1 : 0) }
            y: menu.padding + (menu.connected ? 11 - 10 * menu.reveal : 0)
            opacity: menu.connected ? menu.reveal : 1
            enabled: !menu.connected || (menu.reveal > .9 && !fold.running)
            spacing: menu.rowGap

            Item {
                Layout.fillWidth: true
                implicitHeight: title.implicitHeight + 4

                Text {
                    id: title
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    text: {
                        if (menu.page === "tray") {
                            const item = menu.trigger?.modelData
                            const name = item?.id || item?.title || "Application"
                            return name.charAt(0).toUpperCase() + name.slice(1)
                        }
                        return ({media: "Now playing", audio: "Audio", network: "Network", bluetooth: "Bluetooth", spotify: "Spotify",
                                 profiles: "Power profile", power: "Power", bar: "PoeDeck Frame"})[menu.page] || "PoeDeck"
                    }
                    color: menu.palette.foreground || "#f7f0ff"
                    font.family: menu.palette.fontFamily || "Fira Sans"
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                }


            }

            ColumnLayout {
                Layout.fillWidth: true
                visible: menu.page === "media" && !!menu.trigger?.player
                spacing: menu.rowGap
                readonly property var player: menu.trigger?.player
                Image {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.preferredWidth: 180
                    Layout.preferredHeight: 180
                    source: parent.player?.trackArtUrl || ""
                    fillMode: Image.PreserveAspectFit
                    smooth: true
                }
                Text {
                    Layout.fillWidth: true
                    text: parent.player?.trackTitle || parent.player?.identity || ""
                    color: menu.palette.foreground || "white"
                    font.pixelSize: 17
                    font.bold: true
                    elide: Text.ElideRight
                    horizontalAlignment: Text.AlignHCenter
                }
                Text {
                    Layout.fillWidth: true
                    text: parent.player?.trackArtist || ""
                    color: menu.palette.foreground || "white"
                    font.pixelSize: 13
                    elide: Text.ElideRight
                    horizontalAlignment: Text.AlignHCenter
                }
                Waveform {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 48
                    values: menu.trigger?.wave.values || []
                    ink: menu.palette.foreground || "white"
                    artUrl: menu.trigger?.player?.trackArtUrl || ""
                }
                Text {
                    Layout.alignment: Qt.AlignRight
                    text: "−" + (menu.trigger?.duration(menu.trigger.remaining) || "0:00")
                    color: menu.palette.foreground || "white"
                }
                RowLayout {
                    Layout.alignment: Qt.AlignHCenter
                    spacing: 16
                    Repeater {
                        model: ["Previous", "Play/Pause", "Next"]
                        delegate: BarButton {
                            required property string modelData
                            buttonSize: 38
                            maximumHeight: 38
                            poePalette: menu.entryPalette
                            flat: true
                            iconName: modelData === "Previous" ? "media-previous" : modelData === "Next" ? "media-next" :
                                      menu.trigger?.player?.isPlaying ? "media-pause" : "media-play"
                            explanation: modelData
                            enabled: modelData === "Previous" ? !!menu.trigger?.player?.canGoPrevious :
                                     modelData === "Next" ? !!menu.trigger?.player?.canGoNext : !!menu.trigger?.player?.canTogglePlaying
                            onClicked: {
                                if (modelData === "Previous") menu.trigger.player.previous()
                                else if (modelData === "Next") menu.trigger.player.next()
                                else menu.trigger.player.togglePlaying()
                            }
                        }
                    }
                }
            }

            Flickable {
                id: deviceList
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(contentHeight, (menu.bar.screen?.height || 720) - menu.barSurface.height - 108)
                visible: ["audio", "network", "bluetooth", "spotify", "tray"].includes(menu.page)
                clip: true
                contentHeight: deviceLoader.implicitHeight
                boundsBehavior: Flickable.StopAtBounds
                flickableDirection: Flickable.VerticalFlick
                onVisibleChanged: contentY = 0
                Loader {
                    id: deviceLoader
                    width: deviceList.width
                    active: deviceList.visible
                    sourceComponent: DeviceMenu { popup: menu }
                }
            }

            Repeater {
                model: menu.page === "sidebar" ? [
                    {name: "PoeDeck Control Hub", icon: "open-menu-symbolic", action: "settings"},
                    ...(menu.hyprland ? [{name: "HyprMod", icon: "video-display-symbolic", action: "hyprmod"}] : []),
                    {name: "Wallpapers", icon: "video-display-symbolic", action: "wallpapers"},
                    {name: "Capture screen region", icon: "camera-photo-symbolic", action: "screenshot"}
                ] : menu.page === "maintenance" ? [
                    {name: "Reload PoeDeck", icon: "view-refresh-symbolic", action: "reload"},
                    {name: "Update PoeDeck", icon: "software-update-available-symbolic", action: "update"}
                ] : menu.page === "bar" ? [
                    {name: "PoeDeck Frame settings", icon: "open-menu-symbolic", action: "bar-settings"}
                ] : []
                delegate: BarButton {
                    Layout.fillWidth: true
                    Layout.preferredHeight: menu.rowHeight
                    menuEntry: true
                    flat: menu.connected
                    poePalette: menu.entryPalette
                    required property var modelData
                    sleekIcon: ({"settings":"settings", "hyprmod":"panels-top-left", "wallpapers":"image",
                                 "bar-settings":"sliders-horizontal", "screenshot":"scan-line"})[modelData.action] || ""
                    text: modelData.name
                    iconName: modelData.icon
                    onClicked: {
                        switch (modelData.action) {
                        case "reload":
                            menu.launch(["systemctl", "--user", "restart", "poedeck-session.service"])
                            break
                        case "update":
                            menu.launch(["/usr/bin/python3", menu.root + "/scripts/dashboard-control.py", "--root", menu.root, "update"])
                            break
                        case "settings":
                            menu.launch(["/usr/bin/python3", menu.root + "/scripts/display-settings.py", "--current-workspace"])
                            break
                        default:
                            menu.action(modelData.action)
                        }
                    }
                }
            }

            Repeater {
                model: menu.page === "profiles"
                       ? (menu.profile.available || []) : []
                delegate: BarButton {
                    Layout.fillWidth: true
                    Layout.preferredHeight: menu.rowHeight
                    menuEntry: true
                    flat: menu.connected
                    poePalette: menu.entryPalette
                    required property string modelData
                    Text {
                        visible: menu.connected && parent.selected
                        anchors.verticalCenter: parent.verticalCenter
                        anchors.right: parent.right
                        anchors.rightMargin: 12
                        text: "✓"
                        color: parent.ink
                        font.pixelSize: 15
                    }
                    text: ({"power-saver": "Power Saver", "balanced": "Balanced", "performance": "Performance"})[modelData]
                    iconName: "power-profile-" + modelData + "-symbolic"
                    selected: menu.profile.name === modelData
                    enabled: !menu.profileBusy
                    onClicked: {
                        if (selected)
                            menu.close()
                        else
                            menu.profileRequested(modelData)
                    }
                }
            }

            Text {
                visible: menu.page === "profiles" && menu.profileError.length > 0
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: menu.profileError
                color: "#ffb4a9"
                font.pixelSize: 13
            }

            Repeater {
                model: menu.page === "power" && !menu.pendingPower
                       ? ["Lock", "Suspend", "Log out", "Restart", "Shut down"] : []
                delegate: BarButton {
                    Layout.fillWidth: true
                    Layout.preferredHeight: menu.rowHeight
                    menuEntry: true
                    flat: menu.connected
                    poePalette: menu.entryPalette
                    required property string modelData
                    sleekIcon: ({"Lock":"lock-keyhole", "Suspend":"moon", "Log out":"log-out",
                                 "Restart":"rotate-ccw", "Shut down":"power"})[modelData]
                    text: modelData
                    iconName: "system-shutdown-symbolic"
                    onClicked: menu.pendingPower = modelData
                }
            }

            Text {
                visible: menu.pendingPower.length > 0
                text: menu.pendingPower + "?"
                color: menu.palette.foreground || "#f7f0ff"
                font.pixelSize: 14
            }
            RowLayout {
                visible: menu.pendingPower.length > 0
                Layout.fillWidth: true
                spacing: menu.rowGap
                BarButton {
                    id: cancelPower
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.minimumWidth: cancelLabel.implicitWidth + 24
                    Layout.preferredHeight: menu.rowHeight
                    menuEntry: false
                    flat: menu.connected
                    alwaysOutlined: true
                    poePalette: menu.entryPalette
                    text: "Cancel"
                    foreground: menu.palette.foreground || "#f7f0ff"
                    contentItem: BarText {
                        id: cancelLabel
                        text: cancelPower.text
                        dashboardPalette: menu.entryPalette
                        textSize: cancelPower.textSize
                        color: cancelPower.foreground
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        radius: height / 2
                        color: Qt.rgba(parent.foreground.r, parent.foreground.g,
                                       parent.foreground.b, parent.hovered || parent.down ? .22 : .10)
                        border.width: 1
                        border.color: Qt.rgba(parent.foreground.r, parent.foreground.g,
                                              parent.foreground.b, .55)
                    }
                    onClicked: menu.pendingPower = ""
                }
                BarButton {
                    id: acceptPower
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.minimumWidth: acceptLabel.implicitWidth + 24
                    Layout.preferredHeight: menu.rowHeight
                    menuEntry: false
                    flat: menu.connected
                    poePalette: menu.entryPalette
                    selected: true
                    text: menu.pendingPower
                    contentItem: BarText {
                        id: acceptLabel
                        text: acceptPower.text
                        dashboardPalette: menu.entryPalette
                        textSize: acceptPower.textSize
                        color: acceptPower.ink
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    onClicked: {
                        const commands = {
                            "Lock": ["/usr/bin/python3", menu.root + "/scripts/quicklauncher.py", "lock"],
                            "Suspend": ["systemctl", "suspend"],
                            "Log out": ["loginctl", "terminate-session", "self"],
                            "Restart": ["systemctl", "reboot"],
                            "Shut down": ["systemctl", "poweroff"]
                        };
                        const command = commands[menu.pendingPower];
                        if (command)
                            menu.launch(command);
                    }
                }
            }
        }
    }
}
