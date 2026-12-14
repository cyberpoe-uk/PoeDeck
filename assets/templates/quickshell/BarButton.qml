import QtQuick
import QtQuick.Controls
import QtQuick.Effects
import Quickshell
import Quickshell.Widgets

Button {
    id: button
    property string iconName: ""
    property string explanation: text
    property bool selected: false
    property bool menuEntry: false
    property var poePalette: ({})
    property color base: poePalette.card || "#252134"
    readonly property color accent: poePalette.start || "#8461a3"
    property color foreground: poePalette.foreground || "#f7f0ff"

    function tinted(amount) {
        return Qt.rgba(base.r * (1 - amount) + accent.r * amount,
                       base.g * (1 - amount) + accent.g * amount,
                       base.b * (1 - amount) + accent.b * amount, 1)
    }
    implicitWidth: Math.max(34, contentItem.implicitWidth + 16)
    implicitHeight: menuEntry ? 25 : 28
    topPadding: 0
    bottomPadding: 0
    leftPadding: 8
    rightPadding: 8
    hoverEnabled: true
    Accessible.name: explanation

    HoverHandler { cursorShape: Qt.PointingHandCursor }

    background: Rectangle {
        radius: 8
        color: button.down ? button.tinted(.54)
               : button.hovered || button.visualFocus ? button.tinted(button.menuEntry ? .43 : .33)
               : button.selected ? button.tinted(.27) : button.base
        border.color: button.visualFocus || button.hovered || button.selected
                      ? button.accent : button.poePalette.border || "#463b58"
        Behavior on color { ColorAnimation { duration: 120 } }
    }

    contentItem: Row {
        spacing: 6
        IconImage {
            anchors.verticalCenter: parent.verticalCenter
            visible: button.iconName.length > 0
            source: visible ? Qt.resolvedUrl("icons/" + button.iconName + ".svg") : ""
            implicitSize: 16
            layer.enabled: visible
            layer.effect: MultiEffect {
                colorization: 1
                colorizationColor: button.foreground
            }
        }
        Text {
            anchors.verticalCenter: parent.verticalCenter
            visible: text.length > 0
            text: button.text
            color: button.foreground
            font.pixelSize: 13
            font.weight: Font.DemiBold
        }
    }
}
