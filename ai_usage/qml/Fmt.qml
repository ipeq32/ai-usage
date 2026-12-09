pragma Singleton
import QtQuick

// Number, money and time formatting that follows the UI language.
QtObject {
    readonly property var loc: Qt.locale(I18n.locale)

    function num(value, decimals) {
        return Number(value || 0).toLocaleString(loc, "f", decimals === undefined ? 0 : decimals)
    }
    // compact token counts: 1,2 B / 34 Mn / 19 Mr (tr) or 1.2K / 34M / 19B (en)
    function tokens(value) {
        var n = Math.abs(value || 0), sign = value < 0 ? "-" : ""
        var steps = [[1e12, "T"], [1e9, "B"], [1e6, "M"], [1e3, "K"]]
        for (var i = 0; i < steps.length; i++) {
            if (n >= steps[i][0]) {
                var v = n / steps[i][0]
                return sign + num(v, v < 10 ? 1 : 0) + " " + I18n.t("unit." + steps[i][1])
            }
        }
        return sign + num(n, 0)
    }
    function money(value, symbol, decimals) {
        if (value === null || value === undefined) return "–"
        var n = Number(value)
        // a debt reads "−$3.00", never "$-3.00"
        var places = decimals !== undefined ? decimals : n !== 0 && Math.abs(n) < 10 ? 2 : 0
        return (n < 0 ? "−" : "") + (symbol || "$") + num(Math.abs(n), places)
    }
    function pct(value, decimals) {
        if (value === null || value === undefined) return "–"
        var text = num(value, decimals === undefined ? 0 : decimals)
        return I18n.locale.indexOf("tr") === 0 ? "%" + text : text + "%"
    }
    function share(fraction) { return pct((fraction || 0) * 100, fraction > 0 && fraction < 0.1 ? 1 : 0) }
    // "1 d 4 h", "3 h 12 min", "8 min"
    function span(seconds) {
        seconds = Math.max(0, Math.round(seconds))
        var d = Math.floor(seconds / 86400), h = Math.floor(seconds % 86400 / 3600), m = Math.floor(seconds % 3600 / 60)
        if (d > 0) return I18n.t("span.dh", d, h)
        if (h > 0) return I18n.t("span.hm", h, m)
        return I18n.t("span.m", Math.max(1, m))
    }
    // request durations: OmniRoute reports whole streamed turns, which can take minutes
    function duration(ms) {
        if (ms === null || ms === undefined || isNaN(ms)) return "–"
        if (ms < 1000) return num(ms) + " ms"
        if (ms < 60000) return num(ms / 1000, 1) + " " + I18n.t("unit.s")
        return span(Math.round(ms / 1000))
    }
    function clock(epoch) {
        var date = new Date(epoch * 1000), now = new Date()
        var sameDay = date.toDateString() === now.toDateString()
        var within = Math.abs(date - now) < 6 * 86400000
        return date.toLocaleString(loc, sameDay ? "HH:mm" : within ? "ddd HH:mm" : "d MMM HH:mm")
    }
    function day(iso, pattern) {
        if (!iso) return ""
        var parts = String(iso).split("-")
        var date = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]))
        return date.toLocaleDateString(loc, pattern || "d MMM")
    }
    function ago(epoch) {
        var s = Date.now() / 1000 - epoch
        if (s < 90) return I18n.t("ago.now")
        if (s < 3600) return I18n.t("ago.min", Math.round(s / 60))
        if (s < 86400) return I18n.t("ago.hour", Math.round(s / 3600))
        return I18n.t("ago.day", Math.round(s / 86400))
    }
}
