import QtQuick
import "."

// For someone who uses Claude only in the desktop app or on claude.ai: AI Usage reads Claude's
// limits with Claude Code's sign-in. One button opens a terminal that installs Claude Code (if it
// is missing) and starts its browser sign-in; the commands are shown so nothing runs unseen.
Column {
    id: setup
    property var info: ({})          // settings.claudeSetup: installed, command, failed
    readonly property bool installed: !!info.installed
    spacing: 8

    T {
        width: parent.width
        text: setup.installed ? I18n.t("setup.claudeLogin") : I18n.t("setup.claudeInstall")
        tone: "body"; size: Theme.caption
        wrapMode: Text.WordWrap; elide: Text.ElideNone
    }
    Rectangle {
        width: parent.width
        height: command.implicitHeight + 12
        radius: Theme.radiusSm
        color: Theme.elevated
        border.width: 1; border.color: Theme.hairline
        TextEdit {
            id: command
            x: 8; y: 6
            width: parent.width - 16
            text: setup.info.command || "claude"
            readOnly: true; selectByMouse: true
            color: Theme.ink
            font.family: "monospace"; font.pixelSize: Theme.caption
            wrapMode: TextEdit.WrapAnywhere
        }
    }
    Btn {
        kind: "primary"
        icon: setup.installed ? "user" : "download"
        text: setup.installed ? I18n.t("setup.loginBtn") : I18n.t("setup.installBtn")
        onClicked: backend.setupClaude()
    }
    T {
        width: parent.width
        visible: !!setup.info.failed
        text: I18n.t("setup.noTerminal")
        tone: "mute"; size: Theme.caption
        wrapMode: Text.WordWrap; elide: Text.ElideNone
    }
    T {
        width: parent.width
        text: I18n.t("setup.after")
        tone: "mute"; size: Theme.caption
        wrapMode: Text.WordWrap; elide: Text.ElideNone
    }
}
