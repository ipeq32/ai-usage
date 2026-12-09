import QtQuick
import "."

// Text that wears the theme's type and ink.
Text {
    property string tone: "body"   // ink | body | mute | ash
    property int size: Theme.bodySm
    property bool strong: false
    color: tone === "ink" ? Theme.ink : tone === "mute" ? Theme.mute : tone === "ash" ? Theme.ash : Theme.body
    font.family: Theme.family
    font.features: Theme.features
    font.pixelSize: size
    font.weight: strong ? Font.DemiBold : Font.Normal
    font.letterSpacing: size <= 12 ? 0.2 : 0.1
    elide: Text.ElideRight
    verticalAlignment: Text.AlignVCenter
    textFormat: Text.PlainText
}
