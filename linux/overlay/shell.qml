// freehand's overlay: a Quickshell instance of its own, started and kept running by
// freehandd (qs -p <this folder>), so it works with whichever shell is up. M3 Expressive to the
// token (docs/design-language): sizes, corners, type, state layers, elevation and springs
// come from its token tables.
//   STOP     top-right while the AI thinks, acts or waits: an error-coloured medium extended FAB
//            holding M3E's morphing loading indicator while the AI works. A click runs
//            `freehand stop` as its own process, so it works even if the daemon is stuck.
//            Stopped, it turns into Resume with the resume shortcut as bound, for a few seconds
//            and again whenever you ask while stopped
//   step     under STOP: what the AI is doing now, in its own words
//   confirm  an M3E dialog, Cancel / Allow all (this run) / Allow once, when an action needs your OK
//   answer   a card with how the last run ended (hovering keeps it, × closes it)
//   AI cursor  shared mode: the theme's tertiary arrow with an AI chip; where it lands, a ring
//            blooms: the spot the AI is about to act on
//   prompt   an M3E search bar (`freehand prompt ask|act`, the keybinds); Tab switches Ask / Do
// Colours are the shells' own M3 roles, read from the current matugen theme (quickTheme.qml) and
// followed live. The daemon paints over the rects reported here (STOP, the step, the dialog) in
// every screenshot, hides the AI cursor while it takes one, and refuses AI clicks inside them.
import QtQuick
import QtQuick.Effects   // RectangularShadow only: MultiEffect crashes this Qt (quickshell notes)
import Quickshell
import Quickshell.Io
import Quickshell.Wayland

ShellRoot {
    id: root

    property string phase: "idle"
    property string reason: ""
    property string answer: ""
    property bool answerIsError: false
    property int answerHeld: 0          // pointers resting on the answer card: it stays
    property var confirmReq: null
    property string promptMode: ""
    property string stepText: ""        // what the AI is doing now
    property string stepKind: ""
    property int stepN: 0
    property bool cursorShown: false
    property real cursorX: 0
    property real cursorY: 0
    property int glideMs: 300
    // the running shell's mascot rides the AI's cursor: it looks and runs the way the cursor
    // glides, and lands with a squash
    property string mascotKind: ""
    property point cursorLook: Qt.point(0, 0)
    property real cursorRun: 0
    signal landed()
    property bool haltFlash: false
    property string resumeKeys: ""      // the resume shortcut as bound, from the daemon
    // "CTRL + SHIFT + Escape" as a short label: "Ctrl ⇧ Esc"
    readonly property string resumeLabel: resumeKeys.replace(/SUPER/g, "Super").replace(/CTRL/g, "Ctrl")
        .replace(/SHIFT/g, "⇧").replace(/ALT/g, "Alt").replace(/Escape/g, "Esc").replace(/ \+ /g, " ")
    readonly property bool active: phase === "thinking" || phase === "acting" || phase === "paused"
    readonly property bool working: phase === "thinking" || phase === "acting"
    readonly property string cli: Quickshell.env("FREEHAND_CLI") || "freehand"

    // ── M3E tokens (docs/design-language/src/tokens/defaults), in px ──
    readonly property int margin: 16
    readonly property int pad: 12                 // room round the surfaces for their shadows
    readonly property int fabW: 204
    readonly property int fabH: 80                 // medium extended FAB: 80 high, corners 20
    readonly property int cardW: 360
    readonly property int stepW: 304
    readonly property string font: "Google Sans Flex"
    // the type scale: [size, line height, weight, tracking]
    readonly property var type: ({
        headlineSmall: [24, 32, 400, 0], titleLarge: [22, 28, 400, 0], titleMedium: [16, 24, 500, 0.15],
        bodyLarge: [16, 24, 400, 0.5], bodyMedium: [14, 20, 400, 0.25],
        labelLarge: [14, 20, 500, 0.1], labelMedium: [12, 16, 500, 0.5], labelSmall: [11, 16, 500, 0.5]
    })
    // springs [stiffness, damping ratio]: expressive spatial fast and default, effects default
    readonly property var fast: [800, 0.6]
    readonly property var spatial: [380, 0.8]
    readonly property var effects: [1600, 1]

    // ── the theme: the shells' M3 roles (defaults: a dark M3 baseline until the file is read) ──
    // "on X" roles are named inkX: a property named on + capital letter reads as a signal
    // handler to QML, and its binding silently stays black
    property var roles: ({})
    function role(name, fallback) { return roles[name] !== undefined ? roles[name] : fallback }
    readonly property color errorC: role("error", "#ffb4ab")
    readonly property color inkErrorC: role("on_error", "#690005")
    readonly property color errorContainer: role("error_container", "#93000a")
    readonly property color inkErrorContainer: role("on_error_container", "#ffdad6")
    readonly property color surfaceHigh: role("surface_container_high", "#2a292f")
    readonly property color surfaceLowest: role("surface_container_lowest", "#0e0e13")
    readonly property color inkSurface: role("on_surface", "#e4e1e9")
    readonly property color inkSurfaceVariant: role("on_surface_variant", "#c6c5d0")
    readonly property color primary: role("primary", "#bac3ff")
    readonly property color inkPrimary: role("on_primary", "#232c61")
    readonly property color primaryContainer: role("primary_container", "#3a4379")
    readonly property color inkPrimaryContainer: role("on_primary_container", "#dee0ff")
    readonly property color secondary: role("secondary", "#c3c5dd")
    readonly property color secondaryContainer: role("secondary_container", "#434659")
    readonly property color inkSecondaryContainer: role("on_secondary_container", "#dfe1f9")
    readonly property color tertiary: role("tertiary", "#e7b9d5")
    readonly property color inkTertiary: role("on_tertiary", "#46263b")
    readonly property color tertiaryContainer: role("tertiary_container", "#5e3c52")
    readonly property color inkTertiaryContainer: role("on_tertiary_container", "#ffd8ee")
    readonly property color primaryFixed: role("primary_fixed", "#dde1ff")
    readonly property color inkPrimaryFixed: role("on_primary_fixed", "#00174b")

    FileView {
        path: Quickshell.env("HOME") + "/.config/color-schemes/current/quickTheme.qml"
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            const found = {}
            const re = /property color (\w+):\s*"(#[0-9a-fA-F]{6,8})"/g
            let m
            while ((m = re.exec(text())) !== null) found[m[1]] = m[2]
            root.roles = found
        }
    }

    // ── the daemon ──
    function send(obj) {
        if (!sock.connected) return
        sock.write(JSON.stringify(obj) + "\n")
        sock.flush()
    }

    function handle(ev) {
        if (ev.resumeKeys) resumeKeys = ev.resumeKeys
        if (ev.type === "status" || ev.type === "state") {
            const was = phase
            phase = ev.state
            reason = ev.reason || ""
            if (phase === "halted") {
                haltFlash = true
                haltTimer.restart()
                confirmReq = null
                cursorShown = false
            } else {
                haltFlash = false
            }
            if (!active) cursorShown = false  // a run over, however it ended: no AI cursor left behind
            if (active && !(was === "thinking" || was === "acting" || was === "paused")) {  // a new run
                answer = ""
                stepText = ""
                stepN = 0
            }
        } else if (ev.type === "step") {
            const words = ev.reason || ev.text || ""
            stepN += 1
            stepKind = ev.kind || ""
            stepText = words.charAt(0).toUpperCase() + words.slice(1)
        } else if (ev.type === "cursor") {
            if (ev.hide) { cursorShown = false; return }
            if (ev.mascot !== undefined) mascotKind = ev.mascot
            glideMs = ev.ms || 0
            const dx = ev.x - cursorX, dy = ev.y - cursorY, d = Math.hypot(dx, dy)
            if (cursorShown && d > 4) {  // the mascot runs the way it glides, looking there
                cursorLook = Qt.point(dx / d, dy / d)
                cursorRun = dx >= 0 ? 2 : -2
                landTimer.interval = Math.max(60, glideMs)
                landTimer.restart()
            }
            cursorX = ev.x
            cursorY = ev.y
            cursorShown = true
        } else if (ev.type === "confirm") {
            confirmReq = ev
        } else if (ev.type === "confirmed") {  // answered, or timed out (no answer is no)
            if (confirmReq && confirmReq.id === ev.id) confirmReq = null
        } else if (ev.type === "prompt") {
            promptMode = ev.mode
        } else if (ev.type === "answer" || ev.type === "error") {
            if (phase === "halted") { haltFlash = true; haltTimer.restart() }  // asked while stopped: show the way back
            answer = ev.text || ""
            answerIsError = ev.type === "error"
            answerTimer.restart()
        }
    }

    // where the AI may never click, per screen (each corner reports its own), sent as one list
    property var rectsBy: ({})
    function setRects(screen, list) {
        if (list) rectsBy[screen] = list
        else delete rectsBy[screen]
        rectsTimer.restart()
    }
    Timer {
        id: rectsTimer
        interval: 30
        onTriggered: {
            let all = []
            for (const k in root.rectsBy) all = all.concat(root.rectsBy[k])
            root.send({ cmd: "overlay", rects: all })
        }
    }

    function answerConfirm(yes, all) {
        if (!confirmReq) return
        send({ cmd: "confirm", id: confirmReq.id, yes: yes, all: all === true })
        confirmReq = null
    }

    function kindIcon(k) {
        return ({ tool: "bolt", click: "ads_click", double_click: "ads_click", right_click: "ads_click",
                  middle_click: "ads_click", move: "arrow_selector_tool", drag: "drag_pan", scroll: "swipe_vertical",
                  type: "keyboard", key: "keyboard_command_key", focus: "select_window", wait: "hourglass_top" })[k]
               || "auto_awesome"
    }

    Socket {
        id: sock
        path: (Quickshell.env("XDG_RUNTIME_DIR") || "") + "/freehand.sock"
        connected: true
        onConnectedChanged: if (connected) { root.send({ cmd: "subscribe" }); rectsTimer.restart() }
        parser: SplitParser { onRead: line => { try { root.handle(JSON.parse(line)) } catch (e) {} } }
    }
    // the daemon restarts, or isn't listening yet: try again every second
    Timer { interval: 1000; repeat: true; running: !sock.connected; onTriggered: sock.connected = true }

    Timer { id: haltTimer; interval: 8000; onTriggered: root.haltFlash = false }
    Timer { id: landTimer; onTriggered: { root.cursorRun = 0; root.landed() } }
    Timer { id: answerTimer; interval: 15000; onTriggered: if (root.answerHeld > 0) restart(); else root.answer = "" }

    // ── the pieces ──
    // text on the M3E type scale, the font's optical size and weight axes set to match
    // (as the Settings app's Txt does)
    component Txt: Text {
        property string role: "bodyMedium"
        property int weight: root.type[role][2]
        font.family: root.font
        font.pixelSize: root.type[role][0]
        font.letterSpacing: root.type[role][3]
        font.weight: weight
        font.variableAxes: ({ "opsz": root.type[role][0], "wght": weight })
        lineHeightMode: Text.FixedHeight
        lineHeight: root.type[role][1]
    }
    // a surface lifted off the screen: M3 elevation as a soft shadow under it
    component Surface: Rectangle {
        property int level: 3
        RectangularShadow {
            z: -1
            anchors.fill: parent
            radius: parent.radius
            offset.y: parent.level
            blur: 4 * parent.level
            color: Qt.rgba(0, 0, 0, 0.3)
        }
    }
    // a card or dialog unfolding out of where it hangs: its size on the spatial spring, its fade
    // on the effects one
    component Unfold: Item {
        id: unfold
        property bool open: false
        transformOrigin: Item.TopRight
        scale: grow.value
        opacity: fade.value
        visible: fade.value > 0.01
        SpringValue {
            id: grow
            to: unfold.open ? 1 : 0.8
            stiffness: root.spatial[0]
            dampingRatio: root.spatial[1]
            epsilon: 0.001
            Component.onCompleted: snap(to)
        }
        SpringValue {
            id: fade
            to: unfold.open ? 1 : 0
            stiffness: root.effects[0]
            dampingRatio: root.effects[1]
            epsilon: 0.001
            Component.onCompleted: snap(to)
        }
    }
    // an M3E button, small (40 high): round at rest, its corners square up while pressed
    component Button: Rectangle {
        id: btn
        property string label
        property bool filled: true
        property color tint: root.primary     // filled: its container; text button: its label
        property color ink: root.inkPrimary
        readonly property color content: filled ? ink : tint
        signal clicked
        implicitWidth: Math.max(64, btnLabel.implicitWidth + (filled ? 32 : 24))
        implicitHeight: 40
        radius: btnShape.value
        color: filled ? tint : "transparent"
        SpringValue {
            id: btnShape
            to: btnArea.pressed ? 8 : 20
            stiffness: root.fast[0]
            dampingRatio: root.fast[1]
            Component.onCompleted: snap(to)
        }
        Rectangle {  // state layer
            anchors.fill: parent
            radius: parent.radius
            color: btn.content
            opacity: btnArea.pressed ? 0.1 : btnArea.containsMouse ? 0.08 : 0
        }
        Txt { id: btnLabel; anchors.centerIn: parent; role: "labelLarge"; text: btn.label; color: btn.content }
        MouseArea { id: btnArea; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: btn.clicked() }
    }
    // an M3E standard icon button (40, its 24 icon)
    component IconButton: Rectangle {
        id: ibtn
        property string icon
        property color ink: root.inkSurfaceVariant
        signal clicked
        width: 40
        height: 40
        radius: 20
        color: Qt.rgba(ink.r, ink.g, ink.b, ibtnArea.pressed ? 0.1 : ibtnArea.containsMouse ? 0.08 : 0)
        Symbol { anchors.centerIn: parent; name: ibtn.icon; color: ibtn.ink }
        MouseArea { id: ibtnArea; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: ibtn.clicked() }
    }

    // ── STOP, the step, the dialog, the answer: top-right of each screen, out of one spot ──
    Variants {
        model: Quickshell.screens

        PanelWindow {
            id: corner
            required property var modelData
            property string key: modelData.name
            screen: modelData
            readonly property bool shown: root.active || root.haltFlash || root.confirmReq !== null || root.answer !== ""
            visible: shown || fab.visible || stepCard.visible || confirmCard.visible || answerCard.visible
            anchors { top: true; right: true }
            margins { top: root.margin - root.pad; right: root.margin - root.pad }
            implicitWidth: root.cardW + 2 * root.pad
            implicitHeight: Math.max(1, column.implicitHeight + 2 * root.pad + 8)
            color: "transparent"
            exclusionMode: ExclusionMode.Ignore
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.namespace: "freehand-stop"
            mask: Region { item: column }

            // this screen's no-go areas, in layout pixels: STOP always (it may be about to show),
            // the step and the dialog while they show
            function report() {
                const s = modelData
                const out = [[s.x + s.width - root.margin - root.fabW, s.y + root.margin, root.fabW, root.fabH]]
                for (const it of [stepCard, confirmCard])
                    if (it.visible) out.push([s.x + s.width - root.margin - it.width, s.y + root.margin + it.y, it.width, it.height])
                root.setRects(key, out)
            }
            Component.onCompleted: report()
            Component.onDestruction: root.setRects(key, null)

            Column {
                id: column
                anchors { right: parent.right; top: parent.top; margins: root.pad }
                spacing: 8

                // STOP (Resume once stopped): a medium extended FAB
                Item {
                    id: fab
                    anchors.right: parent.right
                    width: root.fabW
                    height: root.fabH
                    readonly property bool live: root.active || root.haltFlash
                    visible: pop.value > 0.02
                    transformOrigin: Item.TopRight
                    scale: pop.value
                    // springs in from the corner (a little past, then back), never pops
                    SpringValue {
                        id: pop
                        to: !fab.live ? 0 : fabArea.pressed ? 0.95 : 1
                        stiffness: root.fast[0]
                        dampingRatio: root.fast[1]
                        epsilon: 0.001
                        Component.onCompleted: snap(to)
                    }
                    // M3E: the shape answers the press, corners 20 squaring up to 12
                    SpringValue {
                        id: fabCorners
                        to: fabArea.pressed ? 12 : 20
                        stiffness: root.fast[0]
                        dampingRatio: root.fast[1]
                        Component.onCompleted: snap(to)
                    }

                    Surface {
                        id: fabFace
                        anchors.fill: parent
                        radius: fabCorners.value
                        color: root.active ? root.errorC : root.primaryContainer
                        Behavior on color { ColorAnimation { duration: 150; easing.type: Easing.OutCubic } }
                        readonly property color ink: root.active ? root.inkErrorC : root.inkPrimaryContainer

                        Rectangle {  // state layer
                            anchors.fill: parent
                            radius: parent.radius
                            color: fabFace.ink
                            opacity: fabArea.pressed ? 0.1 : fabArea.containsMouse ? 0.08 : 0
                        }
                        Row {
                            anchors { left: parent.left; leftMargin: 22; verticalCenter: parent.verticalCenter }
                            spacing: 12
                            Item {  // M3E's loading indicator while it works; a hand while you have it
                                width: 36
                                height: 36
                                anchors.verticalCenter: parent.verticalCenter
                                LoadingIndicator { anchors.fill: parent; visible: root.working; color: fabFace.ink }
                                Symbol {
                                    anchors.centerIn: parent
                                    visible: !root.working
                                    size: 28
                                    filled: true
                                    name: root.phase === "paused" ? "back_hand" : "play_arrow"
                                    color: fabFace.ink
                                }
                            }
                            Column {
                                anchors.verticalCenter: parent.verticalCenter
                                Txt {
                                    role: "titleLarge"
                                    text: root.active ? "STOP" : "Resume"
                                    weight: 700
                                    font.letterSpacing: root.active ? 1.2 : 0
                                    color: fabFace.ink
                                }
                                Txt {
                                    role: "labelMedium"
                                    width: root.fabW - 22 - 36 - 12 - 18
                                    elide: Text.ElideRight
                                    text: root.phase === "paused" ? "you have it" : root.active ? root.phase
                                        : root.resumeLabel || "stopped"
                                    color: fabFace.ink
                                    opacity: 0.85
                                }
                            }
                        }
                    }
                    MouseArea {
                        id: fabArea
                        anchors.fill: parent
                        hoverEnabled: true
                        enabled: fab.live && (root.active || root.phase === "halted")
                        cursorShape: Qt.PointingHandCursor
                        // its own process either way, so it works even if the daemon is stuck
                        onClicked: Quickshell.execDetached([root.cli, root.active ? "stop" : "resume"])
                    }
                }

                // what the AI is doing now, in its own words
                Unfold {
                    id: stepCard
                    anchors.right: parent.right
                    open: root.active && root.stepText !== ""
                    width: root.stepW
                    height: stepCol.implicitHeight + 24
                    onVisibleChanged: corner.report()
                    onYChanged: corner.report()
                    onHeightChanged: corner.report()
                    AiGlow { id: stepGlow; anchors.fill: parent; radius: 16; reach: root.pad - 2; thinking: root.working; theme: [root.primary, root.tertiary, root.secondary] }
                    Surface {
                        anchors.fill: parent
                        radius: 16
                        color: root.surfaceHigh
                        AiGlow { of: stepGlow; strength: 0.4; anchors.fill: parent; radius: 16 }
                        Symbol { x: 16; y: 14; size: 20; name: root.kindIcon(root.stepKind); color: root.primary }
                        Column {
                            id: stepCol
                            x: 48
                            y: 12
                            width: parent.width - 48 - 16
                            Txt { role: "labelMedium"; text: "Step " + root.stepN; color: root.inkSurfaceVariant }
                            Txt {
                                role: "bodyMedium"
                                width: parent.width
                                text: root.stepText
                                color: root.inkSurface
                                wrapMode: Text.Wrap
                                maximumLineCount: 2
                                elide: Text.ElideRight
                            }
                        }
                    }
                }

                // the dialog when an action needs your OK
                Unfold {
                    id: confirmCard
                    anchors.right: parent.right
                    open: root.confirmReq !== null
                    width: root.cardW
                    height: dialog.implicitHeight + 48
                    onVisibleChanged: corner.report()
                    onYChanged: corner.report()
                    onHeightChanged: corner.report()
                    Surface {
                        anchors.fill: parent
                        radius: 28
                        color: root.surfaceHigh
                        Column {
                            id: dialog
                            // the text about to be written to a file, all of it, to read before you say yes
                            readonly property string body: root.confirmReq && root.confirmReq.body || ""
                            x: 24
                            y: 24
                            width: parent.width - 48
                            spacing: 16
                            Symbol { anchors.horizontalCenter: parent.horizontalCenter; name: "gpp_maybe"; color: root.secondary }
                            Txt {
                                role: "headlineSmall"
                                width: parent.width
                                horizontalAlignment: Text.AlignHCenter
                                text: dialog.body ? "Save this text?" : "Allow this step?"
                                color: root.inkSurface
                            }
                            Txt {
                                role: "bodyMedium"
                                width: parent.width
                                text: root.confirmReq ? root.confirmReq.question : ""
                                color: root.inkSurfaceVariant
                                wrapMode: Text.Wrap
                                maximumLineCount: 6
                                elide: Text.ElideRight
                            }
                            Rectangle {
                                visible: dialog.body !== ""
                                width: parent.width
                                height: Math.min(320, bodyText.implicitHeight + 24)
                                radius: 12
                                color: root.surfaceLowest
                                Flickable {
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    contentHeight: bodyText.implicitHeight
                                    clip: true
                                    boundsBehavior: Flickable.StopAtBounds
                                    Txt {
                                        id: bodyText
                                        role: "bodyMedium"
                                        width: parent.width
                                        text: dialog.body
                                        textFormat: Text.PlainText   // words from the screen: never markup
                                        color: root.inkSurface
                                        wrapMode: Text.Wrap
                                    }
                                }
                            }
                            Row {
                                anchors.right: parent.right
                                spacing: 8
                                topPadding: 8      // supporting text to actions: 24
                                Button { filled: false; label: "Cancel"; onClicked: root.answerConfirm(false) }
                                Button { filled: false; label: "Allow all"; onClicked: root.answerConfirm(true, true) }  // the rest of this run
                                Button { label: dialog.body ? "Save" : "Allow once"; onClicked: root.answerConfirm(true) }
                            }
                        }
                    }
                }

                // how the run ended
                Unfold {
                    id: answerCard
                    anchors.right: parent.right
                    open: root.answer !== "" && !root.active
                    width: root.cardW
                    height: Math.max(56, answerText.implicitHeight + 32)
                    HoverHandler { onHoveredChanged: root.answerHeld += hovered ? 1 : -1 }
                    Surface {
                        anchors.fill: parent
                        radius: 12
                        color: root.answerIsError ? root.errorContainer : root.surfaceHigh
                        Symbol {
                            x: 16
                            y: 16
                            filled: true
                            name: root.answerIsError ? "error" : "check_circle"
                            color: root.answerIsError ? root.inkErrorContainer : root.primary
                        }
                        Txt {
                            id: answerText
                            x: 52
                            y: 18
                            width: parent.width - 52 - 48
                            role: "bodyMedium"
                            text: root.answer
                            color: root.answerIsError ? root.inkErrorContainer : root.inkSurface
                            wrapMode: Text.Wrap
                            maximumLineCount: 18  // the answer, then what it did step by step
                            elide: Text.ElideRight
                        }
                        IconButton {
                            anchors { top: parent.top; right: parent.right; margins: 4 }
                            icon: "close"
                            ink: root.answerIsError ? root.inkErrorContainer : root.inkSurfaceVariant
                            onClicked: root.answer = ""
                        }
                    }
                }
            }
        }
    }

    // ── the AI's own cursor (shared mode): click-through, over everything ──
    Variants {
        model: Quickshell.screens

        PanelWindow {
            id: cursorWin
            required property var modelData
            screen: modelData
            visible: root.cursorShown
            anchors { top: true; bottom: true; left: true; right: true }
            color: "transparent"
            exclusionMode: ExclusionMode.Ignore
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.namespace: "freehand-cursor"
            mask: Region {}

            Item {
                id: aiCursor
                // the arrow's tip is at (2, 2)
                x: root.cursorX - cursorWin.modelData.x - 2
                y: root.cursorY - cursorWin.modelData.y - 2
                // the daemon waits glideMs before it acts here: a fixed time, not a spring
                Behavior on x { NumberAnimation { duration: root.glideMs; easing.type: Easing.OutBack; easing.overshoot: 0.6 } }
                Behavior on y { NumberAnimation { duration: root.glideMs; easing.type: Easing.OutBack; easing.overshoot: 0.6 } }
                onXChanged: landing.restart()

                // where it lands, a ring blooms: the spot the AI is about to act on
                Rectangle {
                    id: ring
                    x: 2 - width / 2
                    y: 2 - height / 2
                    width: 44
                    height: 44
                    radius: 22
                    color: "transparent"
                    border.width: 2
                    border.color: root.tertiary
                    scale: 0
                    opacity: 0
                }
                SequentialAnimation {
                    id: landing
                    PauseAnimation { duration: Math.max(0, root.glideMs - 60) }
                    ParallelAnimation {
                        NumberAnimation { target: ring; property: "scale"; from: 0.3; to: 1; duration: 420; easing.type: Easing.OutCubic }
                        NumberAnimation { target: ring; property: "opacity"; from: 0.9; to: 0; duration: 420; easing.type: Easing.InCubic }
                    }
                }

                Canvas {
                    id: arrow
                    width: 28
                    height: 34
                    property color fill: root.tertiary
                    property color edge: root.inkTertiary
                    onFillChanged: requestPaint()
                    onPaint: {
                        const c = getContext("2d")
                        c.reset()
                        c.beginPath()
                        c.moveTo(2, 2); c.lineTo(2, 27); c.lineTo(8.5, 21); c.lineTo(13, 31)
                        c.lineTo(18, 29); c.lineTo(13.5, 19); c.lineTo(23, 19); c.closePath()
                        c.lineJoin = "round"
                        c.fillStyle = fill
                        c.fill()
                        c.lineWidth = 2
                        c.strokeStyle = edge
                        c.stroke()
                    }
                }
                // the running shell's mascot (shared/Mascot.qml in the dotfiles, loaded as it is
                // there); the AI tag when it can't be had
                Loader {
                    id: buddy
                    x: 16
                    y: 18
                    width: 38
                    height: 38
                    readonly property string kind: root.mascotKind
                    readonly property string dots: Quickshell.env("FREEHAND_DOTFILES") || ""
                    onKindChanged: load()
                    Component.onCompleted: load()
                    function load() {
                        if (!dots || !["dial-e", "puffy", "droplet"].includes(kind)) { setSource(""); return }
                        setSource("file://" + dots + "/shared/Mascot.qml", {
                            kind: kind, body: root.primaryContainer, ink: root.inkPrimaryContainer,
                            eyeWhite: root.primaryFixed, pupil: root.inkPrimaryFixed, accent: root.primary })
                    }
                    onLoaded: {  // the theme and the glide, live from here on
                        item.body = Qt.binding(() => root.primaryContainer)
                        item.ink = Qt.binding(() => root.inkPrimaryContainer)
                        item.eyeWhite = Qt.binding(() => root.primaryFixed)
                        item.pupil = Qt.binding(() => root.inkPrimaryFixed)
                        item.accent = Qt.binding(() => root.primary)
                        item.look = Qt.binding(() => root.cursorLook)
                        item.run = Qt.binding(() => root.cursorRun)
                    }
                    Connections {
                        target: root
                        function onLanded() { if (buddy.item) buddy.item.react("land") }
                    }
                }
                Rectangle {
                    x: 20
                    y: 24
                    visible: buddy.status !== Loader.Ready
                    width: aiLabel.implicitWidth + 14
                    height: 20
                    radius: 10
                    color: root.tertiaryContainer
                    Txt { id: aiLabel; anchors.centerIn: parent; role: "labelSmall"; weight: 900; text: "AI"; color: root.inkTertiaryContainer }
                }
            }
        }
    }

    // ── the prompt the keybinds open: an M3E search bar ──
    function submit() {
        const words = promptInput.text.trim()
        if (words) Quickshell.execDetached([root.cli, root.promptMode, words])
        closePrompt()
    }
    function closePrompt() {
        promptInput.text = ""
        root.promptMode = ""
    }
    function switchMode() { root.promptMode = root.promptMode === "act" ? "ask" : "act" }

    PanelWindow {
        id: promptWin
        readonly property bool open: root.promptMode !== ""
        visible: open || bar.visible
        anchors.top: true
        margins.top: 120 - root.pad
        implicitWidth: 640 + 2 * root.pad
        implicitHeight: 56 + 2 * root.pad + 8
        color: "transparent"
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.namespace: "freehand-prompt"
        WlrLayershell.keyboardFocus: open ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
        onOpenChanged: if (open) promptInput.forceActiveFocus()

        Unfold {
            id: bar
            readonly property bool act: root.promptMode === "act"
            open: promptWin.open
            transformOrigin: Item.Top
            x: root.pad
            y: root.pad
            width: 640
            height: 56
            AiGlow { id: promptGlow; anchors.fill: parent; radius: 28; reach: root.pad - 2; theme: [root.primary, root.tertiary, root.secondary] }
            onOpenChanged: if (open) promptGlow.greet()
            Surface {
                anchors.fill: parent
                radius: 28
                color: root.surfaceHigh
                AiGlow { of: promptGlow; anchors.fill: parent; radius: 28 }

                // the mode, Ask or Do: a tonal toggle (click it, or Tab)
                Rectangle {
                    id: chip
                    anchors { left: parent.left; leftMargin: 8; verticalCenter: parent.verticalCenter }
                    width: chipRow.implicitWidth + 28
                    height: 40
                    radius: 20
                    color: bar.act ? root.tertiaryContainer : root.secondaryContainer
                    Behavior on color { ColorAnimation { duration: 150; easing.type: Easing.OutCubic } }
                    readonly property color ink: bar.act ? root.inkTertiaryContainer : root.inkSecondaryContainer
                    Rectangle {  // state layer
                        anchors.fill: parent
                        radius: parent.radius
                        color: chip.ink
                        opacity: chipArea.pressed ? 0.1 : chipArea.containsMouse ? 0.08 : 0
                    }
                    Row {
                        id: chipRow
                        anchors.centerIn: parent
                        spacing: 8
                        Symbol { anchors.verticalCenter: parent.verticalCenter; size: 20; filled: true; name: bar.act ? "touch_app" : "visibility"; color: chip.ink }
                        Txt { anchors.verticalCenter: parent.verticalCenter; role: "labelLarge"; text: bar.act ? "Do" : "Ask"; color: chip.ink }
                    }
                    MouseArea {
                        id: chipArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: { root.switchMode(); promptInput.forceActiveFocus() }
                    }
                }
                TextInput {
                    id: promptInput
                    anchors { left: chip.right; leftMargin: 16; right: sendButton.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
                    color: root.inkSurface
                    selectionColor: root.primary
                    selectedTextColor: root.inkPrimary
                    font.family: root.font
                    font.pixelSize: 16
                    font.letterSpacing: 0.5
                    clip: true
                    onAccepted: root.submit()
                    Keys.onEscapePressed: root.closePrompt()
                    Keys.onTabPressed: root.switchMode()
                    Keys.onBacktabPressed: root.switchMode()
                    Txt {
                        anchors.verticalCenter: parent.verticalCenter
                        visible: !promptInput.text
                        role: "bodyLarge"
                        text: bar.act ? "What should the AI do?" : "Ask about what's on screen"
                        color: root.inkSurfaceVariant
                    }
                    Txt {
                        anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                        visible: !promptInput.text
                        role: "labelMedium"
                        text: "Tab: " + (bar.act ? "Ask" : "Do")
                        color: root.inkSurfaceVariant
                        opacity: 0.8
                    }
                }
                // send: a filled icon button once there is something to send
                Rectangle {
                    id: sendButton
                    anchors { right: parent.right; rightMargin: 8; verticalCenter: parent.verticalCenter }
                    readonly property bool ready: promptInput.text.trim() !== ""
                    width: 40
                    height: 40
                    radius: 20
                    color: ready ? (bar.act ? root.tertiary : root.primary) : "transparent"
                    Behavior on color { ColorAnimation { duration: 150; easing.type: Easing.OutCubic } }
                    readonly property color ink: ready ? (bar.act ? root.inkTertiary : root.inkPrimary) : root.inkSurfaceVariant
                    Rectangle {  // state layer
                        anchors.fill: parent
                        radius: 20
                        color: sendButton.ink
                        opacity: sendArea.pressed ? 0.1 : sendArea.containsMouse ? 0.08 : 0
                    }
                    Symbol { anchors.centerIn: parent; name: "arrow_upward"; color: sendButton.ink }
                    MouseArea {
                        id: sendArea
                        anchors.fill: parent
                        enabled: sendButton.ready
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.submit()
                    }
                }
            }
        }
    }
}
