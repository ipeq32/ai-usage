import QtQuick
import "."

Rectangle {
    property string label: ""
    property string value: ""
    property string hint: ""
    implicitHeight: column.implicitHeight + 16
    radius: Theme.radiusMd
    color: Theme.elevated
    border.width: 1
    border.color: Theme.hairline
    Column {
        id: column
        x: 10; y: 8
        width: parent.width - 20
        spacing: 2
        T { width: parent.width; text: parent.parent.label; tone: "mute"; size: Theme.captionSm }
        T { width: parent.width; text: parent.parent.value; tone: "ink"; strong: true; size: Theme.bodyMd }
        T { width: parent.width; visible: text !== ""; text: parent.parent.hint; tone: "ash"; size: Theme.captionSm }
    }
}
