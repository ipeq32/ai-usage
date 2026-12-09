import QtQuick
import QtQuick.Shapes
import "."

// Circular gauge: the arc is the remaining share and carries severity, like the tray icon.
Item {
    id: ring
    property real value: 0            // 0..100 remaining
    property color color: Theme.good
    property real thickness: 6
    property real grow: 1             // entrance progress
    property real level: value
    implicitWidth: 64
    implicitHeight: 64
    readonly property real radius: Math.min(width, height) / 2 - thickness / 2
    Behavior on level { enabled: Motion.on; NumberAnimation { duration: Motion.slow; easing.type: Easing.OutCubic } }
    NumberAnimation { id: intro; target: ring; property: "grow"; from: 0; to: 1; duration: Motion.fill; easing.type: Easing.OutQuart }
    function replay() { if (Motion.on) intro.restart() }
    Connections { target: Motion; function onEpochChanged() { ring.replay() } }
    Component.onCompleted: replay()
    Shape {
        anchors.fill: parent
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: Theme.dark ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.07)
            strokeWidth: ring.thickness
            fillColor: "transparent"
            PathAngleArc { centerX: ring.width / 2; centerY: ring.height / 2; radiusX: ring.radius; radiusY: ring.radius; startAngle: 0; sweepAngle: 360 }
        }
        ShapePath {
            strokeColor: ring.level * ring.grow > 0.5 ? ring.color : "transparent"
            strokeWidth: ring.thickness
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            PathAngleArc {
                centerX: ring.width / 2; centerY: ring.height / 2; radiusX: ring.radius; radiusY: ring.radius
                startAngle: -90
                sweepAngle: 3.6 * Math.max(0, Math.min(100, ring.level)) * ring.grow
            }
        }
    }
}
