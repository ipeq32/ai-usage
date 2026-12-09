import QtQuick
import QtQuick.Controls.Basic
import "."

TextField {
    id: field
    implicitHeight: 30
    color: Theme.ink
    placeholderTextColor: Theme.ash
    selectionColor: Theme.info
    font.family: Theme.family
    font.pixelSize: Theme.bodySm
    leftPadding: 10
    rightPadding: 10
    background: Rectangle {
        radius: Theme.radiusMd
        color: Theme.elevated
        border.width: field.activeFocus ? 2 : 1
        border.color: field.activeFocus ? Theme.info : Theme.hairline
    }
}
