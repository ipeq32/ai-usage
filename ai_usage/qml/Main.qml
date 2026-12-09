import QtQuick
import QtQuick.Controls.Basic
import "."

// Root of the tray panel, the window and the Plasma widget's popup. Data comes from the Python
// backend as one JSON document, so nothing here depends on Qt type conversions.
Rectangle {
    id: root
    property bool compact: true
    property var st: JSON.parse(backend.stateJson)
    property real cornerRadius: 0
    readonly property bool wide: width >= 720
    readonly property var status: st.status || ({})
    readonly property bool busy: !!(status.busy || status.scanning)
    property string tab: (st.settings && st.settings.tab) || "limits"
    color: Theme.canvas
    radius: cornerRadius
    focus: true

    Connections {
        target: backend
        function onStateJsonChanged() { root.st = JSON.parse(backend.stateJson) }
        function onShowTab(name) { root.tab = name }
    }
    Binding { target: Theme; property: "dark"; value: root.st.dark !== false }
    Binding { target: Theme; property: "family"; value: root.st.font || Qt.application.font.family }
    Binding { target: I18n; property: "strings"; value: root.st.strings || ({}) }
    Binding { target: I18n; property: "locale"; value: root.st.locale || "tr_TR" }
    Binding { target: Motion; property: "scale"; value: root.st.motion !== undefined ? root.st.motion : 1 }
    Binding {
        target: Theme; property: "slotOf"
        value: {
            var map = { "codex": 0, "claude": 1 }
            var known = (root.st.tokens || {}).known || []
            for (var i = 0; i < known.length; i++)
                if (known[i].slot !== null && known[i].slot !== undefined) map[known[i].id] = known[i].slot
            return map
        }
    }

    // called when the panel, popup or window is shown: content slides in, meters fill, numbers count
    function intro() {
        enter.restart()
        Motion.replay()
    }
    onTabChanged: intro()

    Keys.onEscapePressed: backend.closePanel()
    Keys.onPressed: function (event) {
        if (event.modifiers & Qt.ControlModifier) {
            if (event.key === Qt.Key_R) { backend.refresh(); event.accepted = true }
            else if (event.key === Qt.Key_1) { root.pick("limits"); event.accepted = true }
            else if (event.key === Qt.Key_2) { root.pick("tokens"); event.accepted = true }
            else if (event.key === Qt.Key_Comma) { root.pick("settings"); event.accepted = true }
        }
    }
    function pick(name) { root.tab = name; backend.setOption("tab", name) }

    Item {
        id: header
        x: Theme.s3; y: Theme.s3
        width: parent.width - 2 * Theme.s3
        height: 32
        Tabs {
            id: tabs
            anchors.left: parent.left
            anchors.right: actions.left
            anchors.rightMargin: Theme.s2
            current: root.tab
            model: [{ key: "limits", label: I18n.t("tab.limits") }, { key: "tokens", label: I18n.t("tab.tokens") },
                    { key: "settings", label: I18n.t("tab.settings") }]
            onPicked: function (key) { root.pick(key) }
        }
        Row {
            id: actions
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: 4
            Btn {
                icon: "refresh"; kind: "quiet"
                busy: root.busy
                tip: I18n.t("action.refresh") + " (Ctrl+R)"
                onClicked: backend.refresh()
            }
            Btn {
                visible: root.compact
                icon: "expand"; kind: "quiet"
                tip: I18n.t("action.window")
                onClicked: backend.openWindow(root.tab)
            }
        }
    }

    // hairline under the header; while anything refreshes a light sweeps along it (Raycast's
    // loading bar under the search field)
    Item {
        id: rule
        anchors.top: header.bottom
        anchors.topMargin: Theme.s3 - 1
        width: parent.width
        height: 1
        clip: true
        Rectangle { anchors.fill: parent; color: Theme.hairline }
        Rectangle {
            id: sweep
            visible: root.busy
            width: Math.max(80, parent.width * 0.35)
            height: 1
            x: -width
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: "transparent" }
                GradientStop { position: 0.5; color: Theme.ink }
                GradientStop { position: 1; color: "transparent" }
            }
            NumberAnimation on x {
                running: root.busy && Motion.on && root.visible
                loops: Animation.Infinite
                from: -sweep.width; to: rule.width
                duration: 1100
                easing.type: Easing.InOutQuad
            }
        }
        Rectangle { anchors.fill: parent; visible: root.busy && !Motion.on; color: Theme.mute }
    }

    Item {
        id: body
        anchors.top: rule.bottom
        anchors.topMargin: Theme.s3
        anchors.bottom: footer.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: Theme.s3
        anchors.rightMargin: Theme.s3
        Banner {
            id: demo
            width: parent.width
            visible: !!root.status.demo
            tone: "info"
            text: I18n.t("status.demo")
        }
        Item {
            id: pages
            anchors.top: demo.visible ? demo.bottom : parent.top
            anchors.topMargin: demo.visible ? Theme.s2 : 0
            anchors.bottom: parent.bottom
            width: parent.width
            transform: Translate { id: shift }
            LimitsView { anchors.fill: parent; visible: root.tab === "limits"; st: root.st }
            TokensView { objectName: "tokensView"; anchors.fill: parent; visible: root.tab === "tokens"; st: root.st; wide: root.wide
                         onOpenSettings: { root.pick("settings"); settingsView.show("tokens", "aliases") } }
            SettingsView { id: settingsView; objectName: "settingsView"; anchors.fill: parent; visible: root.tab === "settings"; st: root.st }
            ParallelAnimation {
                id: enter
                NumberAnimation { target: pages; property: "opacity"; from: 0; to: 1; duration: Motion.base; easing.type: Easing.OutCubic }
                NumberAnimation { target: shift; property: "y"; from: Motion.on ? 6 : 0; to: 0; duration: Motion.base + 80; easing.type: Easing.OutCubic }
            }
        }
    }

    Rectangle {
        id: footer
        anchors.bottom: parent.bottom
        width: parent.width
        height: 30
        color: Theme.surface
        radius: root.cornerRadius
        // square the top corners when the root is rounded (only the bottom ones follow it)
        Rectangle { width: parent.width; height: parent.radius; color: parent.color; visible: parent.radius > 0 }
        Rectangle { width: parent.width; height: 1; color: Theme.hairline }
        // status: green when current, amber and breathing while refreshing, red on an error
        Rectangle {
            id: dot
            x: Theme.s3
            anchors.verticalCenter: parent.verticalCenter
            width: 6; height: 6; radius: 3
            color: root.status.error ? Theme.bad : root.busy ? Theme.warn : root.status.updated ? Theme.good : Theme.ash
            Behavior on color { ColorAnimation { duration: Motion.base } }
            SequentialAnimation on opacity {
                running: root.busy && Motion.on && root.visible
                loops: Animation.Infinite
                onRunningChanged: if (!running) dot.opacity = 1
                NumberAnimation { to: 0.35; duration: 600; easing.type: Easing.InOutSine }
                NumberAnimation { to: 1; duration: 600; easing.type: Easing.InOutSine }
            }
        }
        T {
            anchors.left: dot.right; anchors.leftMargin: Theme.s2
            anchors.right: keys.visible ? keys.left : parent.right
            anchors.rightMargin: Theme.s3
            anchors.verticalCenter: parent.verticalCenter
            text: root.status.error ? root.status.error
                  : root.status.busy ? I18n.t("status.busy")
                  : root.status.updated ? I18n.t("status.updated", Fmt.clock(root.status.updated), Fmt.span(root.st.settings ? root.st.settings.refresh : 60)) : ""
            size: Theme.captionSm
            color: root.status.error ? Theme.bad : Theme.ash
        }
        Row {
            id: keys
            visible: root.width >= 400
            anchors.right: parent.right
            anchors.rightMargin: Theme.s3
            anchors.verticalCenter: parent.verticalCenter
            spacing: 3
            Key { text: "Ctrl" }
            Key { text: "R" }
            T { leftPadding: 3; text: I18n.t("key.refresh"); tone: "ash"; size: Theme.captionSm; anchors.verticalCenter: parent.verticalCenter }
        }
    }
}
