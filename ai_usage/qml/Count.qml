import QtQuick
import "."

// A number that counts up on entrance and glides to new values.
T {
    id: count
    property real value: 0
    property var format: function (v) { return Fmt.num(v) }
    property real shown: value
    text: format(shown)
    font.features: ({ "tnum": 1 })
    Behavior on shown { enabled: Motion.on; NumberAnimation { duration: Motion.slow; easing.type: Easing.OutCubic } }
    NumberAnimation { id: intro; target: count; property: "shown"; from: 0; to: count.value; duration: Motion.fill; easing.type: Easing.OutQuart }
    function replay() { if (Motion.on && count.value > 0) intro.restart() }
    Connections { target: Motion; function onEpochChanged() { count.replay() } }
    Component.onCompleted: replay()
}
