import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls
import qs.CustomTheme

Item {
    id: dashboardControls
    property string dashboardRoot: "@@DASHBOARD_ROOT@@"
    property string dashboardName: "@@DASHBOARD_NAME@@"
    property bool dashboardEnabled: true
    property bool collapsed: false
    property var updateStatus: ({})
    property double now: Date.now() / 1000
    property double pendingUntil: 0
    readonly property bool updating: updateStatus.state === "running" || now < pendingUntil
    readonly property bool showUpdateStatus: updating || (updateStatus.state !== undefined && now - (updateStatus.updated || 0) < 12)
    readonly property string updateStage: now < pendingUntil ? "Starting" : (updateStatus.stage || "Updating")
    readonly property real updateProgress: now < pendingUntil ? .05 : Math.max(0, Math.min(1, updateStatus.progress || 0))
    property var navButtons: [toggleButton, updateButton]
    implicitWidth: controls.implicitWidth
    implicitHeight: 30

    FileView {
        id: disabledMarker
        path: dashboardControls.dashboardRoot + "/disabled"
        watchChanges: true
        printErrors: false
        onLoaded: dashboardControls.dashboardEnabled = false
        onLoadFailed: dashboardControls.dashboardEnabled = true
        onFileChanged: reload()
    }
    FileView {
        id: updateState
        path: (Quickshell.env("XDG_CACHE_HOME") || Quickshell.env("HOME") + "/.cache") + "/poedeck/update-status.json"
        watchChanges: true
        printErrors: false
        onLoaded: {
            try {
                dashboardControls.updateStatus = JSON.parse(text())
                if (dashboardControls.updateStatus.state === "running") dashboardControls.pendingUntil = 0
            } catch (error) { dashboardControls.updateStatus = ({}) }
        }
        onLoadFailed: dashboardControls.updateStatus = ({})
        onFileChanged: reload()
    }
    Timer {
        interval: 500; running: true; repeat: true
        onTriggered: {
            dashboardControls.now = Date.now() / 1000
            disabledMarker.reload()
            updateState.reload()
        }
    }
    onUpdatingChanged: if (updating) maintenance.visible = false
    PopupWindow {
        id: maintenance
        visible: false
        HyprlandFocusGrab {
            windows: [maintenance]
            active: maintenance.visible
            onCleared: maintenance.visible = false
        }
        color: "transparent"
        implicitWidth: 236
        implicitHeight: actions.implicitHeight + 16
        anchor.window: dashboardControls.QsWindow.window

        function toggle(): void {
            if (visible) {
                visible = false
                return
            }
            // Keep the popup in place when ML4W's auto-hiding pill slides away.
            const point = updateButton.mapToItem(null, updateButton.width / 2, updateButton.height)
            anchor.rect.x = Math.round(Math.max(0, Math.min(anchor.window.width - width, point.x - width / 2)))
            anchor.rect.y = Math.round(point.y + 10)
            actions.selected = 0
            visible = true
        }

        function choose(update: bool): void {
            visible = false
            if (dashboardControls.updating) return
            const root = dashboardControls.dashboardRoot
            if (update) {
                dashboardControls.pendingUntil = Date.now() / 1000 + 3
                Quickshell.execDetached(["/usr/bin/python3", root + "/scripts/dashboard-control.py", "--root", root, "update"])
            } else {
                Quickshell.execDetached(["/usr/bin/python3", root + "/scripts/dashboard_native.py", "--root", root, "--control", "reload"])
            }
        }

        onVisibleChanged: if (visible) actions.forceActiveFocus()
        Rectangle {
            anchors.fill: parent
            radius: 14
            color: Theme.background
            border.color: Theme.primary
            Column {
                id: actions
                anchors.centerIn: parent
                width: parent.width - 16
                spacing: 4
                property int selected: 0
                Keys.onEscapePressed: maintenance.visible = false
                Keys.onUpPressed: selected = 1 - selected
                Keys.onDownPressed: selected = 1 - selected
                Keys.onReturnPressed: maintenance.choose(selected === 1)
                Keys.onEnterPressed: maintenance.choose(selected === 1)
                Repeater {
                    model: ["Reload ", "Update "]
                    delegate: Rectangle {
                        required property int index
                        required property string modelData
                        width: actions.width
                        height: 36
                        radius: 9
                        color: actions.selected === index ? Theme.primary : "transparent"
                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.left: parent.left
                            anchors.leftMargin: 12
                            text: parent.modelData + dashboardControls.dashboardName
                            color: actions.selected === parent.index ? Theme.background : Theme.primary
                            font.family: Theme.fontFamily
                            font.pixelSize: 14
                        }
                        MouseArea {
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onEntered: actions.selected = parent.index
                            onClicked: maintenance.choose(parent.index === 1)
                        }
                    }
                }
            }
        }
    }
    RowLayout {
        id: controls
        anchors.centerIn: parent
        spacing: 4
        Rectangle {
            id: toggleButton
            property bool focused: false
            function activate(): void {
                Quickshell.execDetached(["/usr/bin/python3", dashboardControls.dashboardRoot + "/scripts/dashboard-control.py",
                                         "--root", dashboardControls.dashboardRoot, "toggle"])
            }
            implicitWidth: 34; implicitHeight: 28; radius: 14
            color: dashboardControls.dashboardEnabled ? Theme.primary : Theme.background
            border.width: 1; border.color: Theme.primary
            Controls.ToolTip.visible: toggleMouse.containsMouse
            Controls.ToolTip.text: (dashboardControls.dashboardEnabled ? "Disable " : "Enable ") + dashboardControls.dashboardName
            Controls.ToolTip.delay: 350
            Item {
                id: monitorIcon
                anchors.centerIn: parent
                width: 16
                height: 15
                readonly property color ink: dashboardControls.dashboardEnabled ? Theme.background : Theme.primary

                Rectangle {
                    width: parent.width
                    height: 11
                    radius: 2
                    color: "transparent"
                    border.width: 2
                    border.color: monitorIcon.ink
                }
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 10
                    width: 2
                    height: 4
                    color: monitorIcon.ink
                }
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.bottom: parent.bottom
                    width: 8
                    height: 2
                    radius: 1
                    color: monitorIcon.ink
                }
                Rectangle {
                    visible: !dashboardControls.dashboardEnabled
                    anchors.centerIn: parent
                    width: 19
                    height: 2
                    radius: 1
                    rotation: -45
                    color: monitorIcon.ink
                }
            }
            MouseArea { id: toggleMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: toggleButton.activate() }
        }
        Rectangle {
            id: updateButton
            Controls.ToolTip.visible: updateMouse.containsMouse && !maintenance.visible
            Controls.ToolTip.text: dashboardControls.updating ? dashboardControls.updateStage + " " + dashboardControls.dashboardName + "…"
                : dashboardControls.updateStatus.state === "failed" ? dashboardControls.updateStatus.detail : "Reload or update " + dashboardControls.dashboardName
            Controls.ToolTip.delay: 350
            property bool focused: false
            function activate(): void {
                if (!dashboardControls.updating) maintenance.toggle()
            }
            implicitWidth: dashboardControls.showUpdateStatus ? 136 : 32; implicitHeight: 28; radius: 14
            color: updateMouse.containsMouse && !dashboardControls.updating ? Theme.primary : "transparent"
            border.width: 1; border.color: Theme.primary
            Row {
                anchors.centerIn: parent
                spacing: 6
                Text {
                    text: dashboardControls.showUpdateStatus && dashboardControls.updateStatus.state === "failed" ? "!" : "↻"
                    color: updateMouse.containsMouse && !dashboardControls.updating ? Theme.background : Theme.primary
                    font.pixelSize: 18; font.bold: true
                    NumberAnimation on rotation { from: 0; to: 360; duration: 1400; loops: Animation.Infinite; running: dashboardControls.updating }
                }
                Text {
                    visible: dashboardControls.showUpdateStatus
                    anchors.verticalCenter: parent.verticalCenter
                    text: dashboardControls.updateStage
                    color: updateMouse.containsMouse && !dashboardControls.updating ? Theme.background : Theme.primary
                    font.pixelSize: 11
                }
            }
            Rectangle {
                visible: dashboardControls.showUpdateStatus
                anchors.bottom: parent.bottom; anchors.bottomMargin: 3
                anchors.horizontalCenter: parent.horizontalCenter
                width: parent.width - 22; height: 2; radius: 1
                color: Theme.primary; opacity: .25
            }
            Rectangle {
                visible: dashboardControls.showUpdateStatus
                anchors.bottom: parent.bottom; anchors.bottomMargin: 3
                x: 11; width: (parent.width - 22) * dashboardControls.updateProgress
                height: 2; radius: 1; color: Theme.primary
                Behavior on width { NumberAnimation { duration: 250 } }
            }
            MouseArea { id: updateMouse; anchors.fill: parent; hoverEnabled: true; cursorShape: dashboardControls.updating ? Qt.BusyCursor : Qt.PointingHandCursor; onClicked: updateButton.activate() }
        }
    }
}
