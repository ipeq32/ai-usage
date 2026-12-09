import QtQuick
import "."

// Labelled switch row with an optional description and small tags after the label
// (tags: [{text, tone}], tone as in Pill).
Item {
    id: toggle
    property string text: ""
    property string description: ""
    property var tags: []
    property bool checked: false
    signal toggled(bool on)
    implicitHeight: Math.max(28, labels.implicitHeight)
    opacity: enabled ? 1 : 0.45
    Accessible.role: Accessible.CheckBox
    Accessible.name: text
    Accessible.checked: checked
    activeFocusOnTab: true
    Keys.onSpacePressed: if (enabled) toggled(!checked)
    Column {
        id: labels
        anchors.left: parent.left
        anchors.right: track.left
        anchors.rightMargin: Theme.s3
        anchors.verticalCenter: parent.verticalCenter
        spacing: 2
        Flow {
            width: parent.width
            spacing: 6
            T { width: Math.min(implicitWidth, parent.width); text: toggle.text; tone: "ink"; wrapMode: Text.WordWrap; elide: Text.ElideNone }
            Repeater {
                model: toggle.tags
                delegate: Pill { required property var modelData; text: modelData.text; tone: modelData.tone || "neutral"; y: 0 }
            }
        }
        T { width: parent.width; visible: toggle.description !== ""; text: toggle.description; tone: "mute"; size: Theme.caption; wrapMode: Text.WordWrap; elide: Text.ElideNone }
    }
    Rectangle {
        id: track
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        width: 34; height: 20; radius: 10
        color: toggle.checked ? Theme.primary : Theme.hover
        Behavior on color { ColorAnimation { duration: Motion.base } }
        border.width: toggle.activeFocus ? 2 : 1
        border.color: toggle.activeFocus ? Theme.info : Theme.hairline
        Rectangle {
            width: 14; height: 14; radius: 7
            y: 3
            x: toggle.checked ? parent.width - width - 3 : 3
            color: toggle.checked ? Theme.primaryInk : Theme.mute
            Behavior on x { enabled: Motion.on; NumberAnimation { duration: Motion.base; easing.type: Easing.OutCubic } }
            Behavior on color { ColorAnimation { duration: Motion.base } }
        }
    }
    MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: if (toggle.enabled) toggle.toggled(!toggle.checked)
    }
}
