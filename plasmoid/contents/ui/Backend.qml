import QtQuick
import org.kde.plasma.workspace.dbus as DBus

// Stands in for the Python backend object the shared views talk to: the same stateJson and
// slots, carried over the session bus to the ai-usage service (which the bus starts on the
// first call). The service answers Core(rev) with '' while nothing has changed.
QtObject {
    id: backend

    property string stateJson: "{}"
    property string raw: ""               // last document from the service, as sent
    property var state: null              // ... and parsed
    property var strings: ({})            // interface strings, fetched once per language
    property string stringsLang: ""
    property string rev: ""
    property bool online: false
    property string problem: ""
    property bool waiting: false

    // set by the widget
    property bool plasmaDark: true
    property real motion: 1
    property var collapse: function () {}

    signal showTab(string name)

    readonly property var target: ({ service: "io.aiusage.Daemon", path: "/io/aiusage/Backend", iface: "io.aiusage.Backend" })

    function unwrap(value) {
        return value !== null && typeof value === "object" && value.value !== undefined ? value.value : value
    }
    function message(member, args, signature) {
        return { service: target.service, path: target.path, iface: target.iface,
                 member: member, arguments: args, signature: signature }
    }

    // the views always see the widget's own view of light/dark and animation speed
    function rebuild() {
        if (!raw)
            return
        var st = JSON.parse(raw)           // a fresh copy to decorate
        st.strings = strings
        st.embedded = true
        st.motion = motion
        // the theme chosen in the settings wins; "system" follows the Plasma colour scheme
        var theme = st.settings ? st.settings.theme : "system"
        st.dark = theme === "dark" ? true : theme === "light" ? false : plasmaDark
        stateJson = JSON.stringify(st)
    }
    onPlasmaDarkChanged: rebuild()
    onMotionChanged: rebuild()

    function poll() {
        if (backend.waiting)
            return
        backend.waiting = true
        DBus.SessionBus.asyncCall(backend.message("Core", [backend.rev], "(s)"), function (reply) {
            backend.waiting = false
            var text = backend.unwrap(reply.value)
            backend.online = true
            backend.problem = ""
            if (!text)
                return
            try {
                backend.state = JSON.parse(text)
            } catch (e) {
                backend.problem = String(e)
                return
            }
            backend.raw = text
            backend.rev = String(backend.state.rev)
            if (backend.state.lang !== backend.stringsLang)
                backend.fetchStrings(backend.state.lang)
            backend.rebuild()
        }, function (reply) {
            backend.waiting = false
            backend.online = false
            backend.rev = ""            // a restarted service starts its own count again
            backend.problem = reply && reply.error ? (reply.error.name + ": " + reply.error.message) : String(reply)
        })
    }

    function fetchStrings(lang) {
        DBus.SessionBus.asyncCall(backend.message("Strings", [lang || ""], "(s)"), function (reply) {
            try {
                backend.strings = JSON.parse(backend.unwrap(reply.value))
                backend.stringsLang = lang
                backend.rebuild()
            } catch (e) {
                backend.problem = String(e)
            }
        }, function () {})
    }

    function call(name, args) {
        DBus.SessionBus.asyncCall(message("Call", [name, JSON.stringify(args)], "(ss)"),
                                  function () { backend.poll() }, function () { backend.poll() })
    }

    // the slots the shared views call
    function refresh() { call("refresh", []) }
    function rescan() { call("rescan", []) }
    function setOption(key, value) { call("setOption", [key, value]) }
    function setTokenFilter(period, agent, route) { call("setTokenFilter", [period, agent, route]) }
    function setIncluded(key, on) { call("setIncluded", [key, on]) }
    function setAlias(model, target) { call("setAlias", [model, target]) }
    function setOmni(url, token) { call("setOmni", [url, token]) }
    function testOmni(url, token) { call("testOmni", [url, token]) }
    function addProfile(agent) { collapse(); call("addProfile", [agent]) }      // the folder picker is a window
    function removeProfile(agent, path) { call("removeProfile", [agent, path]) }
    function setAutostart(on) { call("setAutostart", [on]) }
    function addRouter(kind, url, token) { call("addRouter", [kind, url, token]) }
    function removeRouter(id) { call("removeRouter", [id]) }
    function testRouter(kind, url, token) { call("testRouter", [kind, url, token]) }
    function addApiKey(provider, label, key, options) { call("addApiKey", [provider, label, key, options]) }
    function removeApiKey(id) { call("removeApiKey", [id]) }
    function setLocalQuota(id, on) { call("setLocalQuota", [id, on]) }
    function setAgentLogs(id, on) { call("setAgentLogs", [id, on]) }
    function openDataDir() { collapse(); call("openDataDir", []) }
    function checkUpdate() { call("checkUpdate", []) }
    function openStartupSettings() {}   // the Microsoft Store build only (Windows)
    function installUpdate() { collapse(); call("installUpdate", []) }   // from here it opens the download page
    function setupClaude() { collapse(); call("setupClaude", []) }
    function openWindow(tab) { collapse(); call("openWindow", [tab || "limits"]) }
    function closePanel() { collapse() }
    function quit() {}
}
