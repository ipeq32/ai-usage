import QtQuick
import QtQuick.Controls.Basic
import "."

// Settings in four pages, grouped by where a setting shows up:
//   general   look, panel icon, refresh, notifications, system
//   accounts  what fills the Limits tab: Claude, Codex, API keys, other tools' logins
//   tokens    what fills the Tokens tab: the logs scanned and model aliases
//   routers   OmniRoute and the other routers, which feed both tabs
// Pages are hidden, never destroyed, so a half-typed address or key survives a page switch.
Item {
    id: view
    property var st: ({})
    property string page: "general"
    readonly property bool wide: width >= 640
    readonly property var s: st.settings || ({})
    readonly property var upd: s.update || ({})
    function updateLine() {
        var u = upd, st = u.status || "idle"
        if (u.kind === "store") return I18n.t("upd.store")
        if (u.kind === "source" && st === "available" && !u.installable) return I18n.t("upd.available", u.version) + " · " + I18n.t("upd.source")
        if (st === "checking") return I18n.t("upd.checking")
        if (st === "none") return I18n.t("upd.none", u.current || "")
        if (st === "downloading") return I18n.t("upd.downloading", u.percent || 0)
        if (st === "installing") return I18n.t(u.kind === "source" ? "upd.installingSource" : "upd.installing")
        if (st === "error") return I18n.t("upd.err." + (u.error || "failed")) + (u.detail && u.error !== "offline" ? " (" + u.detail + ")" : "")
        if (st === "available")
            return I18n.t("upd.available", u.version) + (u.installable ? (u.kind === "deb" ? " · " + I18n.t("upd.deb") : "") : " · " + I18n.t("upd.manual"))
        return I18n.t("upd.idle")
    }
    readonly property var omni: st.omni || ({})
    readonly property var unpriced: st.tokens ? st.tokens.models.filter(function (m) { return m.cost === null || m.alias }) : []
    readonly property int unmapped: {
        var names = {}
        view.unpriced.forEach(function (m) { if (m.cost === null) names[m.model] = 1 })
        return Object.keys(names).length
    }

    readonly property var catalog: s.catalog || ({ routers: [], keys: [], local: [], agents: [] })
    readonly property var detected: s.detected || ({ local: {}, agents: {} })
    readonly property var routerKinds: catalog.routers.filter(function (r) { return r.kind !== "omniroute" })
    property string routerKind: ""
    readonly property var routerInfo: routerKinds.filter(function (r) { return r.kind === view.routerKind })[0] || routerKinds[0] || null
    property string apiProvider: ""
    readonly property var apiInfo: catalog.keys.filter(function (k) { return k.id === view.apiProvider })[0] || catalog.keys[0] || null
    property var apiOptions: ({})

    // other tools' logins: the ones found here or already on are rows, the rest fold away
    readonly property var localOn: s.local_quota || []
    readonly property var localShown: catalog.local.filter(function (l) { return !!view.detected.local[l.id] || view.localOn.indexOf(l.id) >= 0 })
    readonly property var localMissing: catalog.local.filter(function (l) { return view.localShown.indexOf(l) < 0 })
    readonly property var agentsShown: catalog.agents.filter(function (a) { return !!view.detected.agents[a.id] })
    readonly property var agentsMissing: catalog.agents.filter(function (a) { return !view.detected.agents[a.id] })

    readonly property var pages: [
        { key: "general", label: I18n.t("set.page.general"), icon: "settings" },
        { key: "accounts", label: I18n.t("set.page.accounts"), icon: "user" },
        { key: "tokens", label: I18n.t("set.page.tokens"), icon: "bars" },
        { key: "routers", label: I18n.t("set.page.routers"), icon: "route" }]
    readonly property var ledes: ({ accounts: I18n.t("set.lede.accounts"), tokens: I18n.t("set.lede.tokens"), routers: I18n.t("set.lede.routers") })
    // width inside a card
    readonly property real inner: column.width - 2 * Theme.s3

    function set(key, value) { backend.setOption(key, value) }
    function nameOf(list, key, field) {
        var hit = list.filter(function (item) { return item[field] === key })[0]
        return hit ? hit.name : key
    }
    // the readers describe themselves in English; the interface language wins where it has a text
    function hint(kind, id, fallback) { var key = "hint." + kind + "." + id, text = I18n.t(key); return text === key ? fallback || "" : text }
    function caveat(verified) { return verified ? "" : " · " + I18n.t("set.unverified") }
    function tags(item, missing) {
        var out = []
        if (missing) out.push({ text: I18n.t("set.tagMissing"), tone: "warn" })
        if (!item.verified) out.push({ text: I18n.t("set.tagUnverified"), tone: "neutral" })
        return out
    }
    function names(list) { return list.map(function (item) { return item.name }).join(", ") }
    function anyUnverified(list) { return list.some(function (item) { return !item.verified }) }

    // open a page, optionally scrolled to one of its cards ("aliases")
    function show(name, anchor) {
        view.page = name
        if (anchor === "aliases")
            Qt.callLater(function () {
                var y = aliasSection.mapToItem(column, 0, 0).y
                flick.contentY = Math.max(0, Math.min(y, flick.contentHeight - flick.height))
            })
    }
    onPageChanged: {
        flick.contentY = 0
        if (Motion.on) enter.restart()
    }

    // ---- navigation: a segmented control in the popup, a sidebar in the wide window ----
    Tabs {
        id: subnav
        visible: !view.wide
        width: parent.width
        flat: true
        implicitHeight: 32
        current: view.page
        model: view.pages
        onPicked: function (key) { view.page = key }
    }
    Column {
        id: rail
        visible: view.wide
        width: 184
        spacing: 2
        Accessible.role: Accessible.PageTabList
        Repeater {
            model: view.pages
            delegate: Rectangle {
                id: navItem
                required property var modelData
                readonly property bool selected: modelData.key === view.page
                width: rail.width; height: 34
                radius: Theme.radiusMd
                color: selected ? Theme.hover : navArea.containsMouse ? Theme.rowHover : "transparent"
                border.width: selected ? 1 : 0
                border.color: Theme.hairlineStrong
                Behavior on color { ColorAnimation { duration: Motion.fast } }
                Accessible.role: Accessible.PageTab
                Accessible.name: modelData.label
                Icon { x: 10; name: navItem.modelData.icon; anchors.verticalCenter: parent.verticalCenter; color: navItem.selected ? Theme.ink : Theme.mute }
                T {
                    x: 34; width: parent.width - 42
                    anchors.verticalCenter: parent.verticalCenter
                    text: navItem.modelData.label
                    color: navItem.selected ? Theme.ink : Theme.body
                    strong: navItem.selected
                }
                MouseArea { id: navArea; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: view.page = navItem.modelData.key }
            }
        }
    }

    Flickable {
        id: flick
        anchors.top: view.wide ? parent.top : subnav.bottom
        anchors.topMargin: view.wide ? 0 : Theme.s3
        anchors.bottom: parent.bottom
        x: view.wide ? rail.width + Theme.s4 : 0
        width: view.wide ? Math.min(660, parent.width - x) : parent.width
        contentHeight: column.height + Theme.s4
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        transform: Translate { id: shift }
        ParallelAnimation {
            id: enter
            NumberAnimation { target: flick; property: "opacity"; from: 0; to: 1; duration: Motion.base; easing.type: Easing.OutCubic }
            NumberAnimation { target: shift; property: "y"; from: 6; to: 0; duration: Motion.base + 80; easing.type: Easing.OutCubic }
        }

        Column {
            id: column
            width: flick.width
            spacing: Theme.s3

            T {
                width: parent.width
                visible: text !== ""
                text: view.ledes[view.page] || ""
                tone: "mute"; size: Theme.caption
                wrapMode: Text.WordWrap; elide: Text.ElideNone
            }

            // ================================ general ================================
            Column {
                width: parent.width
                spacing: Theme.s3
                visible: view.page === "general"

                Section {
                    width: parent.width
                    order: 0
                    title: I18n.t("set.appearance")
                    Choice { label: I18n.t("set.theme"); value: view.s.theme || "system"
                             model: [{ key: "system", label: I18n.t("set.themeSystem") }, { key: "dark", label: I18n.t("set.themeDark") }, { key: "light", label: I18n.t("set.themeLight") }]
                             onPicked: function (key) { view.set("theme", key) } }
                    Choice { label: I18n.t("set.language"); value: view.s.language || "auto"
                             model: [{ key: "auto", label: I18n.t("set.langAuto") }, { key: "tr", label: "Türkçe" }, { key: "en", label: "English" }]
                             onPicked: function (key) { view.set("language", key) } }
                }

                Section {
                    width: parent.width
                    order: 1
                    title: I18n.t("set.panelIcon")
                    hint: I18n.t("set.iconHint")
                    Choice { label: I18n.t("set.icon"); value: view.s.icon || "min"
                             model: [{ key: "min", label: I18n.t("set.iconMin") }, { key: "average", label: I18n.t("set.iconAverage") }]
                             onPicked: function (key) { view.set("icon", key) } }
                    Choice { label: I18n.t("set.iconWindow"); value: view.s.icon_window || "both"
                             model: [{ key: "both", label: I18n.t("set.iconBoth") }, { key: "session", label: I18n.t("set.iconSession") },
                                     { key: "weekly", label: I18n.t("set.iconWeekly") }]
                             onPicked: function (key) { view.set("icon_window", key) } }
                }

                Section {
                    width: parent.width
                    order: 2
                    title: I18n.t("set.refreshNotify")
                    Choice { label: I18n.t("set.refresh"); value: String(view.s.refresh || 60)
                             model: [{ key: "60", label: I18n.t("set.every", 1) }, { key: "120", label: I18n.t("set.every", 2) }, { key: "300", label: I18n.t("set.every", 5) }, { key: "900", label: I18n.t("set.every", 15) }]
                             onPicked: function (key) { view.set("refresh", Number(key)) } }
                    Toggle { width: parent.width; text: I18n.t("set.notify"); description: I18n.t("set.notifyHint"); checked: !!view.s.notify; onToggled: function (on) { view.set("notify", on) } }
                }

                Section {
                    width: parent.width
                    order: 3
                    title: I18n.t("set.system")
                    Toggle { width: parent.width; visible: !view.s.autostartStore; text: I18n.t("set.autostart")
                             description: view.s.plasmoid ? I18n.t("set.autostartPlasma") : view.s.autostartSupported ? I18n.t("set.autostartHint") : I18n.t("set.autostartNo")
                             enabled: !!view.s.autostartSupported && !view.s.plasmoid; checked: !!view.s.autostart || !!view.s.plasmoid
                             onToggled: function (on) { backend.setAutostart(on) } }
                    // the Microsoft Store build: its StartupTask is turned on and off in Windows Settings
                    T { width: parent.width; visible: !!view.s.autostartStore; text: I18n.t("set.autostartStore")
                        tone: "ash"; size: Theme.captionSm; wrapMode: Text.Wrap; elide: Text.ElideNone }
                    Flow {
                        width: parent.width
                        spacing: Theme.s2
                        Btn { visible: !!view.s.autostartStore; text: I18n.t("set.startupApps"); icon: "settings"
                              onClicked: backend.openStartupSettings() }
                        Btn { text: I18n.t("set.openData"); icon: "folder"; onClicked: backend.openDataDir() }
                        Btn { text: I18n.t("set.rescan"); icon: "refresh"; onClicked: backend.rescan() }
                        // with the Plasma widget the service comes straight back, so there is nothing to quit
                        Btn { visible: !view.s.plasmoid && !view.st.embedded; text: I18n.t("set.quit"); kind: "quiet"; onClicked: backend.quit() }
                    }
                    // new versions (update.py): hidden with sample data, where nothing is checked, and in
                    // the Microsoft Store build, which the Store updates
                    Toggle { width: parent.width; visible: (!view.st.status || !view.st.status.demo) && view.upd.kind !== "store"
                             text: I18n.t("set.updateCheck"); description: I18n.t("set.updateCheckHint")
                             checked: view.s.update_check !== false; onToggled: function (on) { view.set("update_check", on) } }
                    T { width: parent.width; visible: !view.st.status || !view.st.status.demo
                        text: view.updateLine(); tone: view.upd.status === "error" ? "body" : "ash"; size: Theme.captionSm
                        wrapMode: Text.Wrap; elide: Text.ElideNone }
                    Flow {
                        width: parent.width
                        spacing: Theme.s2
                        visible: (!view.st.status || !view.st.status.demo) && view.upd.kind !== "store"
                        // only for a version newer than this one (a failed check keeps the last version seen)
                        Btn { visible: view.upd.status === "available" || (view.upd.status === "error" && !!view.upd.newer)
                              text: view.upd.installable ? I18n.t("upd.install") : I18n.t("upd.page")
                              icon: "download"; kind: view.upd.installable ? "primary" : "ghost"; onClicked: backend.installUpdate() }
                        Btn { text: I18n.t("upd.check"); icon: "refresh"; kind: "quiet"
                              busy: view.upd.status === "checking"
                              enabled: ["checking", "downloading", "installing"].indexOf(view.upd.status) < 0
                              onClicked: backend.checkUpdate() }
                    }
                    // the anonymous usage count (usage_count.py): hidden with sample data and in the
                    // Microsoft Store build, which send nothing
                    Toggle { width: parent.width; visible: (!view.st.status || !view.st.status.demo) && view.upd.kind !== "store"
                             text: I18n.t("set.usageCount"); description: I18n.t("set.usageCountHint")
                             checked: view.s.usage_count !== false; onToggled: function (on) { view.set("usage_count", on) } }
                    T { width: parent.width; text: I18n.t("set.version", view.s.version || "", view.s.dataDir || ""); tone: "ash"; size: Theme.captionSm; wrapMode: Text.WrapAnywhere; elide: Text.ElideNone }
                }
            }

            // ================================ accounts ================================
            Column {
                width: parent.width
                spacing: Theme.s3
                visible: view.page === "accounts"

                // one card per subscription: its switch and its extra profile folders together
                Repeater {
                    model: ["claude", "codex"]
                    delegate: Section {
                        id: agentCard
                        required property string modelData
                        required property int index
                        readonly property var dirs: view.s.profiles ? view.s.profiles[modelData] || [] : []
                        width: column.width
                        order: index
                        title: modelData === "claude" ? "Claude Code" : "Codex"
                        Toggle {
                            width: parent.width
                            text: I18n.t(agentCard.modelData === "claude" ? "set.claude" : "set.codex")
                            description: I18n.t(agentCard.modelData === "claude" ? "set.claudeHint" : "set.codexHint")
                            checked: !!view.s[agentCard.modelData]
                            onToggled: function (on) { view.set(agentCard.modelData, on) }
                        }
                        ClaudeSetup {
                            objectName: "claudeSetupSettings"
                            readonly property var state: view.s.claudeSetup || ({})
                            width: parent.width
                            visible: agentCard.modelData === "claude" && (!!state.missing || !!state.signedOut)
                            info: state
                        }
                        Item {
                            width: parent.width; height: 26
                            T { text: I18n.t("set.profileDirs"); tone: "body"; strong: true; anchors.verticalCenter: parent.verticalCenter }
                            Btn { anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; text: I18n.t("set.addProfile"); icon: "plus"; kind: "quiet"; implicitHeight: 26
                                  onClicked: backend.addProfile(agentCard.modelData) }
                        }
                        Repeater {
                            model: agentCard.dirs
                            delegate: Item {
                                required property var modelData
                                width: view.inner; height: 22
                                Icon { name: "folder"; width: 14; height: 14; color: Theme.mute; anchors.verticalCenter: parent.verticalCenter }
                                T {
                                    x: 20; width: parent.width - 60
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData.path + (modelData.default ? "  · " + I18n.t("set.default") : "") + (modelData.exists ? "" : "  · " + I18n.t("set.missing"))
                                    tone: modelData.exists ? "body" : "ash"; size: Theme.caption
                                    elide: Text.ElideMiddle
                                }
                                Btn {
                                    visible: !modelData.default
                                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                    icon: "close"; kind: "quiet"; implicitHeight: 22
                                    tip: I18n.t("set.remove")
                                    onClicked: backend.removeProfile(agentCard.modelData, modelData.path)
                                }
                            }
                        }
                        T {
                            width: parent.width
                            text: I18n.t(agentCard.modelData === "claude" ? "set.profilesHintClaude" : "set.profilesHintCodex")
                            tone: "ash"; size: Theme.captionSm; wrapMode: Text.WordWrap; elide: Text.ElideNone
                        }
                    }
                }

                Section {
                    id: keysCard
                    objectName: "keysCard"
                    property bool adding: false
                    readonly property var list: view.s.api_accounts || []
                    width: parent.width
                    order: 2
                    visible: view.catalog.keys.length > 0
                    title: I18n.t("set.apiKeys")
                    hint: I18n.t("set.apiKeysHint")
                    badge: list.length ? String(list.length) : ""
                    T { visible: !keysCard.list.length; text: I18n.t("set.apiNone"); tone: "ash"; size: Theme.caption }
                    Repeater {
                        model: keysCard.list
                        delegate: Item {
                            required property var modelData
                            width: view.inner; height: 24
                            Pill { id: providerPill; text: view.nameOf(view.catalog.keys, modelData.provider, "id"); anchors.verticalCenter: parent.verticalCenter }
                            T {
                                x: providerPill.width + Theme.s2; width: parent.width - x - 70
                                anchors.verticalCenter: parent.verticalCenter
                                text: (modelData.label ? modelData.label + " · " : "") + (modelData.hasKey ? I18n.t("set.keySaved") : I18n.t("set.noKey"))
                                      + Object.keys(modelData.options || {}).map(function (k) { return " · " + modelData.options[k] }).join("")
                                tone: "body"; size: Theme.caption; elide: Text.ElideRight
                            }
                            Btn { anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; text: I18n.t("set.remove"); kind: "quiet"; implicitHeight: 22
                                  onClicked: backend.removeApiKey(modelData.id) }
                        }
                    }
                    Btn { visible: !keysCard.adding; text: I18n.t("set.addKey"); icon: "plus"; onClicked: keysCard.adding = true }
                    Inset {
                        visible: keysCard.adding
                        Choice { width: parent.width; label: I18n.t("set.apiProvider"); value: view.apiInfo ? view.apiInfo.id : ""
                                 model: view.catalog.keys.map(function (k) { return { key: k.id, label: k.name } })
                                 onPicked: function (key) { view.apiProvider = key; view.apiOptions = ({}) } }
                        Repeater {
                            model: view.apiInfo ? view.apiInfo.options : []
                            delegate: Row {
                                required property var modelData
                                width: view.inner - 2 * Theme.s3; spacing: Theme.s2
                                T { width: 110; text: I18n.t("set.option." + modelData.name) === "set.option." + modelData.name ? modelData.name : I18n.t("set.option." + modelData.name)
                                    anchors.verticalCenter: parent.verticalCenter; elide: Text.ElideRight }
                                Select {
                                    visible: modelData.choices.length > 0
                                    width: parent.width - 110 - Theme.s2
                                    value: view.apiOptions[modelData.name] || (modelData.choices[0] || "")
                                    model: modelData.choices.map(function (c) { return { key: c, label: c } })
                                    onPicked: function (key) { var o = Object.assign({}, view.apiOptions); o[modelData.name] = key; view.apiOptions = o }
                                }
                                Field {
                                    visible: modelData.choices.length === 0
                                    width: parent.width - 110 - Theme.s2
                                    text: view.apiOptions[modelData.name] || ""
                                    onTextEdited: { var o = Object.assign({}, view.apiOptions); o[modelData.name] = text; view.apiOptions = o }
                                }
                            }
                        }
                        Field { id: apiLabel; width: parent.width; placeholderText: I18n.t("set.apiLabel") }
                        Field { id: apiKey; width: parent.width; echoMode: TextInput.Password; placeholderText: I18n.t("set.apiKey") }
                        T { width: parent.width; visible: !!view.apiInfo; text: view.apiInfo ? view.hint("key", view.apiInfo.id, view.apiInfo.hint) + view.caveat(view.apiInfo.verified) : ""
                            tone: "ash"; size: Theme.captionSm; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                        // organisation admin keys can do far more than read usage
                        Banner { width: parent.width; visible: !!(view.apiInfo && view.apiInfo.admin); tone: "warn"; text: I18n.t("set.keyAdmin") }
                        Row {
                            spacing: Theme.s2
                            Btn {
                                text: I18n.t("set.add"); kind: "primary"; enabled: apiKey.text.trim().length > 0 && !!view.apiInfo
                                onClicked: {
                                    var o = {}
                                    view.apiInfo.options.forEach(function (opt) {
                                        var v = view.apiOptions[opt.name] || (opt.choices.length ? opt.choices[0] : "")
                                        if (v) o[opt.name] = v
                                    })
                                    backend.addApiKey(view.apiInfo.id, apiLabel.text, apiKey.text, JSON.stringify(o))
                                    apiKey.text = ""; apiLabel.text = ""; view.apiOptions = ({})
                                    keysCard.adding = false
                                }
                            }
                            Btn { text: I18n.t("set.cancel"); kind: "quiet"; onClicked: { apiKey.text = ""; apiLabel.text = ""; view.apiOptions = ({}); keysCard.adding = false } }
                        }
                    }
                }

                Section {
                    width: parent.width
                    order: 3
                    visible: view.catalog.local.length > 0
                    title: I18n.t("set.localLogins")
                    hint: I18n.t("set.localLoginsHint")
                    badge: view.localOn.length ? I18n.t("set.countOn", view.localOn.length) : ""
                    Repeater {
                        model: view.localShown
                        delegate: Toggle {
                            required property var modelData
                            readonly property bool on: view.localOn.indexOf(modelData.id) >= 0
                            readonly property bool here: !!view.detected.local[modelData.id]
                            width: view.inner
                            text: modelData.name
                            tags: view.tags(modelData, !here)
                            description: view.hint("local", modelData.id, modelData.hint)
                            checked: on
                            enabled: here || on
                            onToggled: function (value) { backend.setLocalQuota(modelData.id, value) }
                        }
                    }
                    Fold {
                        objectName: "localFold"
                        width: parent.width
                        visible: view.localMissing.length > 0
                        title: I18n.t("set.missingTools", view.localMissing.length)
                        summary: view.names(view.localMissing)
                        Repeater {
                            model: view.localMissing
                            delegate: Toggle {
                                required property var modelData
                                width: view.inner
                                text: modelData.name
                                tags: view.tags(modelData, false)
                                description: view.hint("local", modelData.id, modelData.hint)
                                checked: false
                                enabled: false
                            }
                        }
                    }
                    Rectangle { width: parent.width; height: 1; color: Theme.hairline }
                    Toggle { width: parent.width; text: I18n.t("set.local"); description: I18n.t("set.localHint"); checked: !!view.s.local; onToggled: function (on) { view.set("local", on) } }
                    T { width: parent.width; visible: view.anyUnverified(view.catalog.local); text: I18n.t("set.unverifiedNote"); tone: "ash"; size: Theme.captionSm; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                }
            }

            // ================================ tokens ================================
            Column {
                width: parent.width
                spacing: Theme.s3
                visible: view.page === "tokens"

                Section {
                    width: parent.width
                    order: 0
                    title: I18n.t("set.tokenLogs")
                    Toggle { width: parent.width; text: I18n.t("set.tokens"); description: I18n.t("set.tokensHint"); checked: !!view.s.tokens; onToggled: function (on) { view.set("tokens", on) } }
                    Rectangle { width: parent.width; height: 1; color: Theme.hairline; visible: view.catalog.agents.length > 0 }
                    Column {
                        width: parent.width
                        spacing: 3
                        visible: view.catalog.agents.length > 0
                        T { text: I18n.t("set.otherAgents"); tone: "body"; strong: true }
                        T { width: parent.width; text: I18n.t("set.agentLogsHint"); tone: "ash"; size: Theme.captionSm; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                    }
                    T { visible: view.catalog.agents.length > 0 && !view.agentsShown.length; text: I18n.t("set.noOtherAgents"); tone: "ash"; size: Theme.caption }
                    Repeater {
                        model: view.agentsShown
                        delegate: Toggle {
                            required property var modelData
                            width: view.inner
                            text: modelData.name
                            tags: view.tags(modelData, false)
                            checked: (view.s.agents_off || []).indexOf(modelData.id) < 0
                            enabled: !!view.s.tokens
                            onToggled: function (value) { backend.setAgentLogs(modelData.id, value) }
                        }
                    }
                    Fold {
                        objectName: "agentFold"
                        width: parent.width
                        visible: view.agentsMissing.length > 0
                        title: I18n.t("set.missingAgents", view.agentsMissing.length)
                        summary: view.names(view.agentsMissing)
                        Repeater {
                            model: view.agentsMissing
                            delegate: Toggle {
                                required property var modelData
                                width: view.inner
                                text: modelData.name
                                tags: view.tags(modelData, false)
                                checked: (view.s.agents_off || []).indexOf(modelData.id) < 0
                                enabled: !!view.s.tokens
                                onToggled: function (value) { backend.setAgentLogs(modelData.id, value) }
                            }
                        }
                    }
                    T { width: parent.width; visible: view.anyUnverified(view.catalog.agents); text: I18n.t("set.unverifiedNote"); tone: "ash"; size: Theme.captionSm; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                }

                Section {
                    id: aliasSection
                    width: parent.width
                    order: 1
                    title: I18n.t("set.aliases")
                    hint: I18n.t("set.aliasesHint")
                    badge: view.unmapped ? I18n.t("set.unmapped", view.unmapped) : ""
                    badgeTone: "warn"
                    T { visible: view.unpriced.length === 0 && Object.keys(view.s.aliases || {}).length === 0; text: I18n.t("set.aliasesNone"); tone: "ash"; size: Theme.caption }
                    Repeater {
                        model: {
                            var names = {}, out = []
                            view.unpriced.forEach(function (m) { if (!names[m.model]) { names[m.model] = 1; out.push({ model: m.model, route: m.route, auto: m.cost !== null && !(view.s.aliases || {})[m.model.toLowerCase()] ? m.priced_as : "" }) } })
                            Object.keys(view.s.aliases || {}).forEach(function (k) { if (!names[k]) { names[k] = 1; out.push({ model: k, route: "", auto: "" }) } })
                            return out
                        }
                        delegate: Row {
                            required property var modelData
                            spacing: Theme.s2
                            width: view.inner
                            T { width: 110; text: modelData.model + (modelData.route && modelData.route !== "direct" ? " @" + modelData.route : ""); tone: "ink"; anchors.verticalCenter: parent.verticalCenter }
                            Field {
                                id: target
                                width: parent.width - 110 - 70 - 2 * Theme.s2
                                text: (view.s.aliases || {})[modelData.model.toLowerCase()] || ""
                                placeholderText: modelData.auto ? I18n.t("set.aliasAuto", modelData.auto) : "gpt-6.2-astra"
                            }
                            Btn { width: 70; text: I18n.t("set.save"); onClicked: backend.setAlias(modelData.model, target.text) }
                        }
                    }
                }
            }

            // ================================ routers ================================
            Column {
                width: parent.width
                spacing: Theme.s3
                visible: view.page === "routers"

                Section {
                    width: parent.width
                    order: 0
                    title: "OmniRoute"
                    hint: I18n.t("set.omniHint")
                    // "connected" only on evidence: a failing fetch says so, a passed test says connected,
                    // otherwise the address is merely saved
                    readonly property bool failing: !!view.omni.error
                    readonly property bool tested: !!(view.omni.test && view.omni.test.ok)
                    badge: !view.s.omni ? "" : failing ? I18n.t("set.failing") : tested ? I18n.t("set.connected") : I18n.t("set.saved")
                    badgeTone: failing ? "bad" : tested ? "good" : "neutral"
                    Field { id: omniUrl; width: parent.width; placeholderText: "http://localhost:20128"; text: view.s.omni || "" }
                    Field {
                        id: omniToken
                        width: parent.width
                        echoMode: TextInput.Password
                        placeholderText: view.s.hasOmniToken ? I18n.t("set.tokenSaved") : I18n.t("set.tokenPlaceholder")
                    }
                    T { width: parent.width; text: I18n.t("set.tokenHow"); tone: "ash"; size: Theme.captionSm; wrapMode: Text.WordWrap; elide: Text.ElideNone; font.family: "monospace" }
                    Flow {
                        width: parent.width
                        spacing: Theme.s2
                        Btn { text: I18n.t("set.save"); kind: "primary"; onClicked: { backend.setOmni(omniUrl.text, omniToken.text); omniToken.text = "" } }
                        Btn { text: I18n.t("set.test"); busy: !!(view.omni.test && view.omni.test.busy); onClicked: backend.testOmni(omniUrl.text, omniToken.text) }
                        Btn { visible: !!view.s.omni; text: I18n.t("set.disconnect"); kind: "quiet"; onClicked: { omniUrl.text = ""; backend.setOmni("", "") } }
                    }
                    Banner {
                        width: parent.width
                        visible: !!(view.omni.test && view.omni.test.message)
                        tone: view.omni.test && view.omni.test.ok ? "good" : "bad"
                        text: view.omni.test ? view.omni.test.message || "" : ""
                    }
                    Toggle { width: parent.width; visible: !!view.s.omni; text: I18n.t("set.omniTraffic"); description: I18n.t("set.omniTrafficHint"); checked: !!view.s.omni_traffic; onToggled: function (on) { view.set("omni_traffic", on) } }
                }

                Section {
                    id: routersCard
                    objectName: "routersCard"
                    property bool adding: false
                    property string pending: ""          // kind|url just added: the form closes once it is in the list
                    property string prefilled: ""        // the hosted address the form filled in itself, never what was typed
                    readonly property var list: view.s.routers || []
                    width: parent.width
                    order: 1
                    visible: view.routerKinds.length > 0
                    title: I18n.t("set.routers")
                    hint: I18n.t("set.routersHint")
                    badge: list.length ? String(list.length) : ""
                    onListChanged: {
                        if (pending && list.some(function (r) { return r.kind + "|" + r.url === routersCard.pending })) {
                            pending = ""; adding = false; routerUrl.text = ""
                        }
                    }
                    T { visible: !routersCard.list.length; text: I18n.t("set.routerNone"); tone: "ash"; size: Theme.caption }
                    Repeater {
                        model: routersCard.list
                        delegate: Column {
                            required property var modelData
                            width: view.inner
                            spacing: 2
                            readonly property string error: ((view.st.routers || {}).errors || {})[modelData.id] || ""
                            Item {
                                width: parent.width; height: 24
                                Pill { id: kindPill; text: view.nameOf(view.catalog.routers, modelData.kind, "kind"); anchors.verticalCenter: parent.verticalCenter }
                                T {
                                    x: kindPill.width + Theme.s2; width: parent.width - x - 70
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData.url + " · " + (modelData.hasToken ? I18n.t("set.keySaved") : I18n.t("set.noKey"))
                                          + (modelData.traffic === false ? " · " + I18n.t("set.routerLimitsOnly") : "")
                                    tone: "body"; size: Theme.caption; elide: Text.ElideMiddle
                                }
                                Btn { anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; text: I18n.t("set.remove"); kind: "quiet"; implicitHeight: 22
                                      onClicked: backend.removeRouter(modelData.id) }
                            }
                            T { visible: !!parent.error; width: parent.width; text: parent.error; color: Theme.bad; size: Theme.captionSm; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                        }
                    }
                    Btn { visible: !routersCard.adding; text: I18n.t("set.addRouter"); icon: "plus"; onClicked: routersCard.adding = true }
                    Inset {
                        visible: routersCard.adding
                        Choice { objectName: "routerKindChoice"; width: parent.width; label: I18n.t("set.routerKind"); value: view.routerInfo ? view.routerInfo.kind : ""
                                 model: view.routerKinds.map(function (r) { return { key: r.kind, label: r.name } })
                                 onPicked: function (key) {
                                     view.routerKind = key
                                     // hosted services have one fixed address: offer it instead of a localhost guess.
                                     // Only an empty field or one still holding the previous kind's own address changes,
                                     // so a key is never sent to the last kind's host and typed text is kept.
                                     var info = view.routerKinds.filter(function (r) { return r.kind === key })[0]
                                     var url = routerUrl.text.trim()
                                     if (!url || url === routersCard.prefilled) {
                                         routersCard.prefilled = info && info.placeholder ? info.placeholder : ""
                                         routerUrl.text = routersCard.prefilled
                                     }
                                 } }
                        Field { id: routerUrl; objectName: "routerUrl"; width: parent.width; placeholderText: view.routerInfo ? view.routerInfo.placeholder || "http://localhost:" + view.routerInfo.port : "" }
                        Field { id: routerToken; width: parent.width; echoMode: TextInput.Password; placeholderText: I18n.t("set.routerToken") }
                        T { width: parent.width; visible: !!(view.routerInfo && view.routerInfo.hint); text: view.routerInfo ? view.hint("router", view.routerInfo.kind, view.routerInfo.hint) + view.caveat(view.routerInfo.verified) : ""
                            tone: "ash"; size: Theme.captionSm; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                        Banner { width: parent.width; visible: !!(view.routerInfo && view.routerInfo.admin); tone: "warn"; text: I18n.t("set.routerAdmin") }
                        Flow {
                            width: parent.width
                            spacing: Theme.s2
                            Btn { text: I18n.t("set.add"); kind: "primary"; enabled: routerUrl.text.trim().length > 0 && !!view.routerInfo
                                  onClicked: {
                                      routersCard.pending = view.routerInfo.kind + "|" + routerUrl.text.trim().replace(/\/+$/, "")
                                      backend.addRouter(view.routerInfo.kind, routerUrl.text, routerToken.text)
                                      routerToken.text = ""
                                  } }
                            Btn { text: I18n.t("set.test"); enabled: routerUrl.text.trim().length > 0 && !!view.routerInfo
                                  busy: !!(view.routerInfo && (view.s.routerTests || {})[view.routerInfo.kind] && view.s.routerTests[view.routerInfo.kind].busy)
                                  onClicked: backend.testRouter(view.routerInfo.kind, routerUrl.text, routerToken.text) }
                            Btn { text: I18n.t("set.cancel"); kind: "quiet"
                                  onClicked: { routerUrl.text = ""; routerToken.text = ""; routersCard.pending = ""; routersCard.prefilled = ""; routersCard.adding = false } }
                        }
                        Banner {
                            readonly property var result: view.routerInfo ? (view.s.routerTests || {})[view.routerInfo.kind] || null : null
                            width: parent.width
                            visible: !!(result && result.message)
                            tone: result && result.ok ? "good" : "bad"
                            text: result ? result.message || "" : ""
                        }
                    }
                }
            }
        }
    }

    // a label and a drop-down on one line
    component Choice: Row {
        id: choice
        property alias label: caption.text
        property alias value: select.value
        property alias model: select.model
        signal picked(string key)
        width: parent ? parent.width : 0
        spacing: Theme.s2
        T { id: caption; width: 120; anchors.verticalCenter: parent.verticalCenter }
        Select { id: select; width: parent.width - 120 - Theme.s2; onPicked: function (key) { choice.picked(key) } }
    }

    // a framed sub-form inside a card (adding a key or a router)
    component Inset: Rectangle {
        default property alias content: form.data
        width: parent ? parent.width : 0
        height: form.implicitHeight + 2 * Theme.s3
        radius: Theme.radiusMd
        color: "transparent"
        border.width: 1
        border.color: Theme.hairline
        Column {
            id: form
            x: Theme.s3; y: Theme.s3
            width: parent.width - 2 * Theme.s3
            spacing: Theme.s2
        }
    }
}
