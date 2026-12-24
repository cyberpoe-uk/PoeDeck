pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Services.Pipewire

// Keep the applet's menu handles alive while navigating nested device lists.
ColumnLayout {
    id: devices
    required property var popup
    readonly property bool mixer: popup.page === "audio"
    // For streams, isSink denotes playback (Stream/Output/Audio).
    // Only bind their audio controls while the dropdown is open.
    readonly property var streams: mixer ? Pipewire.nodes.values.filter(node =>
        node.isStream && node.isSink && node.audio) : []
    readonly property var output: Pipewire.defaultAudioSink
    readonly property var input: Pipewire.defaultAudioSource
    readonly property var endpoints: mixer ? Pipewire.nodes.values.filter(node =>
        !node.isStream && node.audio) : []
    property string expanded: ""
    spacing: devices.popup.rowGap
    PwObjectTracker { objects: devices.streams.concat(devices.endpoints) }

    function deviceName(node) {
        return node?.description || node?.nickname || node?.name || "Unavailable"
    }

    component Entry: BarButton {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Layout.preferredHeight: devices.popup.rowHeight
        menuEntry: true
        flat: devices.popup.connected
        poePalette: devices.popup.entryPalette
    }

    component Selector: ColumnLayout {
        id: selector
        required property bool sink
        readonly property string field: sink ? "Output" : "Input"
        readonly property var current: sink ? devices.output : devices.input
        readonly property var choices: devices.endpoints.filter(node => node.isSink === sink)
        readonly property bool expanded: devices.expanded === field
        property string pending: ""
        property bool failed: false
        spacing: devices.popup.rowGap
        Layout.fillWidth: true

        function choose(node) {
            devices.expanded = ""
            failed = false
            if (node === current) return
            pending = node.name
            if (sink) Pipewire.preferredDefaultAudioSink = node
            else Pipewire.preferredDefaultAudioSource = node
            verify.restart()
        }
        Timer {
            id: verify
            interval: 2000
            onTriggered: selector.failed = selector.current?.name !== selector.pending
        }
        Entry {
            text: selector.current?.nickname || devices.deviceName(selector.current)
            explanation: selector.field + " · " + text
            enabled: selector.choices.length > 0
            rightPadding: 26
            selected: selector.expanded
            onClicked: devices.expanded = selector.expanded ? "" : selector.field
            BarText {
                anchors { right: parent.right; rightMargin: 10; verticalCenter: parent.verticalCenter }
                text: selector.expanded ? "▴" : "▾"
                dashboardPalette: parent.poePalette
                color: parent.ink
                textSize: 14
            }
        }
        Repeater {
            model: selector.expanded ? selector.choices : []
            delegate: Entry {
                required property var modelData
                Layout.leftMargin: 8
                text: (selected ? "✓  " : "") + devices.deviceName(modelData)
                selected: modelData === selector.current
                Layout.preferredHeight: Math.max(devices.popup.rowHeight, contentItem.implicitHeight + 10)
                contentItem: BarText {
                    dashboardPalette: parent.poePalette
                    color: parent.ink
                    text: parent.text
                    wrapMode: Text.Wrap
                    verticalAlignment: Text.AlignVCenter
                    textSize: 13
                }
                onClicked: selector.choose(modelData)
            }
        }
        BarText {
            visible: selector.failed
            dashboardPalette: devices.popup.entryPalette
            color: dashboardPalette.foreground || "#ffffff"
            textSize: 12
            text: "Could not switch " + selector.field.toLowerCase() + ". Try again."
        }
    }

    component Level: ColumnLayout {
        id: level
        required property var node
        readonly property var audio: node?.audio
        readonly property var metadata: node?.properties || ({})
        readonly property string app: metadata["application.name"] || node?.nickname || node?.name || "Application"
        readonly property string media: metadata["media.name"] || ""
        property string heading: ""
        readonly property bool master: heading !== ""
        Layout.fillWidth: true
        spacing: 1
        Entry {
            iconName: level.heading === "Input" ? (level.audio?.muted ? "microphone-muted" : "microphone")
                      : level.audio?.muted ? "audio-volume-muted-symbolic" : "audio-volume-high-symbolic"
            text: level.master ? level.heading : level.app
            rightPadding: 56
            explanation: text + (level.audio?.muted ? " · Unmute" : " · Mute")
            enabled: !!level.audio
            onClicked: level.audio.muted = !level.audio.muted
            Keys.onLeftPressed: level.audio.volume = Math.max(0, level.audio.volume - .05)
            Keys.onRightPressed: level.audio.volume = Math.min(1, level.audio.volume + .05)
            BarText {
                anchors { right: parent.right; rightMargin: 8; verticalCenter: parent.verticalCenter }
                text: level.audio?.muted ? "Muted" : Math.round((level.audio?.volume || 0) * 100) + "%"
                dashboardPalette: parent.poePalette
                color: parent.ink
                textSize: 12
            }
        }
        BarText {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.leftMargin: 9
            Layout.rightMargin: 9
            visible: !level.master && text && text !== level.app
            text: level.media
            elide: Text.ElideRight
            dashboardPalette: devices.popup.entryPalette
            color: dashboardPalette.foreground || "#ffffff"
            opacity: .8
            textSize: 12
        }
        Item {
            Layout.fillWidth: true
            Layout.leftMargin: 9
            Layout.rightMargin: 9
            implicitHeight: 17
            readonly property real fraction: Math.min(1, level.audio?.volume || 0)
            Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width
                height: 4
                radius: 2
                color: devices.popup.palette.foreground || "#ffffff"
                opacity: .22
            }
            Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width * parent.fraction
                height: 4
                radius: 2
                color: devices.popup.palette.accent || "#91b6ed"
                opacity: level.audio?.muted ? .45 : 1
                Rectangle {
                    x: parent.width - width / 2
                    anchors.verticalCenter: parent.verticalCenter
                    width: 10; height: 10; radius: 5
                    color: parent.color
                }
            }
            MouseArea {
                anchors.fill: parent
                enabled: !!level.audio
                preventStealing: true
                cursorShape: Qt.PointingHandCursor
                function adjust(x) { level.audio.volume = Math.max(0, Math.min(1, x / width)) }
                onPressed: event => adjust(event.x)
                onPositionChanged: event => { if (pressed) adjust(event.x) }
            }
        }
    }

    Level { visible: devices.mixer; node: devices.output; heading: "Output" }
    Selector { visible: devices.mixer; sink: true }
    Level { visible: devices.mixer; node: devices.input; heading: "Input" }
    Selector { visible: devices.mixer; sink: false }
    BarText {
        visible: devices.mixer
        Layout.topMargin: 8
        Layout.leftMargin: 8
        text: devices.streams.length ? "Playback" : "No playback streams"
        dashboardPalette: devices.popup.entryPalette
        color: dashboardPalette.foreground || "#ffffff"
        textSize: 13
        opacity: .8
    }
    Entry {
        visible: devices.mixer && !devices.streams.length
        text: "▶   Play Spotify in background"
        onClicked: devices.popup.launch(["/usr/bin/python3", devices.popup.root + "/scripts/media-actions.py", "resume"])
    }
    Repeater {
        model: devices.streams
        delegate: Level {
            required property var modelData
            node: modelData
        }
    }
    Entry {
        visible: devices.mixer
        text: "Open Spotify"
        iconName: "open-menu-symbolic"
        sleekIcon: "panels-top-left"
        onClicked: devices.popup.launch(["/usr/bin/python3", devices.popup.root + "/scripts/desktop.py", "spotify"])
    }
    Entry {
        visible: devices.mixer
        text: "Audio settings"
        iconName: "audio-volume-high-symbolic"
        sleekIcon: "sliders-horizontal"
        onClicked: devices.popup.action("volume")
    }

    Loader {
        Layout.fillWidth: true
        active: !devices.mixer
        visible: active
        property var handle: devices.popup.trigger?.modelData?.menu ?? null
        sourceComponent: branch
    }
    Component {
        id: branch
        ColumnLayout {
            id: group
            property var nextEntry: null
            spacing: devices.popup.rowGap
            QsMenuOpener {
                id: opener
                menu: group.parent?.handle ?? null
                onMenuChanged: group.nextEntry = null
            }
            Entry {
                visible: !!group.nextEntry
                text: "‹  Back"
                onClicked: group.nextEntry = null
            }
            Entry {
                visible: !group.nextEntry && !rows.count
                enabled: false
                text: "No actions available"
            }
            Repeater {
                id: rows
                model: group.nextEntry ? [] : opener.children.values.filter(item => !item.isSeparator && (item.text || item.icon))
                delegate: Entry {
                    required property var modelData
                    enabled: modelData.enabled
                    wrapLabel: true
                    Layout.preferredHeight: Math.max(devices.popup.rowHeight, contentItem.implicitHeight + 8)
                    opacity: enabled ? 1 : .65
                    selected: modelData.checkState === Qt.Checked
                    readonly property string page: devices.popup.page
                    appIcon: page === "tray" ? modelData.icon || "" : ""
                    iconName: !enabled && !appIcon ? "" : page === "bluetooth" ? "bluetooth-symbolic"
                              : page === "network" ? "network-wired-symbolic"
                              : /^(quit|exit|close)$/i.test(text) ? "system-shutdown-symbolic" : "open-menu-symbolic"
                    sleekIcon: page === "bluetooth" ? "bluetooth" : page === "network" ? "ethernet-port"
                               : /^(show|open) /i.test(text) ? "panels-top-left"
                               : /settings|preferences/i.test(text) ? "settings" : ""
                    text: modelData.text.replace(/^_|(\s)_/g, "$1")
                    rightPadding: selected || modelData.hasChildren ? 24 : 8
                    BarText {
                        anchors { right: parent.right; rightMargin: 9; verticalCenter: parent.verticalCenter }
                        text: parent.modelData.hasChildren ? "›" : parent.selected ? "✓" : ""
                        dashboardPalette: parent.poePalette
                        color: parent.ink
                        textSize: 15
                    }
                    onClicked: {
                        if (modelData.hasChildren) {
                            group.nextEntry = modelData
                        } else {
                            modelData.triggered()
                            devices.popup.close()
                        }
                    }
                }
            }
            Loader {
                Layout.fillWidth: true
                visible: active
                active: !!group.nextEntry
                property var handle: group.nextEntry
                sourceComponent: branch
            }
        }
    }
}
