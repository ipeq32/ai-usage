pragma Singleton
import QtQuick

// Design tokens from DESIGN.md (Raycast-inspired, see DESIGN.md in the project root).
// Dark is the native system; the light variant is derived from the same token names.
QtObject {
    property bool dark: true

    // surface ladder: elevation comes from these steps, never from shadows
    readonly property color canvas: dark ? "#07080a" : "#f4f4f5"
    readonly property color surface: dark ? "#0d0d0d" : "#ffffff"
    readonly property color elevated: dark ? "#101111" : "#f7f7f8"
    readonly property color card: dark ? "#121314" : "#ffffff"
    readonly property color hover: dark ? "#1a1b1c" : "#efeff1"
    readonly property color hairline: dark ? "#242728" : "#e4e4e7"
    readonly property color hairlineStrong: dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.14)
    readonly property color grid: dark ? "#26282a" : "#ececee"
    // keycap: the faint key-top gradient
    readonly property color keyTop: dark ? "#18191a" : "#ffffff"
    readonly property color keyBottom: dark ? "#0d0d0d" : "#f0f0f2"
    // hovered rows inside a card: one notch up from the card itself
    readonly property color rowHover: dark ? Qt.rgba(1, 1, 1, 0.04) : Qt.rgba(0, 0, 0, 0.035)

    // text inks
    readonly property color ink: dark ? "#f4f4f6" : "#101113"
    readonly property color body: dark ? "#cdcdcd" : "#36373b"
    readonly property color mute: dark ? "#9c9c9d" : "#64656a"
    readonly property color ash: dark ? "#6a6b6c" : "#8d8e93"

    // the single action colour: white pill on dark, ink pill on light
    readonly property color primary: dark ? "#ffffff" : "#101113"
    readonly property color primaryInk: dark ? "#000000" : "#ffffff"

    // status (meters and banners only; always paired with a label)
    readonly property color good: dark ? "#59d499" : "#16884f"
    readonly property color warn: dark ? "#ffc533" : "#a36b00"
    readonly property color bad: dark ? "#ff6161" : "#d23434"
    readonly property color info: dark ? "#57c1ff" : "#1f6fc9"
    readonly property color goodSoft: dark ? Qt.rgba(0.35, 0.83, 0.6, 0.15) : Qt.rgba(0.09, 0.53, 0.31, 0.10)
    readonly property color warnSoft: dark ? Qt.rgba(1, 0.77, 0.2, 0.15) : Qt.rgba(0.64, 0.42, 0, 0.10)
    readonly property color badSoft: dark ? Qt.rgba(1, 0.38, 0.38, 0.15) : Qt.rgba(0.82, 0.2, 0.2, 0.10)
    readonly property color infoSoft: dark ? Qt.rgba(0.34, 0.76, 1, 0.15) : Qt.rgba(0.12, 0.44, 0.79, 0.10)

    // chart series: six categorical slots, validated together for CVD and contrast on both
    // card surfaces (dataviz validator). Colour follows the agent, never its rank: slotOf is
    // the fixed agent -> slot map the service derives from the recorded history.
    readonly property var series: dark ? ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23"]
                                       : ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]
    readonly property color codex: series[0]
    readonly property color claude: series[1]
    readonly property color other: series[2]          // single-series charts and token types
    readonly property color restSeries: dark ? "#6a6b6c" : "#a1a1a6"   // agents past the last slot
    property var slotOf: ({ "codex": 0, "claude": 1 })
    // sequential ramp (heat map): one hue that is no agent's identity colour
    readonly property color seq: dark ? "#8f7cf7" : "#6b55d9"
    function agentColor(agent) {
        var slot = slotOf[agent]
        return slot !== undefined && slot !== null ? series[slot] : restSeries
    }

    // shape and rhythm
    readonly property int radiusXs: 4
    readonly property int radiusSm: 6
    readonly property int radiusMd: 8
    readonly property int radiusLg: 10
    readonly property int s1: 4
    readonly property int s2: 8
    readonly property int s3: 12
    readonly property int s4: 16
    readonly property int s5: 24

    // type: Inter with ss03 when installed, otherwise the platform sans
    property string family: Qt.application.font.family
    readonly property var features: ({ "calt": 1, "kern": 1, "liga": 1, "ss03": 1 })
    readonly property int captionSm: 11
    readonly property int caption: 12
    readonly property int bodySm: 13
    readonly property int bodyMd: 14
    readonly property int heading: 16
    readonly property int hero: 30
}
