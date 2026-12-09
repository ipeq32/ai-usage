pragma Singleton
import QtQuick

// Motion tokens. The Raycast write-up stops at static states, so motion follows its in-product
// feel: quick, small and without bounce. Colour and hover changes are fast, content moves a few
// pixels at most, and only meters, rings and counters take longer, so values read as "filling".
// scale follows the desktop's animation speed (Plasma) and 0 turns every animation off.
QtObject {
    property real scale: 1
    property int epoch: 0                 // bumped when a view appears: entrances replay
    readonly property bool on: scale > 0
    readonly property int fast: Math.round(120 * scale)     // hover, press, colour
    readonly property int base: Math.round(200 * scale)     // tab content, switches, popups
    readonly property int slow: Math.round(320 * scale)     // expanding rows, value changes
    readonly property int fill: Math.round(720 * scale)     // meters, rings, counters on entrance
    readonly property int stagger: Math.round(40 * scale)   // delay between neighbouring cards
    readonly property int rise: 8                            // entrance travel in px
    function replay() { epoch++ }
}
