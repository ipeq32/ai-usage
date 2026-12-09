import QtQuick
import "."

// Floating tooltip card: lines is [{text, color?, strong?}]
Rectangle {
    id: tip
    property var lines: []
    visible: false
    z: 100
    width: column.implicitWidth + 20
    height: column.implicitHeight + 14
    radius: Theme.radiusMd
    color: Theme.elevated
    border.width: 1
    border.color: Theme.hairlineStrong
    Column {
        id: column
        x: 10; y: 7
        spacing: 3
        Repeater {
            model: tip.lines
            delegate: Row {
                required property var modelData
                spacing: 6
                Rectangle {
                    visible: !!modelData.color
                    width: 8; height: 8; radius: 2
                    color: modelData.color || "transparent"
                    anchors.verticalCenter: parent.verticalCenter
                }
                T { text: modelData.text; tone: modelData.strong ? "ink" : "body"; strong: !!modelData.strong; size: Theme.caption }
            }
        }
    }
}
