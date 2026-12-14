import QtQuick
import QtQuick.Controls.Basic
import "."

Flickable {
    id: view
    property var st: ({})
    property real now: Date.now() / 1000
    contentHeight: column.height + Theme.s4
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

    readonly property var accounts: st.accounts || []
    readonly property var settings: st.settings || ({})

    // the list's filter: by provider and by where the numbers come from. It only narrows the
    // list: the ring above and the panel icon still use every included account.
    function distinct(field) {
        var seen = {}, out = []
        for (var i = 0; i < accounts.length; i++) {
            var value = accounts[i][field]
            if (value && !seen[value]) { seen[value] = true; out.push(value) }
        }
        return out
    }
    readonly property var providers: distinct("provider")
    // a card for one login read in several places counts under each of its origins
    function originsOf(a) { return a.origins && a.origins.length ? a.origins : [a.origin] }
    readonly property var origins: {
        var seen = {}, out = []
        for (var i = 0; i < accounts.length; i++) {
            var list = originsOf(accounts[i])
            for (var j = 0; j < list.length; j++)
                if (list[j] && !seen[list[j]]) { seen[list[j]] = true; out.push(list[j]) }
        }
        return out
    }
    // a stored choice that no current account has (a source was removed) shows everything
    readonly property string provider: providers.indexOf(settings.limits_provider) >= 0 ? settings.limits_provider : "all"
    readonly property string origin: origins.indexOf(settings.limits_origin) >= 0 ? settings.limits_origin : "all"
    readonly property bool filtered: provider !== "all" || origin !== "all"
    // only the first check counts as loading: a refresh every minute must not hide the cards below
    readonly property bool loading: !!(st.status && st.status.busy && !st.status.updated)
    readonly property var shown: accounts.filter(function (a) {
        return (provider === "all" || a.provider === provider) && (origin === "all" || originsOf(a).indexOf(origin) >= 0)
    })
    // the window that drives the tray number: least remaining among current, included windows
    // of the kinds chosen for the icon in the settings
    readonly property var kinds: settings.icon_window === "session" ? [300] : settings.icon_window === "weekly" ? [10080] : [300, 10080]
    // The service picks it, as for the icon: a used-up account is skipped while another one can
    // still be used. Worked out here only when an older service does not send its choice.
    readonly property var picked: st.icon && st.icon.tightest ? st.icon.tightest : null
    readonly property var tightest: {
        if (picked) {
            var hit = accounts.filter(function (a) { return a.key === picked.key })[0]
            if (hit && hit.windows[picked.window]) return { a: hit, w: hit.windows[picked.window] }
        }
        var best = null
        for (var i = 0; i < accounts.length; i++) {
            var a = accounts[i]
            if (!a.included || a.stale) continue
            for (var j = 0; j < a.windows.length; j++) {
                var w = a.windows[j]
                if (!w.general || !w.fresh || kinds.indexOf(w.minutes) < 0) continue
                if (!best || w.remaining < best.w.remaining) best = { a: a, w: w }
            }
        }
        return best
    }

    Timer { interval: 30000; running: view.visible; repeat: true; onTriggered: view.now = Date.now() / 1000 }

    Column {
        id: column
        width: view.width
        spacing: Theme.s3

        // the tightest window: a ring like the tray icon, its number counting up on entrance
        Card {
            id: hero
            width: parent.width
            visible: view.tightest !== null
            order: 0
            readonly property real remain: view.tightest ? view.tightest.w.remaining : 0
            readonly property color tone: remain <= 10 ? Theme.bad : remain <= 30 ? Theme.warn : Theme.good
            Item {
                width: parent.width
                height: Math.max(64, heroText.height)
                Ring {
                    id: gauge
                    width: 64; height: 64
                    anchors.verticalCenter: parent.verticalCenter
                    value: hero.remain
                    color: hero.tone
                }
                Count {
                    anchors.centerIn: gauge
                    value: gauge.value
                    format: function (v) { return Fmt.pct(Math.round(v)) }
                    tone: "ink"; strong: true; size: Theme.heading
                }
                Column {
                    id: heroText
                    anchors.left: gauge.right; anchors.leftMargin: Theme.s4
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 3
                    T { width: parent.width; text: I18n.t("limits.tightest"); tone: "ink"; strong: true; size: Theme.bodyMd }
                    T {
                        width: parent.width
                        text: view.tightest ? view.tightest.a.provider + (view.tightest.a.plan ? " " + view.tightest.a.plan : "") + " · "
                              + (view.tightest.w.kind === "session" ? I18n.t("win.session") : I18n.t("win.weekly")) : ""
                        tone: "body"; size: Theme.caption
                    }
                    T {
                        width: parent.width
                        visible: text !== ""
                        text: view.tightest && view.tightest.w.reset ? I18n.t("limits.resetsShort", Fmt.span(view.tightest.w.reset - view.now)) : ""
                        tone: "mute"; size: Theme.caption
                    }
                    T {
                        // used-up accounts the number leaves out, and when the first one opens again
                        objectName: "skippedLine"
                        width: parent.width
                        visible: text !== ""
                        readonly property var p: view.picked
                        readonly property bool timed: !!(p && p.opens && p.opens > view.now)
                        text: !p ? "" : p.allUsed ? (timed ? I18n.t("limits.allUsed", Fmt.span(p.opens - view.now)) : "")
                              : !p.skipped ? "" : timed ? I18n.t("limits.skipped", p.skipped, Fmt.span(p.opens - view.now))
                              : I18n.t("limits.skippedNoTime", p.skipped)
                        tone: "mute"; size: Theme.caption
                        wrapMode: Text.Wrap
                    }
                }
            }
        }

        Row {
            width: parent.width
            spacing: Theme.s2
            visible: view.accounts.length > 1 && (view.providers.length > 1 || view.origins.length > 1)
            Select {
                width: (parent.width - Theme.s2) / 2
                value: view.provider
                model: [{ key: "all", label: I18n.t("limits.allProviders") }].concat(
                           view.providers.map(function (p) { return { key: p, label: p } }))
                onPicked: function (key) { backend.setOption("limits_provider", key) }
            }
            Select {
                width: (parent.width - Theme.s2) / 2
                value: view.origin
                model: [{ key: "all", label: I18n.t("limits.allOrigins") }].concat(
                           view.origins.map(function (o) { return { key: o, label: I18n.t("origin." + o) } }))
                onPicked: function (key) { backend.setOption("limits_origin", key) }
            }
        }
        Item {
            width: parent.width
            height: 18
            visible: view.filtered && view.shown.length > 0
            T {
                anchors.verticalCenter: parent.verticalCenter
                text: I18n.t("limits.shown", view.shown.length, view.accounts.length)
                tone: "mute"; size: Theme.caption
            }
            T {
                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                text: I18n.t("limits.clearFilter"); tone: "body"; size: Theme.caption
                font.underline: true
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                            onClicked: { backend.setOption("limits_provider", "all"); backend.setOption("limits_origin", "all") } }
            }
        }
        Card {
            width: parent.width
            order: 1
            visible: view.filtered && view.shown.length === 0 && view.accounts.length > 0
            T { width: parent.width; text: I18n.t("limits.noMatch"); tone: "ink"; wrapMode: Text.WordWrap; elide: Text.ElideNone }
            Btn { text: I18n.t("limits.clearFilter"); kind: "quiet"
                  onClicked: { backend.setOption("limits_provider", "all"); backend.setOption("limits_origin", "all") } }
        }

        // a count model keeps each card alive across refreshes, so meters glide to new values
        Repeater {
            model: view.shown.length
            delegate: AccountCard {
                required property int index
                width: column.width
                order: index + 1
                account: view.shown[index] || ({})
                claudeSetup: (view.st.settings || {}).claudeSetup || ({})
                now: view.now
                onIncludeToggled: function (key, on) { backend.setIncluded(key, on) }
            }
        }

        // Claude is on, other accounts fill the list, but none is Claude's (no Claude Code on this
        // computer, or never signed in): a short offer that opens the setup. "Hide" puts it away;
        // the Claude Code card in Settings keeps the setup.
        Card {
            id: claudeHint
            objectName: "claudeHint"
            readonly property var info: view.settings.claudeSetup || ({})
            property bool open: false
            width: parent.width
            order: 2
            visible: view.accounts.length > 0 && !view.filtered && !!info.missing
                     && view.settings.claude_hint !== false && !view.loading
            T { width: parent.width; text: I18n.t("limits.claudeMissing"); tone: "ink"; strong: true; wrapMode: Text.WordWrap; elide: Text.ElideNone }
            T { width: parent.width; visible: !claudeHint.open; text: I18n.t("limits.claudeMissingHint"); tone: "mute"; size: Theme.caption; wrapMode: Text.WordWrap; elide: Text.ElideNone }
            Row {
                visible: !claudeHint.open
                spacing: Theme.s2
                Btn { objectName: "claudeHintOpen"; kind: "primary"; icon: "plus"; text: I18n.t("limits.claudeAdd"); onClicked: claudeHint.open = true }
                Btn { objectName: "claudeHintHide"; kind: "quiet"; text: I18n.t("limits.claudeHide"); tip: I18n.t("limits.claudeHideTip")
                      onClicked: backend.setOption("claude_hint", false) }
            }
            ClaudeSetup {
                objectName: "claudeSetupHint"
                width: parent.width
                visible: claudeHint.open
                info: claudeHint.info
            }
        }

        Card {
            width: parent.width
            order: 1
            visible: view.accounts.length === 0
            T { width: parent.width; text: view.loading ? I18n.t("limits.loading") : I18n.t("limits.empty"); tone: "ink"; wrapMode: Text.WordWrap; elide: Text.ElideNone }
            T { width: parent.width; visible: !view.loading; text: I18n.t("limits.emptyHint"); tone: "mute"; size: Theme.caption; wrapMode: Text.WordWrap; elide: Text.ElideNone }
            ClaudeSetup {
                objectName: "claudeSetupEmpty"
                width: parent.width
                visible: !view.loading
                info: (st.settings || {}).claudeSetup || ({})
            }
        }

        Repeater {
            model: st.notes || []
            delegate: Banner {
                required property string modelData
                width: column.width
                tone: "info"
                text: modelData
            }
        }
    }
}
