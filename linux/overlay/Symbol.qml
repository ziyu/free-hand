import QtQuick
import QtQuick.Shapes

// A Material Symbols icon drawn as one vector shape: the Settings app's Icon (shared/settings),
// which draws them the way Dial-E's SymbolIcon does (quickshell/primitive): the font's outline filled with the winding rule, so a filled glyph's
// overlapping parts fill as one solid shape (drawn as text, they left gaps), multisampled at
// twice its size so it stays crisp. `filled` fills it in on the fast effects spring (the font's
// FILL axis), the way M3E's navigation icons do.
Item {
    id: root
    property string name
    property real size: 24
    property bool filled: false
    property color color: "white"
    property real fill: filled ? 1 : 0
    Behavior on fill { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }

    implicitWidth: size
    implicitHeight: size

    FontMetrics { id: fm; font: glyph.font }
    // the same outline, never drawn, only measured (measuring the drawn one would loop)
    Shape {
        visible: false
        ShapePath { PathText { id: measure; text: root.name; font: glyph.font } }
    }
    Item {
        anchors.fill: parent
        visible: root.name !== ""
        layer.enabled: true
        layer.samples: 4
        layer.smooth: true
        layer.textureSize: Qt.size(Math.ceil(width * 2), Math.ceil(height * 2))
        Shape {
            anchors.fill: parent
            preferredRendererType: Shape.GeometryRenderer
            ShapePath {
                fillColor: root.color
                strokeColor: "transparent"
                // the outline's parts overlap: winding fills them as one
                fillRule: ShapePath.WindingFill
                PathText {
                    id: glyph
                    text: root.name
                    font.family: "Material Symbols Rounded"
                    font.pixelSize: root.size
                    font.variableAxes: ({ "FILL": root.fill, "wght": 400, "GRAD": 0, "opsz": Math.max(20, Math.min(48, root.size)) })
                    x: (root.width - fm.advanceWidth(root.name)) / 2
                    y: (root.height - measure.height) / 2
                }
            }
        }
    }
}
