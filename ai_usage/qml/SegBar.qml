import QtQuick
import "."

// One whole split into parts (thin segmented bar). parts: [{label, value, color}]
Item {
    id: bar
    property var parts: []
    readonly property real total: parts.reduce(function (s, p) { return s + Math.max(0, p.value) }, 0)
    implicitHeight: 8
    property real grow: 1
    NumberAnimation { id: intro; target: bar; property: "grow"; from: 0; to: 1; duration: Motion.fill; easing.type: Easing.OutQuart }
    Connections { target: Motion; function onEpochChanged() { if (Motion.on) intro.restart() } }
    Component.onCompleted: if (Motion.on) intro.restart()
    Row {
        height: parent.height
        width: parent.width * bar.grow
        clip: true
        spacing: 2
        Repeater {
            model: bar.parts
            delegate: Rectangle {
                required property var modelData
                required property int index
                visible: modelData.value > 0
                height: bar.height
                width: bar.total > 0 ? Math.max(2, (bar.width - 2 * (bar.parts.length - 1)) * modelData.value / bar.total) : 0
                radius: height / 2
                color: modelData.color
            }
        }
    }
}
