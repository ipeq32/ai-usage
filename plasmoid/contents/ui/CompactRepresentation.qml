import QtQuick
import QtQuick.Layouts
import QtQuick.Shapes
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.kirigami as Kirigami

// Panel icon: the remaining share of the tightest window as a ring with the number inside.
MouseArea {
    id: compact

    readonly property bool vertical: Plasmoid.formFactor === PlasmaCore.Types.Vertical
    readonly property bool planar: Plasmoid.formFactor === PlasmaCore.Types.Planar
    readonly property var value: root.iconValue          // null while nothing current is known
    readonly property bool known: value !== null && value !== undefined
    readonly property color tone: !known ? Kirigami.Theme.disabledTextColor
                                  : value <= 10 ? Kirigami.Theme.negativeTextColor
                                  : value <= 30 ? Kirigami.Theme.neutralTextColor
                                  : Kirigami.Theme.positiveTextColor
    readonly property real size: Math.min(width, height)
    property real shown: known ? value : 0
    Behavior on shown { NumberAnimation { duration: Kirigami.Units.longDuration * 2; easing.type: Easing.OutCubic } }

    Layout.minimumWidth: vertical ? Kirigami.Units.iconSizes.small : height
    Layout.minimumHeight: vertical ? width : Kirigami.Units.iconSizes.small
    Layout.preferredWidth: planar ? Kirigami.Units.iconSizes.large : (vertical ? -1 : height)
    Layout.preferredHeight: planar ? Kirigami.Units.iconSizes.large : (vertical ? width : -1)

    hoverEnabled: true
    acceptedButtons: Qt.LeftButton | Qt.MiddleButton
    onClicked: mouse => {
        if (mouse.button === Qt.MiddleButton)
            root.backendRef.refresh()
        else
            root.expanded = !root.expanded
    }
    Accessible.role: Accessible.Button
    Accessible.name: root.toolTipMainText
    Accessible.description: root.toolTipSubText

    Item {
        id: glyph
        anchors.centerIn: parent
        width: Math.round(compact.size * 0.92)
        height: width
        scale: compact.pressed ? 0.92 : compact.containsMouse ? 1.05 : 1
        Behavior on scale { NumberAnimation { duration: Kirigami.Units.shortDuration; easing.type: Easing.OutCubic } }
        readonly property real stroke: Math.max(2, Math.round(width / 9))
        readonly property real radius: width / 2 - stroke / 2
        Shape {
            anchors.fill: parent
            preferredRendererType: Shape.CurveRenderer
            ShapePath {
                strokeColor: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.25)
                strokeWidth: glyph.stroke
                fillColor: "transparent"
                PathAngleArc { centerX: glyph.width / 2; centerY: glyph.height / 2; radiusX: glyph.radius; radiusY: glyph.radius; startAngle: 0; sweepAngle: 360 }
            }
            ShapePath {
                strokeColor: compact.known && compact.shown > 0 ? compact.tone : "transparent"
                strokeWidth: glyph.stroke
                fillColor: "transparent"
                capStyle: ShapePath.RoundCap
                PathAngleArc {
                    centerX: glyph.width / 2; centerY: glyph.height / 2; radiusX: glyph.radius; radiusY: glyph.radius
                    startAngle: -90
                    sweepAngle: 3.6 * Math.max(2, Math.min(100, compact.shown))
                }
            }
        }
        Text {
            anchors.centerIn: parent
            readonly property string label: compact.known ? String(Math.round(compact.shown)) : "–"
            text: label
            color: Kirigami.Theme.textColor
            font.bold: true
            font.pixelSize: Math.max(7, glyph.width * (label.length >= 3 ? 0.30 : 0.38))
            font.features: ({ "tnum": 1 })
        }
    }
}
