pragma ComponentBehavior: Bound
import QtQuick

// Continue the bar's gradient and alpha throughout the joined menu.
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
