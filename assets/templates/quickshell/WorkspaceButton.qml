pragma ComponentBehavior: Bound

import QtQuick
import Quickshell

BarButton {
    id: tile
    required property var apps
    property bool showApps: true
    explanation: "Workspace " + text + (apps.length ? ": " + apps.map(app => app.name).join(", ") : "")

    flat: true
    alwaysOutlined: true

    contentItem: Row {
        id: contents
        spacing: 5
        BarText {
            anchors.verticalCenter: contents.verticalCenter
            text: tile.text
            color: tile.ink
            dashboardPalette: tile.poePalette
            textSize: tile.textSize
        }
        Repeater {
            model: tile.showApps ? tile.apps : []
            delegate: Image {
                required property var modelData
                readonly property string icon: modelData.path || modelData.icon
                anchors.verticalCenter: contents.verticalCenter
                opacity: tile.hasHighlight ? 1 : .88
                width: tile.iconSize
                height: tile.iconSize
                sourceSize: Qt.size(tile.iconSize, tile.iconSize)
                fillMode: Image.PreserveAspectFit
                source: icon.startsWith("/") ? "file://" + encodeURI(icon)
                                             : Quickshell.iconPath(icon, "application-x-executable")
                onStatusChanged: {
                    if (status === Image.Error) {
                        const fallback = Quickshell.iconPath("application-x-executable")
                        if (String(source) !== fallback)
                            source = fallback
                    }
                }
            }
        }
    }
}
