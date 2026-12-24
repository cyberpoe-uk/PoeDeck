pragma ComponentBehavior: Bound
import QtQuick

// The first row continues the bar's gradient at the trigger's screen position.
// Fade into the menu surface below it so text stays readable on clear bars.
Canvas {
    id: surface
    required property var palette
    required property real offset
    required property real span
    required property real rounding
    property bool blurEnabled: false
    onBlurEnabledChanged: requestPaint()
    required property real barAlpha
    required property real edgeAlpha
    readonly property real shoulder: Math.min(16, Math.max(10, rounding))

    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()
    onOffsetChanged: requestPaint()
    onSpanChanged: requestPaint()
    onRoundingChanged: requestPaint()
    onPaletteChanged: requestPaint()
    onBarAlphaChanged: requestPaint()
    onEdgeAlphaChanged: requestPaint()
    onVisibleChanged: requestPaint()

    function ramp(ctx, colors, vertical) {
        const gradient = vertical ? ctx.createLinearGradient(0, 0, 0, height)
                                  : ctx.createLinearGradient(-offset, 0, span - offset, 0)
        colors.forEach((color, i) => gradient.addColorStop(i / (colors.length - 1), color))
        return gradient
    }

    onPaint: {
        const ctx = getContext("2d")
        ctx.clearRect(0, 0, width, height)
        if (!visible || !span || height < 2) return
        const s = shoulder
        const left = s + .5
        const right = width - left
        const bottom = height - .5
        const r = Math.min(rounding, height / 3)
        ctx.beginPath()
        ctx.moveTo(0, 0)
        ctx.quadraticCurveTo(left, 0, left, s)
        ctx.lineTo(left, bottom - r)
        ctx.quadraticCurveTo(left, bottom, left + r, bottom)
        ctx.lineTo(right - r, bottom)
        ctx.quadraticCurveTo(right, bottom, right, bottom - r)
        ctx.lineTo(right, s)
        ctx.quadraticCurveTo(right, 0, width, 0)

        const fills = palette.fills || [palette.surface || "#211c2f", palette.card || "#211c2f"]
        const vertical = palette.vertical === true
        ctx.save()
        ctx.globalAlpha = barAlpha
        ctx.fillStyle = vertical ? fills[fills.length - 1] : ramp(ctx, fills, false)
        ctx.fill()
        ctx.globalAlpha = 1
        const fade = ctx.createLinearGradient(0, 0, 0, Math.max(12, s + 8))
        const base = Qt.color(palette.card || palette.surface || "#211c2f")
        fade.addColorStop(0, Qt.rgba(base.r, base.g, base.b, 0))
        // Keep the bar tint, adding only enough backing for legible menu text.
        const backing = blurEnabled ? Math.max(0, (.65 - barAlpha) / Math.max(.001, 1 - barAlpha)) : .96
        fade.addColorStop(1, Qt.rgba(base.r, base.g, base.b, backing))
        ctx.fillStyle = fade
        ctx.fill()
        if (edgeAlpha > 0) {
            const stops = palette.stops || [palette.start || "#7886be", palette.end || "#933e9e"]
            ctx.globalAlpha = edgeAlpha
            ctx.strokeStyle = ramp(ctx, vertical ? stops.slice().reverse() : stops, vertical)
            ctx.lineWidth = 1
            ctx.stroke()
        }
        ctx.restore()
    }
}
