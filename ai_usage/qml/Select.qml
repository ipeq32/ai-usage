import QtQuick
import QtQuick.Controls.Basic
import "."

// Drop-down. model: [{key, label}]; value is the selected key.
ComboBox {
    id: box
    property string value: ""
    signal picked(string key)
    textRole: "label"
    valueRole: "key"
    implicitHeight: 30
    font.family: Theme.family
    font.pixelSize: Theme.bodySm
    function sync() { var i = indexOfValue(value); if (i >= 0 && i !== currentIndex) currentIndex = i }
    onValueChanged: sync()
    onModelChanged: sync()
    onCountChanged: sync()
    Component.onCompleted: sync()
    onActivated: function(index) { box.picked(model[index].key) }
    background: Rectangle {
        radius: Theme.radiusMd
        color: box.hovered ? Theme.hover : Theme.elevated
        Behavior on color { ColorAnimation { duration: Motion.fast } }
        border.width: 1
        border.color: box.visualFocus ? Theme.info : Theme.hairline
    }
    contentItem: T {
        leftPadding: 10
        rightPadding: 26
        text: box.displayText
        tone: "ink"
    }
    indicator: Icon {
        name: "chevron"
        x: box.width - width - 8
        y: (box.height - height) / 2
        width: 14; height: 14
        color: box.hovered ? Theme.body : Theme.mute
        rotation: box.popup.visible ? 180 : 0
        Behavior on rotation { enabled: Motion.on; NumberAnimation { duration: Motion.base; easing.type: Easing.OutCubic } }
    }
    delegate: ItemDelegate {
        required property var modelData
        required property int index
        width: ListView.view ? ListView.view.width : box.width
        height: 28
        highlighted: box.highlightedIndex === index
        contentItem: T { text: modelData.label; tone: modelData.key === box.value ? "ink" : "body"; strong: modelData.key === box.value }
        background: Rectangle {
            radius: Theme.radiusSm; color: parent.highlighted ? Theme.hover : "transparent"
            Behavior on color { ColorAnimation { duration: Motion.fast } }
        }
    }
    popup: Popup {
        y: box.height + 4
        transformOrigin: Item.Top
        enter: Transition {
            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Motion.fast }
            NumberAnimation { property: "scale"; from: 0.96; to: 1; duration: Motion.base; easing.type: Easing.OutCubic }
        }
        exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Motion.fast } }
        width: Math.max(box.width, 160)
        padding: 4
        implicitHeight: Math.min(contentItem.implicitHeight + 8, 320)
        contentItem: ListView {
            clip: true
            implicitHeight: contentHeight
            model: box.popup.visible ? box.delegateModel : null
            currentIndex: box.highlightedIndex
            // long lists (40+ API services) scroll: show that they do
            ScrollIndicator.vertical: ScrollIndicator { }
        }
        background: Rectangle { radius: Theme.radiusMd; color: Theme.elevated; border.width: 1; border.color: Theme.hairlineStrong }
    }
}
