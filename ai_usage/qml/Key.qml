import QtQuick
import "."

// Keycap glyph for shortcut hints (Raycast's one "depth" decoration: a faint key-top gradient).
Rectangle {
    property alias text: label.text
    implicitWidth: Math.max(18, label.implicitWidth + 10)
    implicitHeight: 18
    radius: Theme.radiusXs
    border.width: 1
    border.color: Theme.hairline
    gradient: Gradient {
        GradientStop { position: 0; color: Theme.keyTop }
        GradientStop { position: 1; color: Theme.keyBottom }
    }
    T { id: label; anchors.centerIn: parent; tone: "mute"; size: Theme.captionSm; strong: true }
}
