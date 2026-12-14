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
    property Item trigger
    property real clickX: -1
    property real clickY: -1
    property string page: ""
    property string pendingPower: ""

    function toggle(target, button) {
        if (visible && page === target) {
            close()
            return
        }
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
    implicitWidth: 254
    implicitHeight: content.implicitHeight + 18
    anchor.window: bar
    anchor.rect.x: {
        const midpoint = trigger ? trigger.mapToItem(null, trigger.width / 2, 0).x : bar.width / 2
        return Math.round(Math.max(4, Math.min(bar.width - width - 4, (clickX >= 0 ? clickX : midpoint - width / 2))))
    }
    anchor.rect.y: clickY >= 0 ? Math.round(clickY) : bar.height
    onVisibleChanged: {
        if (visible)
            background.forceActiveFocus()
        else {
            page = ""
            pendingPower = ""
        }
    }

    Rectangle {
        id: background
        anchors.fill: parent
        color: menu.palette.surface || "#211c2f"
        radius: 10
        border.color: menu.palette.border || "#66537d"
        focus: true
        Keys.onEscapePressed: menu.close()

        ColumnLayout {
            id: content
            anchors { top: parent.top; left: parent.left; right: parent.right; margins: 9 }
            spacing: 3

            Text {
                text: ({profiles: "Power profile", power: "Power", bar: "PoeDeck Bar"})[menu.page] || "PoeDeck"
                color: menu.palette.foreground || "#f7f0ff"
                font.pixelSize: 14
                font.weight: Font.DemiBold
            }

            Repeater {
                model: menu.page === "sidebar" ? [
                    {name: "PoeDeck settings", icon: "open-menu-symbolic", action: "settings"},
                    ...(menu.hyprland ? [{name: "HyprMod", icon: "video-display-symbolic", action: "hyprmod"}] : []),
                    {name: "Wallpapers", icon: "video-display-symbolic", action: "wallpapers"},
                    {name: "Bar settings", icon: "open-menu-symbolic", action: "bar-settings"},
                    {name: "Capture screen region", icon: "camera-photo-symbolic", action: "screenshot"}
                ] : menu.page === "bar" ? [
                    {name: "Bar settings", icon: "open-menu-symbolic", action: "bar-settings"}
                ] : []
                delegate: BarButton {
                    required property var modelData
                    Layout.fillWidth: true
                    menuEntry: true
                    poePalette: menu.palette
                    text: modelData.name
                    iconName: modelData.icon
                    onClicked: {
                        switch (modelData.action) {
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
                    required property string modelData
                    Layout.fillWidth: true
                    menuEntry: true
                    poePalette: menu.palette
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
                text: menu.profileError
                color: "#ffb4a9"
                font.pixelSize: 13
            }

            Repeater {
                model: menu.page === "power" && !menu.pendingPower
                       ? ["Lock", "Suspend", "Log out", "Restart", "Shut down"] : []
                delegate: BarButton {
                    required property string modelData
                    Layout.fillWidth: true
                    menuEntry: true
                    poePalette: menu.palette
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
                BarButton {
                    Layout.fillWidth: true
                    menuEntry: true
                    poePalette: menu.palette
                    text: "Cancel"
                    onClicked: menu.pendingPower = ""
                }
                BarButton {
                    Layout.fillWidth: true
                    selected: true
                    text: menu.pendingPower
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
