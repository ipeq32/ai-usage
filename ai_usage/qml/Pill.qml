import QtQuick
import "."

// Small label badge. tone: neutral | good | warn | bad | info
Rectangle {
    property alias text: label.text
    property string tone: "neutral"
    implicitWidth: label.implicitWidth + 12
    implicitHeight: 18
    radius: 9
    color: tone === "good" ? Theme.goodSoft : tone === "warn" ? Theme.warnSoft : tone === "bad" ? Theme.badSoft
         : tone === "info" ? Theme.infoSoft : Theme.elevated
    border.width: tone === "neutral" ? 1 : 0
    border.color: Theme.hairline
    T {
        id: label
        anchors.centerIn: parent
        size: Theme.captionSm
        strong: true
        color: parent.tone === "good" ? Theme.good : parent.tone === "warn" ? Theme.warn
             : parent.tone === "bad" ? Theme.bad : parent.tone === "info" ? Theme.info : Theme.mute
    }
}
