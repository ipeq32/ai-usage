import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.extras as PlasmaExtras
import org.kde.kirigami as Kirigami
import "app" as App

// AI Usage as a Plasma widget: the ring icon in the panel, the shared views in its popup.
// The numbers come from the ai-usage service over the session bus (see Backend.qml).
PlasmoidItem {
    id: root

    readonly property var st: JSON.parse(backend.stateJson)
    readonly property var strings: st.strings || ({})
    readonly property var iconValue: st.icon ? st.icon.value : null
    readonly property var backendRef: backend
    readonly property bool turkish: Qt.locale().name.indexOf("tr") === 0
    function t(key, fallbackTr, fallbackEn) { return strings[key] || (turkish ? fallbackTr : fallbackEn) }
    function luminance(c) { return 0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b }

    Backend {
        id: backend
        plasmaDark: root.luminance(Kirigami.Theme.backgroundColor) < 0.5
        motion: Kirigami.Units.longDuration < 20 ? 0 : Math.min(2, Kirigami.Units.longDuration / 200)
        collapse: function () { root.expanded = false }
    }

    // fast while the popup is open, slow in the panel (the icon only needs the summary)
    Timer {
        interval: root.expanded ? 1000 : backend.online ? 10000 : 15000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: backend.poll()
    }

    onExpandedChanged: {
        if (!root.expanded)
            return
        backend.poll()
        // numbers older than a minute: ask for fresh ones while the popup opens
        var s = st.status || {}
        if (backend.online && !s.busy && (!s.updated || Date.now() / 1000 - s.updated > 60))
            backend.refresh()
    }

    Plasmoid.icon: "view-statistics"
    toolTipMainText: "AI Usage"
    toolTipSubText: {
        if (!backend.online)
            return root.t("", "Servise bağlanılıyor…", "Connecting to the service…")
        var lines = st.icon && st.icon.lines ? st.icon.lines : []
        return lines.join("\n")
    }
    toolTipTextFormat: Text.PlainText

    Plasmoid.contextualActions: [
        PlasmaCore.Action {
            text: root.t("tray.window", "Pencerede aç", "Open in window")
            icon.name: "window-new"
            onTriggered: backend.openWindow("limits")
        },
        PlasmaCore.Action {
            text: root.t("tray.refresh", "Şimdi yenile", "Refresh now")
            icon.name: "view-refresh"
            onTriggered: backend.refresh()
        },
        PlasmaCore.Action {
            text: root.t("set.openData", "Veri klasörü", "Data folder")
            icon.name: "folder-open"
            onTriggered: backend.openDataDir()
        }
    ]

    switchWidth: Kirigami.Units.gridUnit * 14
    switchHeight: Kirigami.Units.gridUnit * 14

    compactRepresentation: CompactRepresentation {}

    fullRepresentation: PlasmaExtras.Representation {
        id: full
        Layout.minimumWidth: 380
        Layout.minimumHeight: 440
        Layout.preferredWidth: 440
        Layout.preferredHeight: 660
        Layout.maximumWidth: 720
        Layout.maximumHeight: 1000
        collapseMarginsHint: true

        App.Main {
            id: main
            anchors.fill: parent
            compact: true
            cornerRadius: Kirigami.Units.cornerRadius
            visible: backend.state !== null
        }

        // before the service has answered once: say what is happening instead of empty cards
        Rectangle {
            anchors.fill: parent
            visible: backend.state === null
            radius: Kirigami.Units.cornerRadius
            color: backend.plasmaDark ? "#07080a" : "#f4f4f5"
            Column {
                anchors.centerIn: parent
                width: parent.width - 64
                spacing: 10
                Text {
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    color: backend.plasmaDark ? "#f4f4f6" : "#101113"
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    text: backend.problem === "" ? root.t("", "AI Usage servisi başlatılıyor…", "Starting the AI Usage service…")
                                                 : root.t("", "AI Usage servisine ulaşılamadı", "Cannot reach the AI Usage service")
                }
                Text {
                    width: parent.width
                    visible: backend.problem !== ""
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    color: backend.plasmaDark ? "#9c9c9d" : "#64656a"
                    font.pixelSize: 12
                    text: root.t("", "Kurulumu yenilemek için proje klasöründe ./install.sh çalıştırın.\n",
                                     "Run ./install.sh in the project folder to repair the install.\n") + backend.problem
                }
            }
        }

        Connections {
            target: root
            function onExpandedChanged() {
                if (root.expanded) {
                    main.intro()
                    main.forceActiveFocus()
                }
            }
        }
        Connections {
            target: backend
            function onShowTab(name) { main.tab = name }
        }
    }
}
