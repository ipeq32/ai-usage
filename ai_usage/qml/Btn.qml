import QtQuick
import QtQuick.Controls.Basic
import "."

// Pill button. kind: "primary" (the single action colour), "ghost" or "quiet".
Rectangle {
    id: btn
    property string text: ""
    property string icon: ""
    property string kind: "ghost"
    property bool busy: false
    property string tip: ""
    readonly property alias hovered: area.containsMouse
    signal clicked()
    implicitHeight: 30
    implicitWidth: row.implicitWidth + (text ? 24 : 14)
    radius: Theme.radiusMd
    opacity: enabled ? 1 : 0.45
    color: kind === "primary" ? (area.pressed ? Qt.darker(Theme.primary, 1.1) : Theme.primary)
         : area.containsMouse ? Theme.hover : (kind === "quiet" ? "transparent" : Theme.elevated)
    border.width: kind === "ghost" ? 1 : 0
    border.color: Theme.hairline
    scale: area.pressed && enabled ? 0.97 : 1
    Behavior on color { ColorAnimation { duration: Motion.fast } }
    Behavior on scale { enabled: Motion.on; NumberAnimation { duration: Motion.fast; easing.type: Easing.OutCubic } }
    Accessible.role: Accessible.Button
    Accessible.name: text || tip
    ToolTip.visible: tip !== "" && area.containsMouse
    ToolTip.text: tip
    ToolTip.delay: 500
    activeFocusOnTab: enabled
    Keys.onSpacePressed: if (enabled) clicked()
    Keys.onReturnPressed: if (enabled) clicked()
    Row {
        id: row
        anchors.centerIn: parent
        spacing: 6
        Icon {
            id: glyph
            visible: btn.icon !== ""
            name: btn.icon
            anchors.verticalCenter: parent.verticalCenter
            color: btn.kind === "primary" ? Theme.primaryInk : Theme.body
            RotationAnimation on rotation { id: spin; running: btn.busy && btn.visible; loops: Animation.Infinite; from: 0; to: 360; duration: 900 }
            NumberAnimation { id: settle; target: glyph; property: "rotation"; to: 360; duration: Motion.base; easing.type: Easing.OutCubic
                              onFinished: glyph.rotation = 0 }
            Connections { target: btn; function onBusyChanged() { if (!btn.busy) { if (Motion.on) settle.restart(); else glyph.rotation = 0 } } }
        }
        T {
            visible: btn.text !== ""
            text: btn.text
            strong: true
            size: Theme.bodySm
            color: btn.kind === "primary" ? Theme.primaryInk : Theme.ink
            anchors.verticalCenter: parent.verticalCenter
        }
    }
    Rectangle {
        anchors.fill: parent; anchors.margins: -2; radius: parent.radius + 2
        color: "transparent"; border.width: 2; border.color: Theme.info; visible: btn.activeFocus
    }
    MouseArea {
        id: area
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: btn.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: if (btn.enabled) btn.clicked()
    }
}
