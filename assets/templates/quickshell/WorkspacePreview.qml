pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import Quickshell

PopupWindow {
    id: preview
    required property var bar
    required property var palette
    required property real surfaceAlpha
    property var workspace: ({name: "", apps: []})
    property Item trigger
    readonly property var entries: workspace.apps || []
    visible: false
    grabFocus: false
    color: "transparent"
    implicitWidth: 260
    implicitHeight: 58 + Math.min(6, entries.length) * 36
    anchor.window: bar
    anchor.rect.x: trigger ? Math.max(4, Math.min(bar.width - width - 4,
                         trigger.mapToItem(null, trigger.width / 2, 0).x - width / 2)) : 4
    anchor.rect.y: bar.height - 1

    function open(item, source) {
        closeDelay.stop()
        workspace = item
        trigger = source
        visible = true
    }
    function scheduleClose() { closeDelay.restart() }
    Timer { id: closeDelay; interval: 220; onTriggered: preview.visible = false }

    Rectangle {
        anchors.fill: parent
        radius: preview.palette.systemRadius ?? preview.palette.style?.radius ?? 10
        readonly property color fill: preview.palette.card || preview.palette.surface || "#211c2f"
        color: Qt.rgba(fill.r, fill.g, fill.b, preview.surfaceAlpha)
        border.width: 1
        border.color: preview.palette.border || "#66537d"
    }
    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        onEntered: closeDelay.stop()
        onExited: preview.scheduleClose()
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 12
        spacing: 7
        Text {
            text: "Workspace " + preview.workspace.name
            color: preview.palette.foreground || "white"
            font.pixelSize: 14
            font.bold: true
        }
        Text {
            visible: preview.entries.length === 0
            text: "No open apps"
            color: preview.palette.muted || preview.palette.foreground || "white"
            font.pixelSize: 12
        }
        Repeater {
            model: preview.entries.slice(0, 6)
            delegate: RowLayout {
                required property var modelData
                Layout.fillWidth: true
                spacing: 8
                Image {
                    Layout.preferredWidth: 24
                    Layout.preferredHeight: 24
                    source: modelData.path?.startsWith("/") ? "file://" + encodeURI(modelData.path)
                                                    : Quickshell.iconPath(modelData.icon || "application-x-executable")
                    fillMode: Image.PreserveAspectFit
                }
                Text {
                    Layout.fillWidth: true
                    text: modelData.name || "Application"
                    color: preview.palette.foreground || "white"
                    elide: Text.ElideRight
                    font.pixelSize: 12
                }
            }
        }
        Text {
            visible: preview.entries.length > 6
            text: "+" + (preview.entries.length - 6) + " more"
            color: preview.palette.muted || preview.palette.foreground || "white"
            font.pixelSize: 11
        }
    }
}
