import QtQuick
import "."

// Segmented control. model: [{key, label}]. The active pill slides between segments.
// flat: a second-level bar (a page inside a tab) with a sliding underline instead of a pill,
// so it never reads as a copy of the main tabs above it.
Rectangle {
    id: tabs
    property var model: []
    property string current: ""
    property bool compact: false
    property bool flat: false
    signal picked(string key)
    implicitHeight: compact ? 26 : 32
    implicitWidth: row.implicitWidth + 6
    radius: Theme.radiusMd
    color: flat ? "transparent" : Theme.elevated
    border.width: flat ? 0 : 1
    border.color: Theme.hairline
    Accessible.role: Accessible.PageTabList
    readonly property int count: model.length
    readonly property real cell: count ? (width - 6 - 2 * (count - 1)) / count : 0
    readonly property int labelSize: compact ? Theme.caption : Theme.bodySm
    FontMetrics { id: metrics; font.family: Theme.family; font.pixelSize: tabs.labelSize; font.weight: Font.DemiBold }
    // flat bars share the width by label length, so a long label ("Yönlendiriciler") is not cut
    // at the popup's narrowest; segmented bars keep equal cells
    readonly property var widths: {
        var room = width - 6 - 2 * Math.max(0, count - 1)
        if (!flat || !count) return model.map(function () { return cell })
        var natural = model.map(function (m) { return metrics.advanceWidth(m.label) + 20 })
        var sum = natural.reduce(function (a, b) { return a + b }, 0)
        var extra = (room - sum) / count
        return natural.map(function (w) { return extra >= 0 ? w + extra : w * room / sum })
    }
    function offset(i) { var x = 0; for (var k = 0; k < i; k++) x += widths[k] + 2; return x }
    readonly property int active: {
        for (var i = 0; i < count; i++) if (model[i].key === current) return i
        return -1
    }
    Rectangle { visible: tabs.flat; anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.hairline }
    Rectangle {
        id: pill
        visible: tabs.active >= 0
        x: 3 + tabs.offset(Math.max(0, tabs.active)) + (tabs.flat ? 6 : 0)
        y: tabs.flat ? tabs.height - 2 : 3
        width: (tabs.widths[Math.max(0, tabs.active)] || 0) - (tabs.flat ? 12 : 0)
        height: tabs.flat ? 2 : tabs.height - 6
        radius: tabs.flat ? 1 : Theme.radiusSm
        color: tabs.flat ? Theme.ink : Theme.hover
        border.width: tabs.flat ? 0 : 1
        border.color: Theme.hairlineStrong
        Behavior on x { enabled: Motion.on; NumberAnimation { duration: Motion.base + 40; easing.type: Easing.OutCubic } }
        Behavior on width { enabled: Motion.on && tabs.flat; NumberAnimation { duration: Motion.base + 40; easing.type: Easing.OutCubic } }
    }
    Row {
        id: row
        anchors.fill: parent
        anchors.margins: 3
        anchors.bottomMargin: tabs.flat ? 4 : 3
        spacing: 2
        Repeater {
            model: tabs.model
            delegate: Rectangle {
                required property var modelData
                required property int index
                readonly property bool selected: index === tabs.active
                height: row.height
                width: tabs.widths[index] || 0
                radius: Theme.radiusSm
                color: !selected && area.containsMouse ? Theme.rowHover : "transparent"
                Behavior on color { ColorAnimation { duration: Motion.fast } }
                Accessible.role: Accessible.PageTab
                Accessible.name: modelData.label
                T {
                    anchors.centerIn: parent
                    width: Math.min(implicitWidth, parent.width - 8)
                    horizontalAlignment: Text.AlignHCenter
                    text: modelData.label
                    color: parent.selected ? Theme.ink : area.containsMouse ? Theme.body : Theme.mute
                    strong: parent.selected
                    size: tabs.labelSize
                    Behavior on color { ColorAnimation { duration: Motion.fast } }
                }
                MouseArea {
                    id: area
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: tabs.picked(modelData.key)
                }
            }
        }
    }
}
