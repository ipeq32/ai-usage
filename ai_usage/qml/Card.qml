import QtQuick
import "."

// Surface-ladder card with a hairline border; children stack in a column.
// order >= 0 gives it an entrance (fade and a short rise), staggered by position.
Rectangle {
    id: card
    default property alias content: column.data
    property int padding: Theme.s3
    property alias spacing: column.spacing
    property int order: -1
    implicitHeight: column.implicitHeight + 2 * padding
    radius: Theme.radiusLg
    color: Theme.card
    border.width: 1
    border.color: Theme.hairline
    transform: Translate { id: lift }
    Column {
        id: column
        x: parent.padding; y: parent.padding
        width: parent.width - 2 * parent.padding
        spacing: Theme.s2
    }
    SequentialAnimation {
        id: entrance
        PropertyAction { target: card; property: "opacity"; value: 0 }
        PropertyAction { target: lift; property: "y"; value: Motion.rise }
        PauseAnimation { duration: Math.min(6, Math.max(0, card.order)) * Motion.stagger }
        ParallelAnimation {
            NumberAnimation { target: card; property: "opacity"; to: 1; duration: Motion.base + 60; easing.type: Easing.OutCubic }
            NumberAnimation { target: lift; property: "y"; to: 0; duration: Motion.base + 140; easing.type: Easing.OutCubic }
        }
    }
    function replay() { if (card.order >= 0 && Motion.on) entrance.restart() }
    Connections { target: Motion; function onEpochChanged() { card.replay() } }
    Component.onCompleted: replay()     // a card that appears later (new account) fades in too
}
