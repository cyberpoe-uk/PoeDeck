pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import Quickshell.Io
import Quickshell.Services.Mpris

Item {
    id: media
    required property string root
    required property var palette
    required property color ink
    required property int textSize
    required property int barHeight
    property real maxWidth: 360
    signal clicked()
    readonly property var players: Mpris.players.values
    readonly property var player: players.find(p => p.isPlaying)
        || players.find(p => p.trackTitle && p.playbackState === MprisPlaybackState.Paused) || null
    property var wave: ({values: []})
    readonly property string title: player?.trackTitle || player?.identity || ""
    readonly property string artist: player?.trackArtist || ""
    property int clockTick: 0
    property real positionAtSample: 0
    property real sampledAt: 0
    function samplePosition() {
        positionAtSample = player?.position || 0
        sampledAt = Date.now()
    }
    onPlayerChanged: samplePosition()
    Connections {
        target: media.player
        function onPositionChanged() { media.samplePosition() }
        function onTrackTitleChanged() { media.samplePosition() }
    }
    readonly property real remaining: Math.max(0, (player?.length || 0) -
        positionAtSample - (clockTick >= 0 && player?.isPlaying ? (Date.now() - sampledAt) / 1000 : 0))
    function duration(value) {
        const seconds = Math.floor(value || 0)
        return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0")
    }
    visible: !!player
    TextMetrics {
        id: titleMetrics
        text: media.title
        font.pixelSize: media.textSize
    }
    implicitWidth: visible ? Math.min(maxWidth, Math.max(220, 128 + titleMetrics.width)) : 0
    implicitHeight: barHeight - 4

    Timer {
        interval: 250; running: media.visible; repeat: true
        onTriggered: media.clockTick++
    }
    FileView {
        id: waveReader
        path: media.root + "/state/waveform.json"
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onTextChanged: {
            try { media.wave = JSON.parse(text()) } catch (error) { /* Keep the last complete frame. */ }
        }
    }
    Rectangle {
        anchors.fill: parent
        radius: height / 2
        color: Qt.rgba(media.ink.r, media.ink.g, media.ink.b, .08)
        border.color: Qt.rgba(media.ink.r, media.ink.g, media.ink.b, .16)
        border.width: 1
    }
    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 10
        anchors.rightMargin: 6
        anchors.topMargin: 4
        anchors.bottomMargin: 4
        spacing: 8
        Rectangle {
            Layout.preferredWidth: Math.min(26, media.barHeight - 14)
            Layout.preferredHeight: Layout.preferredWidth
            radius: 6
            clip: true
            color: "transparent"
            Image {
                anchors.fill: parent
                source: media.player?.trackArtUrl || ""
                fillMode: Image.PreserveAspectCrop
                smooth: true
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 1
            Text {
                Layout.fillWidth: true
                text: media.title
                color: media.ink
                font.pixelSize: media.textSize
                elide: Text.ElideRight
            }
            Waveform {
                Layout.fillWidth: true
                Layout.preferredHeight: 8
                values: media.wave.values || []
                ink: media.ink
                artUrl: media.player?.trackArtUrl || ""
            }
        }
        Text {
            text: media.player?.length > 0 ? "−" + media.duration(media.remaining) : ""
            color: media.ink
            font.pixelSize: Math.max(9, media.textSize - 2)
        }
    }
    MouseArea { anchors.fill: parent; onClicked: media.clicked() }
}
