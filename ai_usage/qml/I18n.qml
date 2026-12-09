pragma Singleton
import QtQuick

// Strings come from ai_usage/i18n.py; t("key", a, b) fills %1, %2.
QtObject {
    property var strings: ({})
    property string locale: "tr_TR"
    function t(key) {
        var text = strings[key] !== undefined ? strings[key] : key
        var args = arguments
        // one pass, so an argument that itself contains "%2" (Turkish "%29") is never re-expanded
        return text.replace(/%(\d)(?!\d)/g, function (match, n) { return n < args.length ? String(args[n]) : match })
    }
}
