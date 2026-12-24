pragma ComponentBehavior: Bound

import QtQuick
import Quickshell

BarButton {
    id: tile
    required property var apps
    property bool showApps: true
    property int iconLimit: 0
    readonly property var visibleApps: !iconsVisible ? [] : iconLimit > 0 ? apps.slice(0, iconLimit) : apps
    readonly property int overflowCount: iconsVisible ? apps.length - visibleApps.length : 0
    explanation: "Workspace " + text + (apps.length ? ": " + apps.map(app => app.name).join(", ") : "")

    flat: true
    property string workspaceStyle: "classic"
    readonly property bool minimal: workspaceStyle === "minimal"
    readonly property bool iconsVisible: workspaceStyle === "applications" ||
                                         (showApps && (workspaceStyle === "classic" || pillShape))
    indicatorOnly: minimal || workspaceStyle === "dots"
    pillShape: workspaceStyle === "pills"
    alwaysOutlined: !indicatorOnly
    property real expansion: pillShape && selected ? buttonSize * .35 : 0
    Behavior on expansion { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
    implicitWidth: indicatorOnly ? buttonSize :
                   Math.max(buttonSize, contentItem.implicitWidth + leftPadding + rightPadding)
    leftPadding: indicatorOnly ? 0 : sleek ? Math.max(7, (buttonSize + expansion - contentItem.implicitWidth) / 2) : Math.round(buttonSize * .18)

    opacity: (sleek || indicatorOnly) && !hasHighlight && apps.length === 0 ? .52 : 1
    Behavior on opacity { NumberAnimation { duration: 250; easing.type: Easing.OutQuint } }

    contentItem: Row {
        leftPadding: tile.expansion / 2
        rightPadding: leftPadding
        id: contents
        spacing: 5
        Rectangle {
            visible: tile.indicatorOnly
            anchors.verticalCenter: contents.verticalCenter
            readonly property real diameter: Math.max(4, Math.round(tile.iconSize * (tile.minimal ? .32 : .54)))
            width: tile.buttonSize
            height: tile.implicitHeight
            color: "transparent"
            Rectangle {
                anchors.centerIn: parent
                height: parent.diameter
                width: tile.selected ? Math.round(tile.buttonSize * .8) : height
                radius: height / 2
                color: tile.selected || tile.apps.length || tile.minimal ? tile.foreground : "transparent"
                border.width: tile.minimal ? 0 : 1
                border.color: tile.foreground
                scale: tile.down ? .9 : tile.hovered || tile.visualFocus ? 1.18 : 1
                Behavior on width { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
                Behavior on scale { NumberAnimation { duration: 140 } }
            }
        }
        BarText {
            visible: !tile.indicatorOnly && (tile.workspaceStyle !== "applications" || !tile.apps.length)
            anchors.verticalCenter: contents.verticalCenter
            text: tile.text
            color: tile.ink
            dashboardPalette: tile.poePalette
            textSize: tile.textSize
        }
        Repeater {
            model: tile.visibleApps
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
        BarText {
            anchors.verticalCenter: contents.verticalCenter
            visible: tile.overflowCount > 0
            text: "+" + tile.overflowCount
            color: tile.ink
            dashboardPalette: tile.poePalette
            textSize: tile.textSize
        }
    }
}
