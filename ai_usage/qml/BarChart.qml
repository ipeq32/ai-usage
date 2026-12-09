import QtQuick
import "."

// Stacked column chart for token usage. buckets: [{key, <series id>: tokens, ..., total, cost}].
// Marks: <=24px columns, 4px rounded data end, 2px surface gap between stacked parts,
// hairline grid, rounded compact ticks, per-column hover tooltip.
Item {
    id: chart
    property var buckets: []
    property string step: "day"           // hour | day | week | month
    property var series: []
    property var names: ({})              // series id -> label for the tooltip
    property var colorOf: null            // optional function(series id) -> colour
    function seriesColor(id) { return colorOf ? colorOf(id) : Theme.agentColor(id) }
    function seriesName(id) { return id === "other" ? I18n.t("agent.other") : (names[id] || id) }
    property int hovered: -1
    implicitHeight: 150

    readonly property real maxValue: {
        var m = 0
        for (var i = 0; i < buckets.length; i++) m = Math.max(m, buckets[i].total)
        return m
    }
    // a clean axis top whose half is also a round number (the mid tick)
    readonly property real axisMax: {
        if (maxValue <= 0) return 1
        var p = Math.pow(10, Math.floor(Math.log(maxValue) / Math.LN10))
        var steps = [1, 1.2, 1.6, 2, 3, 4, 5, 6, 8, 10]
        for (var i = 0; i < steps.length; i++) if (steps[i] * p >= maxValue) return steps[i] * p
        return 10 * p
    }
    readonly property int axisWidth: 56
    readonly property real plotWidth: width - axisWidth
    readonly property real plotHeight: height - 20
    readonly property real slot: buckets.length ? plotWidth / buckets.length : plotWidth
    readonly property real barWidth: Math.max(2, Math.min(24, slot * 0.7))

    function label(key) {
        if (step === "hour") return key
        if (step === "month") return Fmt.day(key, "MMM")
        return Fmt.day(key, "d MMM")
    }
    function title(key) {
        if (step === "hour") return I18n.t("chart.hour", key)
        if (step === "week") return I18n.t("chart.week", Fmt.day(key, "d MMM"))
        if (step === "month") return Fmt.day(key, "MMMM yyyy")
        return Fmt.day(key, "d MMMM ddd")
    }

    // grid and ticks
    Repeater {
        model: 3
        delegate: Item {
            required property int index
            readonly property real value: chart.axisMax * index / 2
            y: chart.plotHeight - chart.plotHeight * index / 2
            width: chart.width
            Rectangle { x: chart.axisWidth; width: chart.plotWidth; height: 1; color: Theme.grid }
            T {
                width: chart.axisWidth - 8
                horizontalAlignment: Text.AlignRight
                y: -height / 2
                text: index === 0 ? "0" : Fmt.tokens(value)
                tone: "mute"; size: Theme.captionSm
                font.features: ({ "tnum": 1 })
            }
        }
    }

    // A count model keeps the columns alive across refreshes, so heights glide instead of popping.
    // What glides is each part's drawn height, never the scale: a scale that glides while the
    // values have already changed (another lens, another period) draws columns many times the
    // chart's height for a few frames. Heights are clamped to the plot, and a new column takes
    // its first height without animation (its first binding can see the previous scale).
    Repeater {
        model: chart.buckets.length
        delegate: Item {
            id: col
            required property int index
            readonly property var b: chart.buckets[index] || ({})
            x: chart.axisWidth + index * chart.slot
            width: chart.slot
            height: chart.plotHeight
            property bool settled: false
            readonly property bool glide: Motion.on && settled && !rise.running
            readonly property bool lit: chart.hovered === index
            // columns rise from the baseline on entrance, left to right
            property real grow: 1
            SequentialAnimation {
                id: rise
                PropertyAction { target: col; property: "grow"; value: 0 }
                PauseAnimation { duration: Math.min(360, col.index * 14) * Motion.scale }
                NumberAnimation { target: col; property: "grow"; to: 1; duration: Motion.slow + 120; easing.type: Easing.OutCubic }
            }
            function replay() { if (Motion.on) rise.restart() }
            Connections { target: Motion; function onEpochChanged() { col.replay() } }
            Component.onCompleted: { replay(); Qt.callLater(function () { col.settled = true }) }
            // stack from the baseline; only the top part gets the rounded end
            Column {
                anchors.bottom: parent.bottom
                anchors.horizontalCenter: parent.horizontalCenter
                width: chart.barWidth
                spacing: 2
                Repeater {
                    model: chart.series.slice().reverse()
                    delegate: Item {
                        required property string modelData
                        readonly property real value: (col.b[modelData] || 0) * col.grow
                        readonly property bool isTop: {
                            var order = chart.series.slice().reverse()
                            for (var i = 0; i < order.length; i++) if ((col.b[order[i]] || 0) > 0) return order[i] === modelData
                            return false
                        }
                        // the drawn share of the plot, never above it
                        readonly property real target: Math.min(chart.plotHeight, value * chart.plotHeight / chart.axisMax)
                        visible: target > 0.5
                        width: parent.width
                        height: Math.max(1, target - 2)
                        Behavior on height { enabled: col.glide; NumberAnimation { duration: Motion.slow; easing.type: Easing.OutCubic } }
                        clip: true
                        Rectangle {
                            width: parent.width
                            height: parent.height + (isTop ? 0 : 4)
                            radius: Math.min(4, parent.width / 2)
                            color: chart.seriesColor(modelData)
                            opacity: chart.hovered < 0 || col.lit ? 1 : 0.55
                            Behavior on opacity { NumberAnimation { duration: Motion.fast } }
                        }
                        Rectangle {  // square the baseline end
                            visible: isTop
                            anchors.bottom: parent.bottom
                            width: parent.width; height: Math.min(4, parent.height)
                            color: chart.seriesColor(modelData)
                            opacity: chart.hovered < 0 || col.lit ? 1 : 0.55
                            Behavior on opacity { NumberAnimation { duration: Motion.fast } }
                        }
                    }
                }
            }
            MouseArea {
                anchors.fill: parent
                hoverEnabled: true
                onEntered: chart.hovered = col.index
                onExited: if (chart.hovered === col.index) chart.hovered = -1
            }
        }
    }

    // x labels: first, middle and last bucket keep the axis readable
    Repeater {
        model: chart.buckets.length ? [0, Math.floor((chart.buckets.length - 1) / 2), chart.buckets.length - 1] : []
        delegate: T {
            required property int modelData
            readonly property real center: chart.axisWidth + (modelData + 0.5) * chart.slot
            visible: modelData >= 0 && (modelData === 0 || modelData !== chart.buckets.length - 1 || chart.buckets.length > 1)
            x: Math.max(chart.axisWidth, Math.min(chart.width - width, center - width / 2))
            y: chart.plotHeight + 4
            text: chart.buckets[modelData] ? chart.label(chart.buckets[modelData].key) : ""
            tone: "mute"; size: Theme.captionSm
        }
    }

    Tip {
        id: tip
        visible: chart.hovered >= 0 && !!chart.buckets[chart.hovered]
        // reads the bucket itself: on mouse exit `visible` can still be stale when this re-runs
        lines: {
            var b = chart.hovered >= 0 ? chart.buckets[chart.hovered] : null
            if (!b) return []
            var out = [{ text: chart.title(b.key), strong: true }, { text: I18n.t("tip.total", Fmt.tokens(b.total)) }]
            if (chart.series.length > 1)
                for (var i = 0; i < chart.series.length; i++) {
                    var id = chart.series[i]
                    if (b[id]) out.push({ text: chart.seriesName(id) + "  " + Fmt.tokens(b[id]), color: chart.seriesColor(id) })
                }
            out.push({ text: I18n.t("tip.cost", Fmt.money(b.cost)) })
            return out
        }
        x: Math.max(0, Math.min(chart.width - width, chart.axisWidth + (chart.hovered + 0.5) * chart.slot - width / 2))
        y: -height - 6
    }
}
