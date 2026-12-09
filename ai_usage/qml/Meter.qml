import QtQuick
import "."

// Quota meter: the fill is the used share and carries severity; a tick marks where usage
// would be if spread evenly over the window (the pace line). The fill sweeps in on entrance
// and glides when a refresh moves it.
Item {
    id: meter
    property real used: 0          // 0..100
    property real expected: -1     // elapsed share of the window, -1 when unknown
    property bool muted: false     // stale or not current
    property real level: used
    property real grow: 1
    readonly property color tone: muted ? Theme.ash : used >= 90 ? Theme.bad : used >= 70 ? Theme.warn : Theme.good
    implicitHeight: 8
    Accessible.role: Accessible.ProgressBar
    Behavior on level { enabled: Motion.on; NumberAnimation { duration: Motion.slow; easing.type: Easing.OutCubic } }
    NumberAnimation { id: intro; target: meter; property: "grow"; from: 0; to: 1; duration: Motion.fill; easing.type: Easing.OutQuart }
    function replay() { if (Motion.on) intro.restart() }
    Connections { target: Motion; function onEpochChanged() { meter.replay() } }
    Component.onCompleted: replay()
    Rectangle {
        id: track
        anchors.fill: parent
        radius: height / 2
        color: Theme.hover
    }
    Rectangle {
        readonly property real full: track.width * Math.min(100, Math.max(0, meter.level)) / 100 * meter.grow
        width: Math.max(meter.used > 0 ? Math.min(height, full * 4) : 0, full)
        height: parent.height
        radius: height / 2
        color: meter.tone
        Behavior on color { ColorAnimation { duration: Motion.slow } }
    }
    Rectangle {
        visible: meter.expected >= 0 && meter.expected <= 100 && !meter.muted
        x: Math.max(0, Math.min(track.width - width, track.width * meter.expected / 100 - width / 2))
        y: -3
        width: 2
        height: parent.height + 6
        radius: 1
        color: Theme.ink
        opacity: 0.7 * Math.min(1, meter.grow * 1.4)
    }
}
