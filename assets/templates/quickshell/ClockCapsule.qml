pragma ComponentBehavior: Bound
import QtQuick

Item {
    id: capsule
    required property string time
    required property string date
    required property var palette
    required property color ink
    required property int textSize
    required property int buttonSize
    required property int barHeight
    required property real availableWidth
    required property bool showMedia
    readonly property int controlSize: Math.min(buttonSize, barHeight - 6)
    implicitWidth: clock.implicitWidth
    implicitHeight: Math.min(barHeight - 2, Math.max(controlSize + 4, clock.implicitHeight + 4))

    BarText {
        id: clock
        anchors.centerIn: parent
        text: capsule.time
        font.weight: capsule.palette.sleek ? Font.Bold : (capsule.palette.fontWeight || Font.DemiBold)
        Accessible.name: capsule.date + " " + text
        color: capsule.ink
        dashboardPalette: capsule.palette
        textSize: capsule.palette.sleek ? Math.min(capsule.barHeight - 8, Math.round(capsule.textSize * 1.2)) : capsule.textSize
        leftPadding: 7
        rightPadding: 7
    }
}
