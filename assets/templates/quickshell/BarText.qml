import QtQuick

Text {
    required property var dashboardPalette
    required property int textSize

    textFormat: Text.PlainText
    renderType: Text.NativeRendering
    font.family: dashboardPalette.fontFamily || "Fira Sans"
    font.weight: dashboardPalette.fontWeight || Font.DemiBold
    font.pixelSize: textSize
    font.hintingPreference: Font.PreferVerticalHinting
}
