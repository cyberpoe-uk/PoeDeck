pragma ComponentBehavior: Bound
import QtQuick
import Quickshell

PopupWindow {
    id: osd
    required property var bar
    required property var palette
    required property real surfaceAlpha
    property string title: ""
    property real level: 0
    visible: false
    grabFocus: false
    color: "transparent"
    implicitWidth: 240
    implicitHeight: 76
    anchor.window: bar
    anchor.rect.x: Math.round((bar.width - width) / 2)
    anchor.rect.y: bar.height + 8

    function showLevel(name, amount) {
        title = name
        level = Math.max(0, Math.min(1, amount))
        visible = true
        dismiss.restart()
    }
    Timer { id: dismiss; interval: 1800; onTriggered: osd.visible = false }

    Rectangle {
        anchors.fill: parent
        radius: Math.max(8, osd.palette.systemRadius || 0)
        readonly property color fill: osd.palette.card || osd.palette.surface || "#211c2f"
        color: Qt.rgba(fill.r, fill.g, fill.b, osd.surfaceAlpha)
        border.width: 1
        border.color: osd.palette.border || "#66537d"
    }
    Column {
        anchors.fill: parent
        anchors.margins: 13
        spacing: 10
        Text {
            text: osd.title + "  " + Math.round(osd.level * 100) + "%"
            color: osd.palette.foreground || "white"
            font.pixelSize: 15
        }
        Rectangle {
            width: parent.width
            height: 8
            radius: height / 2
            color: osd.palette.border || "#66537d"
            Rectangle {
                width: parent.width * osd.level
                height: parent.height
                radius: height / 2
                color: osd.palette.accent || "#a855f7"
                Behavior on width { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
            }
        }
    }
}
