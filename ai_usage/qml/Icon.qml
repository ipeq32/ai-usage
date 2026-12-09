import QtQuick
import QtQuick.Shapes
import "."

// Stroke icons on a 24x24 grid (drawn here, no icon font needed).
Item {
    id: icon
    property string name: ""
    property color color: Theme.body
    property real stroke: 1.8
    width: 16; height: 16
    readonly property var paths: ({
        "refresh": "M21 12a9 9 0 1 1-2.64-6.36 M21 4v5h-5",
        "expand": "M15 3h6v6 M9 21H3v-6 M21 3l-7 7 M3 21l7-7",
        "settings": "M4 6h10 M18 6h2 M4 12h4 M12 12h8 M4 18h12 M20 18h0 M16 4v4 M10 10v4 M18 16v4",
        "chevron": "M6 9l6 6 6-6",
        "close": "M6 6l12 12 M18 6L6 18",
        "info": "M12 8h.01 M11 12h1v5h1 M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18",
        "alert": "M12 9v4 M12 17h.01 M10.3 3.9L2.4 18a2 2 0 0 0 1.7 3h15.8a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0",
        "plus": "M12 5v14 M5 12h14",
        "folder": "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
        "check": "M5 12l5 5 9-10",
        "clock": "M12 7v5l3 2 M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18",
        "route": "M6 19a2 2 0 1 0 0-4a2 2 0 1 0 0 4 M18 9a2 2 0 1 0 0-4a2 2 0 1 0 0 4 M8 17h4a4 4 0 0 0 4-4V9",
        "download": "M12 4v11 M7 10l5 5 5-5 M5 20h14",
        "user": "M12 12a4 4 0 1 0 0-8a4 4 0 1 0 0 8 M4 20a8 8 0 0 1 16 0",
        "bars": "M5 20V11 M12 20V4 M19 20v-6"
    })
    Shape {
        anchors.fill: parent
        preferredRendererType: Shape.CurveRenderer
        transform: Scale { xScale: icon.width / 24; yScale: icon.height / 24 }
        ShapePath {
            strokeColor: icon.color
            strokeWidth: icon.stroke
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            joinStyle: ShapePath.RoundJoin
            PathSvg { path: icon.paths[icon.name] || "" }
        }
    }
}
