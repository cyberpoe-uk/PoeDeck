pragma ComponentBehavior: Bound
import QtQuick

// One pixel of overlap at either end lets the curve meet the two inset strokes.
// This extension lives outside the panel input mask and its reserved work area.
Canvas {
    id: corner
    required property bool mirrorSide
    required property color fillColor
    required property color edgeColor
    required property real topAlpha
    required property real topEdge
    transform: Scale { origin.x: corner.width / 2; xScale: corner.mirrorSide ? -1 : 1 }

    onWidthChanged: requestPaint()
    onVisibleChanged: requestPaint()
    onFillColorChanged: requestPaint()
    onEdgeColorChanged: requestPaint()
    onTopAlphaChanged: requestPaint()
    onTopEdgeChanged: requestPaint()

    onPaint: {
        const ctx = getContext("2d")
        ctx.clearRect(0, 0, width, height)
        if (!visible || width < 2) return
        const r = width - 1
        ctx.beginPath()
        ctx.moveTo(1, 1)
        ctx.lineTo(width, 1)
        ctx.arc(width, height, r, 1.5 * Math.PI, Math.PI, true)
        ctx.closePath()
        ctx.fillStyle = Qt.rgba(fillColor.r, fillColor.g, fillColor.b, topAlpha)
        ctx.fill()
        ctx.beginPath()
        ctx.arc(width, height, r + .5, Math.PI, 1.5 * Math.PI, false)
        ctx.strokeStyle = Qt.rgba(edgeColor.r, edgeColor.g, edgeColor.b, topEdge)
        ctx.lineWidth = 1
        ctx.stroke()
    }
}
