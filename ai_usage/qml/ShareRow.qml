import QtQuick
import "."

// Table row with a thin share bar; rows with details expand (chevron) to show them.
Item {
    id: row
    property string title: ""
    property string subtitle: ""
    property string badge: ""
    property string value: ""
    property string money: ""
    property real share: 0
    property color swatch: Theme.ash
    property var details: []       // [[label, value], ...]
    property bool open: false
    property real level: share
    property real grow: 1
    readonly property bool expandable: details.length > 0
    implicitHeight: body.implicitHeight + 10
    Behavior on level { enabled: Motion.on; NumberAnimation { duration: Motion.slow; easing.type: Easing.OutCubic } }
    NumberAnimation { id: intro; target: row; property: "grow"; from: 0; to: 1; duration: Motion.fill; easing.type: Easing.OutQuart }
    function replay() { if (Motion.on) intro.restart() }
    Connections { target: Motion; function onEpochChanged() { row.replay() } }
    Component.onCompleted: replay()

    // hover: the command-palette row lift, one notch above the card
    Rectangle {
        anchors.fill: parent
        anchors.leftMargin: -6
        anchors.rightMargin: -6
        radius: Theme.radiusSm
        color: area.containsMouse && row.expandable ? Theme.rowHover : "transparent"
        Behavior on color { ColorAnimation { duration: Motion.fast } }
    }
    Column {
        id: body
        width: parent.width
        y: 5
        spacing: 5
        Item {
            width: parent.width
            height: 18
            Rectangle { id: sw; width: 8; height: 8; radius: 2; color: row.swatch; anchors.verticalCenter: parent.verticalCenter }
            T {
                id: name
                anchors.left: sw.right; anchors.leftMargin: 8
                anchors.verticalCenter: parent.verticalCenter
                width: Math.min(implicitWidth, parent.width - 200)
                text: row.title; tone: "ink"
            }
            Pill { visible: row.badge !== ""; text: row.badge; tone: "info"; anchors.left: name.right; anchors.leftMargin: 6; anchors.verticalCenter: parent.verticalCenter }
            Icon {
                id: chevron
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                width: row.expandable ? 12 : 0; height: 12
                visible: row.expandable
                name: "chevron"
                color: area.containsMouse ? Theme.body : Theme.ash
                rotation: row.open ? 180 : 0
                Behavior on rotation { enabled: Motion.on; NumberAnimation { duration: Motion.base; easing.type: Easing.OutCubic } }
            }
            T {
                id: amount
                anchors.right: chevron.left; anchors.rightMargin: row.expandable ? 6 : 0
                anchors.verticalCenter: parent.verticalCenter
                width: 64
                horizontalAlignment: Text.AlignRight
                text: row.money; tone: "mute"; size: Theme.caption
                font.features: ({ "tnum": 1 })
            }
            T {
                anchors.right: amount.left; anchors.rightMargin: 8
                anchors.verticalCenter: parent.verticalCenter
                text: row.value; tone: "ink"; strong: true
                font.features: ({ "tnum": 1 })
            }
        }
        Rectangle {
            width: parent.width; height: 4; radius: 2; color: Theme.hover
            Rectangle {
                readonly property real full: parent.width * Math.max(0, Math.min(1, row.level)) * row.grow
                width: Math.max(row.share > 0 ? Math.min(4, full * 4) : 0, full); height: 4; radius: 2; color: row.swatch
            }
        }
        T { visible: row.subtitle !== ""; width: parent.width; text: row.subtitle; tone: "mute"; size: Theme.captionSm }
        Item {
            id: drawer
            width: parent.width
            height: row.open ? grid.implicitHeight + 2 : 0
            visible: height > 0
            clip: true
            opacity: row.open ? 1 : 0
            Behavior on height { enabled: Motion.on; NumberAnimation { duration: Motion.slow; easing.type: Easing.OutCubic } }
            Behavior on opacity { enabled: Motion.on; NumberAnimation { duration: Motion.base } }
            Grid {
                id: grid
                y: 2
                width: parent.width
                columns: 2
                columnSpacing: Theme.s3
                rowSpacing: 3
                Repeater {
                    model: row.expandable ? row.details : []
                    delegate: Item {
                        required property var modelData
                        width: (body.width - Theme.s3) / 2
                        height: 16
                        T { width: parent.width - value.implicitWidth - 8; text: modelData[0]; tone: "mute"; size: Theme.caption }
                        T { id: value; anchors.right: parent.right; width: Math.min(implicitWidth, parent.width * 0.7); text: modelData[1]; tone: "body"; size: Theme.caption; elide: Text.ElideMiddle; font.features: ({ "tnum": 1 }) }
                    }
                }
            }
        }
    }
    MouseArea {
        id: area
        anchors.fill: parent
        hoverEnabled: true
        enabled: row.expandable
        cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: row.open = !row.open
    }
}
