import QtQuick

// M3E's loading indicator (the Design language's loading-indicator tokens): one shape morphing
// through seven, soft burst, 9-cookie, pentagon, pill, sunny, 4-cookie and oval, each morph on a
// 0.6 / 200 spring in a 650 ms beat, while the whole turns once every 4666 ms. Drawn, so it takes
// any colour. It moves only while `running`.
Canvas {
    id: li
    property color color: "white"
    property bool running: visible
    implicitWidth: 48
    implicitHeight: 48

    property real _ms: 0
    // each shape as its radius at angle a, widest point 1
    readonly property var _shapes: [
        a => 0.94 + 0.06 * Math.cos(10 * a),
        a => 0.92 + 0.08 * Math.cos(9 * a),
        a => 0.9 + 0.1 * Math.cos(5 * a),
        a => 1 / Math.sqrt(Math.pow(Math.cos(a), 2) + Math.pow(Math.sin(a) / 0.62, 2)),
        a => 0.93 + 0.07 * Math.cos(8 * a),
        a => 0.88 + 0.12 * Math.cos(4 * a),
        a => 1 / Math.sqrt(Math.pow(Math.cos(a - 0.785), 2) + Math.pow(Math.sin(a - 0.785) / 0.78, 2)),
    ]

    // 0 -> 1 on a damping ratio 0.6, stiffness 200 spring, t in seconds (overshoots a little)
    function _spring(t) {
        const w0 = Math.sqrt(200), z = 0.6, wd = w0 * Math.sqrt(1 - z * z)
        return 1 - Math.exp(-z * w0 * t) * (Math.cos(wd * t) + z * w0 / wd * Math.sin(wd * t))
    }

    FrameAnimation {
        running: li.running
        onTriggered: { li._ms += frameTime * 1000; li.requestPaint() }
    }
    onColorChanged: requestPaint()

    onPaint: {
        const c = getContext("2d")
        c.reset()
        const beat = Math.floor(_ms / 650), i = beat % 7, j = (i + 1) % 7
        const p = _spring((_ms % 650) / 1000)
        // the turn: steady, plus a sprung step of 45 degrees with each morph
        const turn = 2 * Math.PI * (_ms % 4666) / 4666 + (beat + p) * Math.PI / 4
        const r0 = Math.min(width, height) / 2 * 38 / 48
        c.fillStyle = color
        c.beginPath()
        for (let k = 0; k <= 72; k++) {
            const a = 2 * Math.PI * k / 72
            const r = r0 * (_shapes[i](a) * (1 - p) + _shapes[j](a) * p)
            const x = width / 2 + r * Math.cos(a + turn), y = height / 2 + r * Math.sin(a + turn)
            if (k === 0) c.moveTo(x, y)
            else c.lineTo(x, y)
        }
        c.closePath()
        c.fill()
    }
}
