import QtQuick

// The light round whatever the AI is working in, after Google's way with Gemini: colour means the
// AI, moving means it's thinking, and every move starts and ends somewhere. A light with a sharp
// front edge runs round the box while `thinking`; when the answer is there it finishes its lap,
// lights the whole rim once and goes out. Nothing glows while the AI does nothing.
// (Google's rules, and what each became here: docs/ai-glow.md)
//
//   AiGlow { anchors.fill: box; z: -1; radius: box.radius; thinking: asker.running
//            theme: [Colors.primary, Colors.tertiary, Colors.secondary] }
//
// And inside the box, the first thing in it so its words stay on top, dots flowing in the same light's
// colours over part of it:
//
//   AiGlow { of: theGlowAround; anchors.fill: parent; radius: box.radius }
//
// The light round it draws only outside the box. Settings → All shells → AI glow picks the
// theme's Material roles, Google's four colours, or none. Reduce motion: it all lights and fades
// in place.
Item {
    id: glow

    property bool thinking: false
    property real radius: 28
    property real reach: 26                // how far the light gets, px
    property real line: 2
    property var theme: []                 // the theme's three accents, for "theme"
    property string look: Shared.aiGlow    // "theme", "google", "off"
    property bool still: Shared.reduceMotion

    // the glow this one is the inside of (it follows that one's light), or null: the light round a box
    property var of: null
    property real strength: 1              // the dots': less in a card full of words
    readonly property var from: of ?? glow

    readonly property var colours: look === "theme" && theme.length === 3 ? theme.concat([theme[1]])
        : ["#4285f4", "#ea4335", "#fbbc04", "#34a853"]
    readonly property bool on: look !== "off"

    // one lap with nothing asked yet: the AI is listening (a bar opening)
    function greet() { if (on && !thinking) { head = 0; finish.restart() } }

    property real head: 0
    property real lit: 0
    property real shown: 0
    visible: from.on && from.shown > 0.004

    onThinkingChanged: {
        if (!on) return
        if (thinking) { finish.stop(); if (shown < 0.01) { head = 0; lit = 0 } start.restart() }
        else { start.stop(); finish.restart() }
    }
    Component.onCompleted: if (thinking && on) start.restart()
    onOnChanged: if (!on) { start.stop(); finish.stop(); shown = 0 }

    ParallelAnimation {
        id: start
        NumberAnimation { target: glow; property: "shown"; to: 1; duration: 200 }
        NumberAnimation { target: glow; property: "lit"; to: glow.still ? 0.8 : 0.12; duration: 300 }
        NumberAnimation { target: glow; property: "head"; from: glow.head % 1; to: glow.still ? glow.head % 1 : glow.head % 1 + 1; duration: 2100; easing.type: Easing.InOutQuad; loops: glow.still ? 1 : Animation.Infinite }
    }
    SequentialAnimation {
        id: finish
        ParallelAnimation {
            NumberAnimation { target: glow; property: "shown"; to: 1; duration: 150 }
            NumberAnimation { target: glow; property: "head"; to: glow.still ? glow.head : Math.ceil(glow.head + 0.35); duration: glow.still ? 0 : 900; easing.type: Easing.OutCubic }
            NumberAnimation { target: glow; property: "lit"; to: 0.9; duration: 700; easing.type: Easing.InOutQuad }
        }
        NumberAnimation { target: glow; property: "shown"; to: 0; duration: 700; easing.type: Easing.InOutQuad }
        ScriptAction { script: { glow.head = 0; glow.lit = 0 } }
    }

    ShaderEffect {
        x: -pad
        y: -pad
        width: glow.width + 2 * pad
        height: glow.height + 2 * pad
        opacity: glow.from.shown
        blending: true
        property real pad: glow.of ? 0 : glow.reach + glow.line
        property real inside: glow.of ? glow.strength : 0
        property real flow: 1.7        // (where it stands still, with Reduce motion)
        NumberAnimation on flow { from: 0; to: 3600; duration: 3600000; loops: Animation.Infinite; running: !!glow.of && glow.visible && !glow.from.still }
        property real head: glow.from.head
        property real lit: glow.from.lit
        property real radius: glow.radius
        property real line: glow.line
        property real reach: glow.reach
        property size size: Qt.size(width, height)
        property color c0: glow.from.colours[0]
        property color c1: glow.from.colours[1]
        property color c2: glow.from.colours[2]
        property color c3: glow.from.colours[3]
        fragmentShader: Qt.resolvedUrl("shaders/aiglow.frag.qsb")
        onStatusChanged: if (status === ShaderEffect.Error) console.warn("AiGlow:", log)
    }
}
