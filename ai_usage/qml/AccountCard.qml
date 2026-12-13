import QtQuick
import QtQuick.Controls.Basic
import "."

// One subscription account: its windows, pace and the extras each service reports.
Card {
    id: card
    property var account: ({})
    property var claudeSetup: ({})     // settings.claudeSetup, for a missing Claude Code sign-in
    property real now: Date.now() / 1000
    signal includeToggled(string key, bool on)
    signal openSettings()
    spacing: Theme.s3

    function windowTitle(w) {
        if (w.kind === "session") return I18n.t("win.session")
        if (w.kind === "weekly") return I18n.t("win.weekly")
        if (w.kind === "scoped" && w.minutes === 10080) return I18n.t("win.weeklyScoped", w.scope || w.label)
        return w.label
    }
    readonly property var balances: account.extras && account.extras.balances ? account.extras.balances : []
    function amount(b) {
        // balances keep their cents ($41.37), unlike the rounded cost estimates elsewhere
        if (b.unit === "USD") return Fmt.money(b.amount, "$", 2)
        if (b.unit === "CNY") return Fmt.money(b.amount, "¥", 2)
        if (b.unit === "credits") return I18n.t("extra.creditUnits", Fmt.num(b.amount, b.amount % 1 ? 2 : 0))
        return Fmt.num(b.amount, b.amount % 1 ? 2 : 0) + " " + b.unit
    }
    function errorText(a) {
        var key = "err." + a.error
        var text = I18n.t(key)
        if (text === key) text = I18n.t("err.unknown")
        if (a.note) text += " (" + a.note + ")"
        return text
    }
    readonly property bool omni: (account.source || "").indexOf("OmniRoute") === 0
    // where the numbers come from: OmniRoute or another router by name, an API key, or this computer.
    // One login read in several places is one card with a badge for each; the full source
    // (router label or local profile folder) and which copy the numbers come from show on hover.
    function badgeText(s) {
        if ((s.source || "").indexOf("OmniRoute") === 0) return "OmniRoute"
        if (s.origin === "router") return (s.source || "").split(" · ")[0]
        return s.origin === "api" ? I18n.t("src.api") : I18n.t("src.local")
    }
    readonly property var badges: {
        var list = account.sources && account.sources.length ? account.sources
                 : [{ origin: account.origin, source: account.source, shown: true }]
        var out = [], at = {}
        for (var i = 0; i < list.length; i++) {
            var s = list[i], text = badgeText(s)
            var tip = (s.source || "") + (list.length > 1 && s.shown ? " · " + I18n.t("src.shown") : "")
            if (at[text] !== undefined) { out[at[text]].tip += "\n" + tip; continue }
            at[text] = out.length
            out.push({ text: text, tip: tip, router: (s.source || "").indexOf("OmniRoute") === 0 || s.origin === "router" })
        }
        return out
    }

    // header
    Item {
        width: parent.width
        height: 22
        Rectangle {
            id: dot
            width: 8; height: 8; radius: 4
            anchors.verticalCenter: parent.verticalCenter
            color: Theme.agentColor(card.account.agent)
        }
        T {
            id: title
            anchors.left: dot.right; anchors.leftMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            text: card.account.provider === "codex" ? "Codex" : card.account.provider === "claude" ? "Claude" : card.account.provider
            tone: "ink"; strong: true; size: Theme.heading
        }
        Pill {
            anchors.left: title.right; anchors.leftMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            visible: !!card.account.plan
            text: card.account.plan || ""
        }
        Row {
            objectName: "sourceBadges"
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: 4
            Repeater {
                model: card.badges
                Pill {
                    required property var modelData
                    text: modelData.text
                    tone: modelData.router ? "info" : "neutral"
                    MouseArea { id: sourceHover; anchors.fill: parent; hoverEnabled: true }
                    ToolTip.visible: sourceHover.containsMouse && !!modelData.tip
                    ToolTip.text: modelData.tip
                    ToolTip.delay: 400
                }
            }
        }
    }
    T {
        width: parent.width
        visible: text !== ""
        text: [card.account.name, card.account.workspace && card.account.workspace !== card.account.plan ? card.account.workspace : ""].filter(Boolean).join(" · ")
        tone: "mute"; size: Theme.caption
    }
    Banner {
        width: parent.width
        visible: !!card.account.error
        tone: card.account.stale ? "warn" : "bad"
        text: card.errorText(card.account) + (card.account.stale && card.account.seen ? " · " + I18n.t("limits.cached", Fmt.ago(card.account.seen)) : "")
              + (card.account.next_check > card.now ? " · " + I18n.t("limits.nextCheck", Fmt.clock(card.account.next_check)) : "")
    }
    ClaudeSetup {
        objectName: "claudeSetupCard"
        width: parent.width
        visible: card.account.error === "claude_no_login"
        info: card.claudeSetup
    }
    Banner {
        width: parent.width
        visible: !card.account.error && card.account.stale
        tone: "warn"
        text: (card.account.note || I18n.t("limits.staleSource")) + (card.account.seen ? " · " + Fmt.ago(card.account.seen) : "")
    }
    Banner {
        width: parent.width
        visible: !!(card.account.extras && card.account.extras.limit_reached)
        tone: "bad"
        text: I18n.t("limits.reached")
    }

    // windows (a count model: meters stay alive and glide on refresh)
    Repeater {
        model: (card.account.windows || []).length
        delegate: Column {
            required property int index
            width: card.width - 2 * card.padding
            spacing: 5
            readonly property var w: (card.account.windows || [])[index] || ({})
            readonly property real remain: w.reset ? w.reset - card.now : -1
            Item {
                width: parent.width
                height: 18
                T { text: card.windowTitle(w); tone: "body"; anchors.verticalCenter: parent.verticalCenter }
                T {
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    text: I18n.t("limits.usedLeft", Fmt.pct(w.used, w.used > 0 && w.used < 1 ? 1 : 0), Fmt.pct(w.remaining))
                    tone: "ink"; strong: true
                    font.features: ({ "tnum": 1 })
                }
            }
            Meter {
                width: parent.width
                used: w.used
                expected: w.pace ? w.pace.elapsed : -1
                muted: !w.fresh || card.account.stale
            }
            Item {
                width: parent.width
                height: resetText.implicitHeight
                T {
                    id: resetText
                    text: w.reset ? (remain > 0 ? I18n.t("limits.resetsIn", Fmt.span(remain), Fmt.clock(w.reset)) : I18n.t("limits.resetDue")) : I18n.t("limits.notStarted")
                    tone: "mute"; size: Theme.caption
                }
                T {
                    anchors.right: parent.right
                    visible: !!w.pace && !card.account.stale
                    text: !w.pace ? "" : w.pace.exhausts ? I18n.t("pace.exhausts", Fmt.clock(w.pace.exhausts))
                          : w.pace.ratio !== null && w.pace.ratio > 1.15 ? I18n.t("pace.fast")
                          : w.pace.ratio !== null && w.pace.ratio < 0.85 ? I18n.t("pace.slow") : I18n.t("pace.even")
                    color: w.pace && w.pace.exhausts ? Theme.bad : w.pace && w.pace.ratio > 1.15 ? Theme.warn : Theme.mute
                    font.pixelSize: Theme.caption
                    font.weight: w.pace && w.pace.exhausts ? Font.DemiBold : Font.Normal
                }
            }
        }
    }
    // money and credits the service reports (prepaid balance, credit packs); never in the icon
    Flow {
        visible: card.balances.length > 0
        width: parent.width
        spacing: Theme.s4
        Repeater {
            model: card.balances
            delegate: Column {
                required property var modelData
                spacing: 1
                T { text: modelData.label; tone: "mute"; size: Theme.caption }
                T { text: card.amount(modelData); tone: "ink"; strong: true; size: Theme.bodyMd }
            }
        }
    }
    T {
        visible: !(card.account.windows || []).length && !card.account.error && !card.balances.length
        width: parent.width
        text: card.account.note || I18n.t("limits.noWindow")
        tone: "mute"; size: Theme.caption
        wrapMode: Text.WordWrap; elide: Text.ElideNone
    }

    // where this week's usage came from (Claude reports it per surface)
    Column {
        id: breakdownBox
        visible: !!(card.account.extras && card.account.extras.breakdown && card.account.extras.breakdown.length)
        width: parent.width
        spacing: 6
        readonly property var rows: card.account.extras && card.account.extras.breakdown ? card.account.extras.breakdown : []
        // fixed order, never cycled; a 4th+ surface folds into neutral grey
        readonly property var hues: [Theme.claude, Theme.seq, Theme.other]
        T { text: I18n.t("limits.breakdown"); tone: "mute"; size: Theme.caption }
        SegBar {
            width: parent.width
            parts: parent.rows.map(function (r, i) { return { label: r.label, value: r.share, color: i < 3 ? breakdownBox.hues[i] : Theme.ash } })
        }
        Flow {
            width: parent.width
            spacing: 12
            Repeater {
                model: breakdownBox.rows
                delegate: Row {
                    required property var modelData
                    required property int index
                    spacing: 5
                    visible: modelData.share > 0 || index === 0
                    Rectangle { width: 8; height: 8; radius: 2; anchors.verticalCenter: parent.verticalCenter
                                color: index < 3 ? breakdownBox.hues[index] : Theme.ash }
                    T { text: modelData.label + " " + Fmt.pct(modelData.share); tone: "body"; size: Theme.caption }
                }
            }
        }
    }
    Repeater {
        model: {
            var x = card.account.extras || {}, out = []
            if (x.credits) out.push(x.credits.unlimited ? I18n.t("extra.creditsUnlimited") : I18n.t("extra.credits", x.credits.balance))
            if (x.extra_usage) out.push(I18n.t("extra.extraUsage", Fmt.money(x.extra_usage.used || 0), x.extra_usage.limit ? Fmt.money(x.extra_usage.limit) : "∞"))
            if (x.reset_credits) out.push(I18n.t("extra.resetCredits", x.reset_credits))
            if (x.speed) out.push(I18n.t("extra.speed", Fmt.num(x.speed.tps, 1), x.speed.ttft_ms ? Fmt.duration(x.speed.ttft_ms) : "–"))
            if (x.rate_limited_until) out.push(I18n.t("extra.rateLimited", Fmt.clock(x.rate_limited_until)))
            if (x.connection_error) out.push(I18n.t("extra.connError", x.connection_error))
            if (x.spend && x.spend.length) out.push(I18n.t("extra.spend", x.spend.map(function (s) { return s.label + " " + card.amount(s) }).join(" · ")))
            return out
        }
        delegate: T {
            required property string modelData
            width: card.width - 2 * card.padding
            text: modelData
            tone: "mute"; size: Theme.caption
            wrapMode: Text.WordWrap; elide: Text.ElideNone
        }
    }
    Item {
        width: parent.width
        height: 20
        visible: (card.account.windows || []).some(function (w) { return w.general })
        T {
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width - inIcon.width - Theme.s2
            // when this account is asked next, if it is paced (see Pacer in service.py)
            readonly property string rest: card.account.extras ? card.account.extras.rest || "" : ""
            readonly property string next: card.account.next_check > card.now ? Fmt.clock(card.account.next_check) : ""
            text: (card.account.seen ? I18n.t("limits.updated", Fmt.ago(card.account.seen)) : "")
                  + (next === "" ? "" : " · " + I18n.t(rest === "rate_limited" ? "limits.restLimited"
                                                       : rest === "server" ? "limits.restServer" : "limits.nextCheck", next))
            tone: "ash"; size: Theme.captionSm
        }
        Row {
            id: inIcon
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: 6
            T { text: I18n.t("limits.inIcon"); tone: "mute"; size: Theme.captionSm; anchors.verticalCenter: parent.verticalCenter }
            Rectangle {
                width: 28; height: 16; radius: 8
                anchors.verticalCenter: parent.verticalCenter
                color: card.account.included ? Theme.primary : Theme.hover
                Behavior on color { ColorAnimation { duration: Motion.base } }
                border.width: 1; border.color: Theme.hairline
                Accessible.role: Accessible.CheckBox
                Accessible.name: I18n.t("limits.inIcon")
                Accessible.checked: card.account.included
                Rectangle {
                    width: 10; height: 10; radius: 5; y: 3
                    x: card.account.included ? parent.width - 13 : 3
                    color: card.account.included ? Theme.primaryInk : Theme.mute
                    Behavior on x { enabled: Motion.on; NumberAnimation { duration: Motion.base; easing.type: Easing.OutCubic } }
                }
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                            onClicked: card.includeToggled(card.account.key, !card.account.included) }
            }
        }
    }
}
