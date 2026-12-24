import QtQuick
import QtQuick.Controls
import QtQuick.Effects
import Quickshell
import Quickshell.Widgets

Button {
    id: button
    property string iconName: ""
    property string appIcon: ""
    property bool wrapLabel: false
    property string explanation: text
    property bool selected: false
    property bool menuEntry: false
    property int buttonSize: 34
    property int maximumHeight: 28
    readonly property bool sleek: flat && poePalette.sleek === true
    readonly property int iconSize: Math.min(implicitHeight - 4, Math.round(buttonSize * (sleek ? .6 : .5)))
    property string sleekIcon: ""
    readonly property string lucide: sleekIcon || ({
        "video-display-symbolic": "monitor", "view-refresh-symbolic": "refresh-cw",
        "preferences-system-notifications-symbolic": "bell", "software-update-available-symbolic": "package",
        "battery-level-100-symbolic": "battery-full", "battery-level-100-charged-symbolic": "battery-charging",
        "power-profile-balanced-symbolic": "gauge", "power-profile-performance-symbolic": "zap",
        "power-profile-power-saver-symbolic": "leaf", "audio-volume-muted-symbolic": "volume-x",
        "audio-volume-high-symbolic": "volume-2", "open-menu-symbolic": "menu", "system-shutdown-symbolic": "power"
    })[iconName] || ""
    property int textSize: 13
    property bool indicatorOnly: false
    property bool actionable: true
    property bool pillShape: false
    property bool alwaysOutlined: false
    readonly property bool hasHighlight: actionable && (selected || hovered || visualFocus || down)
    readonly property var buttonStyle: poePalette.buttons || ({})
    readonly property bool accentControls: sleek || poePalette.singleAccent === true
    readonly property bool customFill: buttonStyle.custom === true
    property bool statusInk: false
    property real emphasis: hasHighlight ? 1 : 0
    Behavior on emphasis {
        enabled: button.accentControls
        NumberAnimation { duration: 350; easing.type: Easing.OutQuint }
    }
    function linear(c) {
        return c <= .04045 ? c / 12.92 : Math.pow((c + .055) / 1.055, 2.4)
    }
    readonly property color accentInk: .2126 * linear(accent.r) + .7152 * linear(accent.g)
                                       + .0722 * linear(accent.b) > .179 ? "#000000" : "#ffffff"
    readonly property color ink: accentControls ? (emphasis < .5 ? foreground : customFill ? buttonStyle.ink : accentInk)
                                 : statusInk ? foreground : customFill ? buttonStyle.ink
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
    implicitHeight: menuEntry ? 25 : Math.min(maximumHeight, Math.max(sleek ? buttonSize : buttonSize - 4, Math.ceil(textSize * 1.5) + 4))
    topPadding: 0
    bottomPadding: 0
    leftPadding: menuEntry ? 8 : sleek ? Math.max(text.length && iconName ? 9 : 0,
                 (buttonSize - contentItem.implicitWidth) / 2, alwaysOutlined ? 7 : 0) : Math.round(buttonSize * .18)
    rightPadding: leftPadding
    hoverEnabled: true
    Accessible.name: explanation

    HoverHandler { cursorShape: button.actionable ? Qt.PointingHandCursor : Qt.ArrowCursor }

    // A low-contrast surface marks the hit area without tinting text or icons.
    Rectangle {
        anchors.fill: parent
        z: -0.5
        visible: button.actionable && button.enabled && !button.indicatorOnly && !button.alwaysOutlined
        radius: button.background.radius
        color: Qt.rgba(button.foreground.r, button.foreground.g, button.foreground.b, .07)
        border.width: 1
        border.color: Qt.rgba(button.foreground.r, button.foreground.g, button.foreground.b, .08)
        opacity: 1 - button.emphasis
    }

    background: Rectangle {
        radius: button.accentControls || button.pillShape ? height / 2 : (button.poePalette.style?.button ?? 8)
        opacity: button.indicatorOnly ? 0 : button.accentControls ? button.emphasis : 1
        gradient: button.customFill || (!button.accentControls && button.menuEntry && !button.hasHighlight) ? entryFill : null
        SurfaceGradient {
            id: entryFill
            palette: button.customFill ? ({
                vertical: button.buttonStyle.vertical,
                fills: button.down || button.selected ? button.buttonStyle.selected
                       : button.hasHighlight ? button.buttonStyle.hover : button.buttonStyle.normal
            }) : button.poePalette
        }
        visible: button.accentControls || button.customFill || !button.flat || button.alwaysOutlined || button.hasHighlight
        color: button.accentControls ? button.accent : button.flat
               ? (button.alwaysOutlined && button.selected ? button.foreground
                  : button.hasHighlight ? Qt.rgba(button.foreground.r, button.foreground.g,
                                                button.foreground.b, button.down ? .35 : .24)
                  : "transparent")
               : button.down ? button.tinted(.54)
               : button.hovered || button.visualFocus ? button.tinted(button.menuEntry ? .43 : .33)
               : button.selected ? button.tinted(.27) : button.base
        border.width: button.accentControls ? 0 : !button.flat || button.alwaysOutlined || (button.customFill && button.hasHighlight) ? 1 : 0
        border.color: button.flat
                      ? Qt.rgba(button.foreground.r, button.foreground.g, button.foreground.b,
                                button.selected || button.visualFocus ? .95 : button.hovered ? .7 : .32)
                      : button.visualFocus || button.hovered || button.selected
                        ? button.accent : button.poePalette.border || "#463b58"
        Behavior on color { ColorAnimation { duration: 120 } }
    }

    Rectangle {
        anchors.fill: parent
        visible: button.accentControls && button.alwaysOutlined
        radius: height / 2
        color: "transparent"
        border.width: 1
        border.color: button.foreground
        opacity: .68 * (1 - button.emphasis)
    }

    contentItem: Row {
        spacing: 6
        IconImage {
            anchors.verticalCenter: parent.verticalCenter
            visible: button.iconName.length > 0
            source: button.appIcon || (button.iconName ? Qt.resolvedUrl("icons/" + (button.accentControls && button.lucide
                                   ? "lucide/" + button.lucide : button.iconName) + ".svg") : "")
            implicitSize: button.iconSize
            layer.enabled: visible && !button.appIcon
            layer.effect: MultiEffect {
                colorization: 1
                colorizationColor: button.ink
            }
        }
        BarText {
            anchors.verticalCenter: parent.verticalCenter
            visible: text.length > 0
            width: button.menuEntry ? Math.max(0, button.availableWidth - (button.iconName ? button.iconSize + 6 : 0)) : implicitWidth
            elide: Text.ElideRight
            wrapMode: button.wrapLabel ? Text.Wrap : Text.NoWrap
            text: button.text
            color: button.ink
            dashboardPalette: button.poePalette
            textSize: button.textSize
        }
    }
}
