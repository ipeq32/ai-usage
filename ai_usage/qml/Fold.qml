import QtQuick
import "."

// A closed group: one muted line (title, and the names it hides) that opens to its children.
// Used for the tools and agents that are not on this computer, so the rows that matter come first.
Column {
    id: fold
    property string title: ""
    property string summary: ""
    property bool open: false
    default property alias content: body.data
    spacing: Theme.s2

    Item {
        id: head
        width: parent.width
        height: Math.max(22, label.implicitHeight)
        activeFocusOnTab: true
        Accessible.role: Accessible.Button
        Accessible.name: fold.title
        Keys.onSpacePressed: fold.open = !fold.open
        Keys.onReturnPressed: fold.open = !fold.open
        Rectangle {
            anchors.fill: parent; anchors.margins: -3; radius: Theme.radiusSm
            color: area.containsMouse ? Theme.rowHover : "transparent"
            border.width: head.activeFocus ? 2 : 0; border.color: Theme.info
        }
        Icon {
            id: chevron
            name: "chevron"
            width: 14; height: 14
            y: 2
            color: Theme.mute
            rotation: fold.open ? 0 : -90
            Behavior on rotation { enabled: Motion.on; NumberAnimation { duration: Motion.base; easing.type: Easing.OutCubic } }
        }
        Column {
            id: label
            x: 20
            width: parent.width - 20
            spacing: 2
            T { width: parent.width; text: fold.title; tone: "mute"; size: Theme.caption; strong: true; wrapMode: Text.WordWrap; elide: Text.ElideNone }
            T {
                width: parent.width
                visible: !fold.open && fold.summary !== ""
                text: fold.summary
                tone: "ash"; size: Theme.captionSm
                wrapMode: Text.WordWrap; elide: Text.ElideNone
            }
        }
        MouseArea { id: area; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: fold.open = !fold.open }
    }
    Column {
        id: body
        width: parent.width
        spacing: Theme.s2
        visible: fold.open
    }
}
