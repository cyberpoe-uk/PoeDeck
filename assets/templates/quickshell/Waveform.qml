pragma ComponentBehavior: Bound
import QtQuick

Canvas {
    id: wave
    required property var values
    required property color ink
    property string artUrl: ""
    property var artColors: []
    readonly property var fallbackColors: ["#fb923c", "#a855f7", "#3b82f6"]
    canvasSize: Qt.size(width, Math.max(32, height))
    onValuesChanged: requestPaint()
    onInkChanged: requestPaint()
    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()
    onArtColorsChanged: requestPaint()
    onArtUrlChanged: {
        artColors = []
        if (artUrl) loadImage(artUrl)
    }
    onImageLoaded: {
        if (!artUrl || !isImageLoaded(artUrl)) return
        try {
            const ctx = getContext("2d")
            ctx.drawImage(artUrl, 0, 0, 32, 32)
            const pixels = ctx.getImageData(0, 0, 32, 32).data
            const buckets = new Map()
            for (let index = 0; index < pixels.length; index += 4) {
                if (pixels[index + 3] < 128) continue
                const rgb = [pixels[index], pixels[index + 1], pixels[index + 2]]
                const key = rgb.map(channel => Math.floor(channel / 24)).join(",")
                const entry = buckets.get(key) || {count: 0, rgb: rgb, bucket: rgb.map(channel => Math.floor(channel / 24))}
                entry.count++
                buckets.set(key, entry)
            }
            const ranked = [...buckets.values()].sort((a, b) =>
                b.count * (12 + Math.max(...b.bucket) - Math.min(...b.bucket)) -
                a.count * (12 + Math.max(...a.bucket) - Math.min(...a.bucket)))
            const chosen = []
            for (const entry of ranked) {
                if (chosen.every(other => entry.bucket.reduce((sum, value, i) => sum + (value - other.bucket[i]) ** 2, 0) >= 4))
                    chosen.push(entry)
                if (chosen.length === 3) break
            }
            for (const entry of ranked) {
                if (chosen.length === 3) break
                if (!chosen.includes(entry)) chosen.push(entry)
            }
            artColors = chosen.map(entry => Qt.rgba(...entry.rgb.map(value => value / 255), 1))
        } catch (error) {
            artColors = []
        }
        requestPaint()
    }
    onPaint: {
        const ctx = getContext("2d")
        ctx.clearRect(0, 0, width, height)
        const levels = values.length ? values : [0, 0]
        const colors = artColors.length ? artColors : fallbackColors
        ctx.save()
        ctx.scale(width / 320, height / 32)
        for (const layer of [[0, .28, .65], [7, .22, .7], [15, .15, .85]]) {
            const gradient = ctx.createLinearGradient(0, 0, 320, 0)
            colors.forEach((color, index) => gradient.addColorStop(index / Math.max(1, colors.length - 1), color))
            ctx.beginPath()
            ctx.moveTo(0, 30)
            const points = [{x: 0, y: 30}]
            for (let index = 0; index < levels.length; index++)
                points.push({x: index * 320 / Math.max(1, levels.length - 1),
                             y: 30 - Math.max(0, Math.min(100, levels[(index + layer[0]) % levels.length])) * layer[1]})
            points.push({x: 320, y: 30})
            for (let index = 1; index < points.length - 1; index++) {
                const point = points[index], next = points[index + 1]
                ctx.quadraticCurveTo(point.x, point.y, (point.x + next.x) / 2, (point.y + next.y) / 2)
            }
            ctx.lineTo(320, 30)
            ctx.closePath()
            ctx.globalAlpha = layer[2]
            ctx.fillStyle = gradient
            ctx.fill()
        }
        ctx.restore()
    }
}
