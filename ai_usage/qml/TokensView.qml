import QtQuick
import QtQuick.Controls.Basic
import "."

Flickable {
    id: view
    property var st: ({})
    property bool wide: false
    signal openSettings()
    contentHeight: column.height + Theme.s4
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

    readonly property var settings: st.settings || ({})
    readonly property var r: st.tokens || null
    readonly property var omni: st.omni || ({})
    property string lens: "local"
    readonly property var routerList: (st.routers || {}).list || []
    readonly property var lenses: [{ key: "local", label: I18n.t("lens.local") }].concat(routerList.map(function (r) {
        return { key: r.id, label: r.id === "omni" ? I18n.t("lens.omni") : I18n.t("lens.router", r.name) } }))
    // a router that was removed falls back to the local logs
    readonly property string activeLens: lenses.some(function (l) { return l.key === view.lens }) ? lens : "local"
    // the router view keeps the last router picked while the local view is shown, so going back
    // to it does not rebuild its charts from nothing
    property string routerLens: ""
    onActiveLensChanged: if (activeLens !== "local") routerLens = activeLens
    readonly property string shownRouter: routerList.some(function (r) { return r.id === view.routerLens }) ? routerLens
                                          : routerList.length ? routerList[0].id : ""
    readonly property string routerName: { var hit = routerList.filter(function (r) { return r.id === view.shownRouter })[0]; return hit ? hit.name : "" }
    readonly property var routerTraffic: shownRouter === "omni" ? omni.traffic || null : ((st.routers || {}).traffic || {})[shownRouter] || null
    readonly property string routerError: shownRouter === "omni" ? omni.error || "" : ((st.routers || {}).errors || {})[shownRouter] || ""
    property string breakdown: "models"

    readonly property var periodModel: [
        { key: "today", label: I18n.t("period.today") }, { key: "7d", label: I18n.t("period.7d") },
        { key: "30d", label: I18n.t("period.30d") }, { key: "month", label: I18n.t("period.month") },
        { key: "90d", label: I18n.t("period.90d") }, { key: "365d", label: I18n.t("period.365d") },
        { key: "all", label: I18n.t("period.all") }]
    function periodTitle(p) { return I18n.t("tokens.title." + p) }
    function stepTitle(s) { return I18n.t("step." + s) }
    readonly property var unpricedModels: r ? r.models.filter(function (m) { return m.cost === null }) : []

    Column {
        id: column
        width: view.width
        spacing: Theme.s3

        Tabs {
            width: parent.width
            visible: view.lenses.length > 1
            compact: true
            current: view.activeLens
            model: view.lenses
            onPicked: function (key) { view.lens = key }
        }

        Row {
            width: parent.width
            spacing: Theme.s2
            Select {
                width: (parent.width - Theme.s2) / 2
                model: view.periodModel
                value: view.settings.period || "30d"
                onPicked: function (key) { backend.setTokenFilter(key, view.settings.agent || "all", view.settings.route || "all") }
            }
            Select {
                visible: view.activeLens === "local"
                width: (parent.width - Theme.s2) / 2
                model: {
                    var m = [{ key: "all", label: I18n.t("agent.all") }]
                    var known = view.r && view.r.known ? view.r.known : []
                    for (var k = 0; k < known.length; k++) m.push({ key: known[k].id, label: known[k].name })
                    var routes = view.r ? view.r.routes : []
                    if (routes.length > 1 || (view.settings.route && view.settings.route !== "all")) {
                        m.push({ key: "route:direct", label: I18n.t("route.direct") })
                        for (var i = 0; i < routes.length; i++)
                            if (routes[i].route !== "direct") m.push({ key: "route:" + routes[i].route, label: I18n.t("route.via", routes[i].name || routes[i].route) })
                    }
                    return m
                }
                value: view.settings.route && view.settings.route !== "all" ? "route:" + view.settings.route : (view.settings.agent || "all")
                onPicked: function (key) {
                    if (key.indexOf("route:") === 0) backend.setTokenFilter(view.settings.period || "30d", "all", key.slice(6))
                    else backend.setTokenFilter(view.settings.period || "30d", key, "all")
                }
            }
        }

        // ---------------- local CLI logs ----------------
        Column {
            width: parent.width
            spacing: Theme.s3
            visible: view.activeLens === "local"

            Banner {
                width: parent.width
                visible: !!(st.status && st.status.scanning)
                tone: "info"
                text: I18n.t("tokens.scanning", st.status ? (st.status.scanDone || 0) : 0, st.status ? (st.status.scanTotal || 0) : 0)
            }
            Card {
                width: parent.width
                order: 0
                visible: !view.r || view.r.totals.tokens === 0
                T { width: parent.width; text: !view.settings.tokens ? I18n.t("tokens.disabled") : I18n.t("tokens.empty"); tone: "ink"; wrapMode: Text.WordWrap; elide: Text.ElideNone }
            }

            Card {
                width: parent.width
                order: 0
                visible: !!view.r && view.r.totals.tokens > 0
                spacing: 4
                Count { value: view.r ? view.r.totals.tokens : 0; format: function (v) { return Fmt.tokens(v) }; tone: "ink"; strong: true; size: Theme.hero }
                T { text: view.r ? view.periodTitle(view.r.period) : ""; tone: "mute"; size: Theme.caption }
                T {
                    width: parent.width
                    text: view.r ? I18n.t("tokens.cost", Fmt.money(view.r.totals.cost)) : ""
                    tone: "ink"; size: Theme.bodyMd; strong: true
                    wrapMode: Text.WordWrap; elide: Text.ElideNone
                    MouseArea { id: costHover; anchors.fill: parent; hoverEnabled: true }
                    ToolTip.visible: costHover.containsMouse
                    ToolTip.text: view.r ? I18n.t("tokens.costHelp", view.r.prices_as_of) : ""
                    ToolTip.delay: 400
                }
                Banner {
                    width: parent.width
                    visible: !!view.r && view.r.totals.unpriced > 0
                    tone: "warn"
                    text: view.r ? I18n.t("tokens.unpriced", Fmt.tokens(view.r.totals.unpriced),
                                          view.unpricedModels.slice(0, 3).map(function (m) { return m.model + (m.route !== "direct" ? " @" + m.route : "") }).join(", ")) : ""
                    action: I18n.t("tokens.mapAlias")
                    onActivated: view.openSettings()
                }
                Flow {
                    width: parent.width
                    spacing: Theme.s4
                    topPadding: 4
                    Repeater {
                        model: view.r ? Object.keys(view.r.agents) : []
                        delegate: Row {
                            required property string modelData
                            readonly property var a: view.r ? view.r.agents[modelData] : null
                            visible: !!a && a.tokens > 0
                            spacing: 6
                            Rectangle { width: 10; height: 10; radius: 2; color: Theme.agentColor(modelData); anchors.verticalCenter: parent.verticalCenter }
                            T { text: view.r && view.r.names ? (view.r.names[modelData] || modelData) : modelData; tone: "body"; anchors.verticalCenter: parent.verticalCenter }
                            T { text: a ? Fmt.tokens(a.tokens) : ""; tone: "ink"; strong: true; anchors.verticalCenter: parent.verticalCenter }
                            T { text: !a ? "" : a.unpriced >= a.tokens ? I18n.t("tokens.noPrice") : Fmt.money(a.cost) + (a.unpriced > 0 ? "*" : ""); tone: "mute"; size: Theme.caption; anchors.verticalCenter: parent.verticalCenter }
                        }
                    }
                }
            }

            Card {
                width: parent.width
                order: 1
                visible: !!view.r && view.r.totals.tokens > 0
                T { text: view.r ? view.stepTitle(view.r.step) : ""; tone: "ink"; strong: true }
                Item { width: 1; height: 4 }
                BarChart {
                    width: parent.width
                    height: view.wide ? 200 : 150
                    buckets: view.r ? view.r.chart : []
                    series: view.r && view.r.series ? view.r.series : []
                    names: view.r && view.r.names ? view.r.names : ({})
                    step: view.r ? view.r.step : "day"
                }
            }

            Grid {
                width: parent.width
                visible: !!view.r && view.r.totals.tokens > 0
                columns: view.wide ? 4 : 2
                spacing: Theme.s2
                readonly property real cell: (width - (columns - 1) * spacing) / columns
                readonly property var ins: view.r ? view.r.insights : ({})
                StatTile { width: parent.cell; label: I18n.t("ins.cache"); value: parent.ins.cache_hit_rate !== null && parent.ins.cache_hit_rate !== undefined ? Fmt.share(parent.ins.cache_hit_rate) : "–"; hint: I18n.t("ins.cacheHint") }
                StatTile { width: parent.cell; label: I18n.t("ins.perDay"); value: Fmt.money(parent.ins.cost_per_day); hint: I18n.t("ins.activeDays", parent.ins.active_days || 0, parent.ins.days || 0) }
                StatTile { width: parent.cell; label: I18n.t("ins.busiest"); value: parent.ins.busiest_day ? Fmt.tokens(parent.ins.busiest_day.tokens) : "–"; hint: parent.ins.busiest_day ? Fmt.day(parent.ins.busiest_day.day, "d MMMM yyyy") : "" }
                StatTile { width: parent.cell; label: I18n.t("ins.subagents"); value: Fmt.share(parent.ins.subagent_share); hint: I18n.t("ins.requests", Fmt.num(view.r ? view.r.totals.requests : 0)) }
            }

            Card {
                width: parent.width
                order: 3
                visible: !!view.r && view.r.totals.tokens > 0
                Tabs {
                    width: parent.width
                    compact: true
                    current: view.breakdown
                    model: [{ key: "models", label: I18n.t("bd.models") }, { key: "projects", label: I18n.t("bd.projects") },
                            { key: "hours", label: I18n.t("bd.hours") }, { key: "types", label: I18n.t("bd.types") }]
                    onPicked: function (key) { view.breakdown = key }
                }
                // models
                Repeater {
                    model: view.breakdown === "models" && view.r ? view.r.models.length : 0
                    delegate: ShareRow {
                        required property int index
                        readonly property var modelData: (view.r ? view.r.models : [])[index] || ({ model: "", route: "", agent: "", name: "", share: 0 })
                        width: column.width - 2 * Theme.s3
                        title: modelData.name
                        badge: modelData.route !== "direct" ? ((view.r.route_names || {})[modelData.route] || modelData.route) : ""
                        value: Fmt.tokens(modelData.tokens)
                        money: modelData.cost === null ? I18n.t("tokens.noPrice") : Fmt.money(modelData.cost) + (modelData.partial ? "*" : "")
                        share: modelData.share
                        swatch: Theme.agentColor(modelData.agent)
                        subtitle: modelData.priced_as && modelData.priced_as !== modelData.model.toLowerCase() && modelData.cost !== null
                                  ? I18n.t("tokens.pricedAs", modelData.priced_as) : ""
                        details: [[I18n.t("type.input"), Fmt.tokens(modelData.input)], [I18n.t("type.output"), Fmt.tokens(modelData.output)],
                                  [I18n.t("type.cacheRead"), Fmt.tokens(modelData.cache_read)], [I18n.t("type.cacheWrite"), Fmt.tokens(modelData.cache_write + modelData.cache_write_1h)],
                                  [I18n.t("type.requests"), Fmt.num(modelData.requests)], [I18n.t("type.share"), Fmt.share(modelData.share)]]
                    }
                }
                // projects
                Repeater {
                    model: view.breakdown === "projects" && view.r ? Math.min(view.r.projects.length, view.wide ? 30 : 12) : 0
                    delegate: ShareRow {
                        required property int index
                        readonly property var modelData: (view.r ? view.r.projects : [])[index] || ({ share: 0 })
                        width: column.width - 2 * Theme.s3
                        title: modelData.name || I18n.t("tokens.noProject")
                        value: Fmt.tokens(modelData.tokens)
                        money: Fmt.money(modelData.cost)
                        share: modelData.share
                        swatch: Theme.mute   // projects mix agents; the split is in the details
                        details: (modelData.agents || []).map(function (a) { return [view.r && view.r.names ? (view.r.names[a.agent] || a.agent) : a.agent, Fmt.tokens(a.tokens)] })
                                 .concat([[I18n.t("type.requests"), Fmt.num(modelData.requests)], [I18n.t("type.path"), modelData.path]])
                    }
                }
                T {
                    visible: view.breakdown === "projects" && !!view.r && view.r.project_count > (view.wide ? 30 : 12)
                    text: view.r ? I18n.t("tokens.moreProjects", view.r.project_count - (view.wide ? 30 : 12)) : ""
                    tone: "ash"; size: Theme.captionSm
                }
                // hour x weekday heat map (single hue, light -> dark)
                Column {
                    visible: view.breakdown === "hours"
                    width: parent.width
                    spacing: 2
                    readonly property var heat: view.r ? view.r.heat : []
                    readonly property real peak: {
                        var m = 0
                        for (var d = 0; d < heat.length; d++) for (var h = 0; h < 24; h++) m = Math.max(m, heat[d][h])
                        return m
                    }
                    readonly property real cellW: (width - 34) / 24   // 24 cells, each followed by a 2px gap
                    function tone(v) { return Qt.rgba(Theme.seq.r, Theme.seq.g, Theme.seq.b, 0.15 + 0.85 * Math.sqrt(v)) }
                    Repeater {
                        model: 7
                        delegate: Row {
                            required property int index
                            spacing: 2
                            T { width: 32; text: Qt.locale(I18n.locale).dayName((index + 1) % 7, Locale.ShortFormat); tone: "mute"; size: Theme.captionSm }
                            Repeater {
                                model: 24
                                delegate: Rectangle {
                                    required property int index
                                    readonly property real v: parent.parent.heat.length ? parent.parent.heat[parent.index][index] : 0
                                    width: parent.parent.cellW - 2; height: 14
                                    radius: 3
                                    color: v > 0 ? parent.parent.tone(v / Math.max(1, parent.parent.peak)) : Theme.hover
                                    MouseArea {
                                        anchors.fill: parent; hoverEnabled: true
                                        ToolTip.visible: containsMouse
                                        ToolTip.text: Qt.locale(I18n.locale).dayName((parent.parent.index + 1) % 7) + " " + (index < 10 ? "0" : "") + index + ":00 · " + Fmt.tokens(parent.v)
                                    }
                                }
                            }
                        }
                    }
                    Row {
                        x: 34
                        Repeater {
                            model: [0, 6, 12, 18]
                            delegate: T { required property int modelData; width: parent.parent.cellW * 6; text: (modelData < 10 ? "0" : "") + modelData + ":00"; tone: "ash"; size: Theme.captionSm }
                        }
                    }
                    Row {   // scale legend
                        anchors.right: parent.right
                        spacing: 3
                        T { text: I18n.t("heat.less"); tone: "ash"; size: Theme.captionSm; anchors.verticalCenter: parent.verticalCenter }
                        Repeater {
                            model: [0.04, 0.2, 0.45, 0.7, 1]
                            delegate: Rectangle { required property real modelData; width: 12; height: 10; radius: 2; color: parent.parent.tone(modelData) }
                        }
                        T { text: I18n.t("heat.more"); tone: "ash"; size: Theme.captionSm; anchors.verticalCenter: parent.verticalCenter }
                    }
                }
                // token types
                Column {
                    id: typeBox
                    visible: view.breakdown === "types"
                    width: parent.width
                    spacing: Theme.s2
                    readonly property var t: view.r ? view.r.totals : ({})
                    readonly property var parts: [
                        { label: I18n.t("type.input"), value: t.input || 0, color: Theme.codex },
                        { label: I18n.t("type.output"), value: t.output || 0, color: Theme.claude },
                        { label: I18n.t("type.cacheRead"), value: t.cache_read || 0, color: Theme.other },
                        { label: I18n.t("type.cacheWrite"), value: (t.cache_write || 0) + (t.cache_write_1h || 0), color: Theme.ash }]
                    SegBar { width: parent.width; parts: parent.parts }
                    Repeater {
                        model: 4
                        delegate: ShareRow {
                            required property int index
                            readonly property var modelData: typeBox.parts[index]
                            width: column.width - 2 * Theme.s3
                            title: modelData.label
                            value: Fmt.tokens(modelData.value)
                            share: view.r && view.r.totals.tokens ? modelData.value / view.r.totals.tokens : 0
                            money: Fmt.share(share)
                            swatch: modelData.color
                        }
                    }
                    T {
                        width: parent.width
                        text: I18n.t("type.reasoningNote", Fmt.tokens(parent.t.reasoning || 0))
                        tone: "mute"; size: Theme.caption; wrapMode: Text.WordWrap; elide: Text.ElideNone
                    }
                }
            }
            T {
                width: parent.width
                text: I18n.t("tokens.footer")
                tone: "ash"; size: Theme.captionSm
                wrapMode: Text.WordWrap; elide: Text.ElideNone
            }
        }

        // ---------------- OmniRoute traffic ----------------
        Column {
            id: omniView
            width: parent.width
            spacing: Theme.s3
            visible: view.activeLens !== "local"
            readonly property var tr: view.routerTraffic
            Banner { width: parent.width; visible: !!view.routerError; tone: "bad"; text: view.routerError }
            T { visible: !omniView.tr && !view.routerError; width: parent.width; text: I18n.t("router.waiting", view.routerName)
                tone: "mute"; size: Theme.caption; wrapMode: Text.WordWrap; elide: Text.ElideNone }
            Card {
                width: parent.width
                order: 0
                visible: !!omniView.tr
                spacing: 4
                Count { value: omniView.tr ? omniView.tr.summary.tokens : 0; format: function (v) { return Fmt.tokens(v) }; tone: "ink"; strong: true; size: Theme.hero }
                T { text: I18n.t("router.title", view.routerName, I18n.t("period." + (view.settings.period || "30d"))); tone: "mute"; size: Theme.caption }
                T {
                    width: parent.width
                    readonly property var s: omniView.tr ? omniView.tr.summary : ({})
                    text: (s.cost === null || s.cost === undefined ? "" : I18n.t("router.cost", view.routerName, Fmt.money(s.cost))) + (omniView.tr && omniView.tr.estimated ? " · " + I18n.t("omni.estimated") : "")
                    tone: "ink"; strong: true; wrapMode: Text.WordWrap; elide: Text.ElideNone
                }
                T {
                    width: parent.width
                    readonly property var s: omniView.tr ? omniView.tr.summary : ({})
                    // only what this router reports: unknown numbers are left out, never shown as 0
                    text: [I18n.t("router.requests", Fmt.num(s.requests)),
                           s.success_rate !== null && s.success_rate !== undefined ? I18n.t("router.success", Fmt.pct(s.success_rate, 1)) : "",
                           s.latency_ms ? I18n.t("router.latency", Fmt.duration(s.latency_ms)) : "",
                           view.shownRouter === "omni" || s.fallbacks ? I18n.t("router.fallbacks", Fmt.num(s.fallbacks)) : ""]
                          .filter(function (part) { return part }).join(" · ")
                    tone: "mute"; size: Theme.caption; wrapMode: Text.WordWrap; elide: Text.ElideNone
                }
                Banner { width: parent.width; tone: "info"; text: I18n.t("router.overlap", view.routerName) }
            }
            Card {
                width: parent.width
                order: 1
                visible: !!omniView.tr && omniView.tr.daily.length > 0
                T { text: I18n.t("step.day"); tone: "ink"; strong: true }
                BarChart {
                    width: parent.width
                    height: 140
                    series: ["traffic"]
                    colorOf: function (id) { return Theme.other }
                    step: "day"
                    buckets: omniView.tr ? omniView.tr.daily.map(function (d) { return { key: d.day, traffic: d.tokens, total: d.tokens, cost: d.cost || 0 } }) : []
                }
            }
            Card {
                width: parent.width
                order: 2
                visible: !!omniView.tr
                T { text: I18n.t("bd.models"); tone: "ink"; strong: true }
                Repeater {
                    model: omniView.tr ? Math.min(omniView.tr.models.length, 15) : 0
                    delegate: ShareRow {
                        required property int index
                        readonly property var modelData: (omniView.tr ? omniView.tr.models : [])[index] || ({ tokens: 0 })
                        width: column.width - 2 * Theme.s3
                        title: modelData.name
                        subtitle: modelData.provider
                        value: Fmt.tokens(modelData.tokens)
                        money: modelData.cost === null ? "–" : Fmt.money(modelData.cost)
                        share: view.routerTraffic && view.routerTraffic.summary.tokens ? modelData.tokens / view.routerTraffic.summary.tokens : 0
                        swatch: Theme.other
                        details: [[I18n.t("type.requests"), Fmt.num(modelData.requests)], [I18n.t("type.input"), Fmt.tokens(modelData.prompt)],
                                  [I18n.t("type.output"), Fmt.tokens(modelData.completion)], [I18n.t("type.cacheRead"), Fmt.tokens(modelData.cached)]]
                    }
                }
            }
            Card {
                width: parent.width
                order: 3
                visible: !!omniView.tr && omniView.tr.accounts.length > 0
                T { text: I18n.t("omni.accounts"); tone: "ink"; strong: true }
                Repeater {
                    model: omniView.tr ? Math.min(omniView.tr.accounts.length, 15) : 0
                    delegate: ShareRow {
                        required property int index
                        readonly property var modelData: (omniView.tr ? omniView.tr.accounts : [])[index] || ({ tokens: 0 })
                        width: column.width - 2 * Theme.s3
                        title: modelData.name
                        // the same e-mail can own several workspaces; last use tells them apart
                        subtitle: modelData.last_used ? I18n.t("omni.lastUsed", Fmt.ago(Date.parse(modelData.last_used) / 1000)) : ""
                        value: Fmt.tokens(modelData.tokens)
                        money: modelData.cost === null ? "–" : Fmt.money(modelData.cost)
                        share: view.routerTraffic && view.routerTraffic.summary.tokens ? modelData.tokens / view.routerTraffic.summary.tokens : 0
                        swatch: Theme.other
                        details: [[I18n.t("type.requests"), Fmt.num(modelData.requests)],
                                  [I18n.t("omni.duration"), Fmt.duration(modelData.latency_ms)]]
                    }
                }
            }
        }
    }
}
