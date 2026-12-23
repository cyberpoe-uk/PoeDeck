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
    property int buttonSize: 34
    property int maximumHeight: 28
    readonly property int iconSize: Math.min(implicitHeight - 4, Math.round(buttonSize * .5))
    property int textSize: 13
    property bool alwaysOutlined: false
    readonly property bool hasHighlight: selected || hovered || visualFocus || down
    readonly property var buttonStyle: poePalette.buttons || ({})
    readonly property bool customFill: buttonStyle.custom === true
    property bool statusInk: false
    readonly property color ink: statusInk ? foreground : customFill ? buttonStyle.ink
                                 : flat && alwaysOutlined && selected
                                   ? (foreground.r > .5 ? "#000000" : "#ffffff") : foreground
    property var poePalette: ({})
    property color base: poePalette.card || "#252134"
    readonly property color accent: poePalette.start || "#8461a3"
    property color foreground: poePalette.foreground || "#f7f0ff"

    function tinted(amount) {
        return Qt.rgba(base.r * (1 - amount) + accent.r * amount,
                       base.g * (1 - amount) + accent.g * amount,
                       base.b * (1 - amount) + accent.b * amount, 1)
    }
    implicitWidth: Math.max(buttonSize, contentItem.implicitWidth + leftPadding + rightPadding)
    implicitHeight: menuEntry ? 25 : Math.min(maximumHeight, Math.max(buttonSize - 4, Math.ceil(textSize * 1.5) + 4))
    topPadding: 0
    bottomPadding: 0
    leftPadding: menuEntry ? 8 : Math.round(buttonSize * .18)
    rightPadding: leftPadding
    hoverEnabled: true
    Accessible.name: explanation

    HoverHandler { cursorShape: Qt.PointingHandCursor }

    background: Rectangle {
        radius: button.poePalette.style?.button ?? 8
        gradient: button.customFill || (button.menuEntry && !button.hasHighlight) ? entryFill : null
        SurfaceGradient {
            id: entryFill
            palette: button.customFill ? ({
                vertical: button.buttonStyle.vertical,
                fills: button.down || button.selected ? button.buttonStyle.selected
                       : button.hasHighlight ? button.buttonStyle.hover : button.buttonStyle.normal
            }) : button.poePalette
        }
        visible: button.customFill || !button.flat || button.alwaysOutlined || button.hasHighlight
        color: button.flat
               ? (button.alwaysOutlined && button.selected ? button.foreground
                  : button.hasHighlight ? Qt.rgba(button.foreground.r, button.foreground.g,
                                                button.foreground.b, button.down ? .35 : .24)
                  : "transparent")
               : button.down ? button.tinted(.54)
               : button.hovered || button.visualFocus ? button.tinted(button.menuEntry ? .43 : .33)
               : button.selected ? button.tinted(.27) : button.base
        border.width: !button.flat || button.alwaysOutlined || (button.customFill && button.hasHighlight) ? 1 : 0
        border.color: button.flat
                      ? Qt.rgba(button.foreground.r, button.foreground.g, button.foreground.b,
                                button.selected || button.visualFocus ? .95 : button.hovered ? .7 : .32)
                      : button.visualFocus || button.hovered || button.selected
                        ? button.accent : button.poePalette.border || "#463b58"
        Behavior on color { ColorAnimation { duration: 120 } }
    }

    contentItem: Row {
        spacing: 6
        IconImage {
            anchors.verticalCenter: parent.verticalCenter
            visible: button.iconName.length > 0
            source: visible ? Qt.resolvedUrl("icons/" + button.iconName + ".svg") : ""
            implicitSize: button.iconSize
            layer.enabled: visible
            layer.effect: MultiEffect {
                colorization: 1
                colorizationColor: button.ink
            }
        }
        BarText {
            anchors.verticalCenter: parent.verticalCenter
            visible: text.length > 0
            text: button.text
            color: button.ink
            dashboardPalette: button.poePalette
            textSize: button.textSize
        }
    }
}
