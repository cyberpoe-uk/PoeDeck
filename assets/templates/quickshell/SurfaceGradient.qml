pragma ComponentBehavior: Bound
import QtQuick

Gradient {
    id: fill
    required property var palette
    property real alpha: 1
    readonly property var colors: palette.fills || [palette.left || palette.surface || "#211c2f",
                                                    palette.right || palette.surface || "#211c2f"]
    orientation: palette.vertical ? Gradient.Vertical : Gradient.Horizontal

    // Up to four colours, plus three on the return path for a mirrored gradient.
    function at(index: int): real {
        return Math.min(1, index / (colors.length - 1))
    }
    function tint(index: int): color {
        const c = Qt.color(colors[Math.min(index, colors.length - 1)])
        return Qt.rgba(c.r, c.g, c.b, alpha)
    }
    GradientStop { position: 0; color: fill.tint(0) }
    GradientStop { position: fill.at(1); color: fill.tint(1) }
    GradientStop { position: fill.at(2); color: fill.tint(2) }
    GradientStop { position: fill.at(3); color: fill.tint(3) }
    GradientStop { position: fill.at(4); color: fill.tint(4) }
    GradientStop { position: fill.at(5); color: fill.tint(5) }
    GradientStop { position: 1; color: fill.tint(6) }
}
