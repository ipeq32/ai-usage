import QtQuick
import "."

// Inline message with icon + text (status colour never carries meaning alone).
Rectangle {
    id: banner
    property string text: ""
    property string tone: "warn"   // warn | bad | info | good
    property string action: ""
    signal activated()
    implicitHeight: row.implicitHeight + 12
    radius: Theme.radiusMd
    color: tone === "bad" ? Theme.badSoft : tone === "info" ? Theme.infoSoft : tone === "good" ? Theme.goodSoft : Theme.warnSoft
    Row {
        id: row
        x: 8; y: 6
        width: parent.width - 16
        spacing: 8
        Icon {
            name: banner.tone === "info" || banner.tone === "good" ? "info" : "alert"
            width: 14; height: 14
            y: 1
            color: banner.tone === "bad" ? Theme.bad : banner.tone === "info" ? Theme.info : banner.tone === "good" ? Theme.good : Theme.warn
        }
        T {
            width: parent.width - 22 - (link.visible ? link.width + 8 : 0)
            text: banner.text
            tone: "ink"; size: Theme.caption
            wrapMode: Text.WordWrap; elide: Text.ElideNone
        }
        T {
            id: link
            visible: banner.action !== ""
            text: banner.action
            tone: "ink"; strong: true; size: Theme.caption
            font.underline: true
            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: banner.activated() }
        }
    }
}
