pragma ComponentBehavior: Bound

import QtQuick
import Quickshell

BarButton {
    id: tile
    required property var apps
    property bool showApps: true
    property int buttonSize: 34
    implicitWidth: Math.max(buttonSize, contentItem.implicitWidth + leftPadding + rightPadding)
    property int maximumHeight: 34
    implicitHeight: Math.min(buttonSize - 6, maximumHeight)
    explanation: "Workspace " + text + (apps.length ? ": " + apps.map(app => app.name).join(", ") : "")

    background: Rectangle {
        radius: 8
        color: tile.selected ? "#f5f1ff" : tile.hovered || tile.visualFocus ? tile.tinted(.32) : tile.base
        border.color: tile.visualFocus || tile.hovered ? tile.accent : tile.selected ? "#ddd3fa" : tile.poePalette.border || "#407f7593"
    }

    contentItem: Row {
        id: contents
        spacing: 5
        Text {
            anchors.verticalCenter: contents.verticalCenter
            text: tile.text
            color: tile.selected ? "#262033" : tile.foreground
            font.pixelSize: Math.max(12, Math.min(tile.implicitHeight - 4, Math.round(tile.buttonSize * .38)))
            font.weight: Font.DemiBold
        }
        Repeater {
            model: tile.showApps ? tile.apps : []
            delegate: Image {
                required property var modelData
                readonly property string icon: modelData.path || modelData.icon
                anchors.verticalCenter: contents.verticalCenter
                width: 16
                height: 16
                sourceSize: Qt.size(16, 16)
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
