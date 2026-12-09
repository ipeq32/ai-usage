import QtQuick
import "."

// A settings card: a title, an optional one-line explanation under it and an optional badge
// (a count, "connected") on the right, so a closed card still says what it holds.
Card {
    id: section
    property string title: ""
    property string hint: ""
    property string badge: ""
    property string badgeTone: "neutral"
    spacing: Theme.s3
    Item {
        width: parent.width
        height: head.implicitHeight
        Column {
            id: head
            width: parent.width - (pill.visible ? pill.width + Theme.s2 : 0)
            spacing: 3
            T { width: parent.width; text: section.title; tone: "ink"; strong: true; size: Theme.bodyMd }
            T {
                width: parent.width
                visible: section.hint !== ""
                text: section.hint
                tone: "mute"; size: Theme.caption
                wrapMode: Text.WordWrap; elide: Text.ElideNone
            }
        }
        Pill { id: pill; visible: section.badge !== ""; text: section.badge; tone: section.badgeTone; anchors.right: parent.right; y: 1 }
    }
}
