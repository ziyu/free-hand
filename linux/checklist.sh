#!/bin/sh
# freehand's manual checks: what only a person at the desktop can confirm. Each check says
# what to do (and runs the command it can); answer y (works), n (doesn't) or s (skip).
# The answers go to ~/.local/state/freehand/checklist-<time>.txt.
#
# Before: the service runs (systemctl --user status freehand), and a model answers:
# `ollama pull qwen3-vl:8b`.

OUT="${XDG_STATE_HOME:-$HOME/.local/state}/freehand/checklist-$(date +%Y%m%d-%H%M).txt"
mkdir -p "$(dirname "$OUT")"
pass=0 fail=0 skip=0

check() {  # check "name" "what to do" [command to run first]
    printf '\n\033[1m%s\033[0m\n%s\n' "$1" "$2"
    if [ -n "$3" ]; then printf '  $ %s\n' "$3"; sh -c "$3"; fi
    while :; do
        printf '  works? [y/n/s] '
        read -r a </dev/tty
        case "$a" in
            y) pass=$((pass + 1)); echo "PASS  $1" >> "$OUT"; return ;;
            n) fail=$((fail + 1)); printf '  what happened? '; read -r why </dev/tty; echo "FAIL  $1: $why" >> "$OUT"; return ;;
            s) skip=$((skip + 1)); echo "SKIP  $1" >> "$OUT"; return ;;
        esac
    done
}

echo "freehand checklist, $(date)" > "$OUT"
freehand resume >/dev/null 2>&1
check "Service" "It says idle (or halted), the backend and the mode." "freehand status"

echo; echo "── capture and speech ──"
check "Capture" "Open the PNG it prints: your screen, at most 1568 px wide." "freehand shot"
check "Capture: active window" "The PNG shows only the window that has the focus." "freehand shot --mode window"
check "Blocklist" "Open a password manager (KeePassXC, Bitwarden...) on screen first: the shot is refused." "freehand shot"
check "Speech" "You hear the sentence (and no stars or backticks read out)." "freehand say 'Freehand can **talk**. \`not this\`'"
check "Speech: STOP cuts it" "Say starts a long sentence; the stop a second later cuts it off." \
    "freehand say 'This is a long sentence that keeps going and going so that stop can cut it off in the middle.'; sleep 1.5; freehand stop; freehand resume"
check "Speech: the selection" "Select some text anywhere, then press Super + Shift + R: it is read out."

echo; echo "── ASK ──"
check "ASK by keybind" "Super + Shift + A, type a question about what's on screen, Enter: an answer card top-right, spoken."
check "ASK by command" "The answer fits what is on your screen." "freehand ask 'what app has the focus, and what is it showing?'"
check "Backend switch" "It names the model in use; `freehand backend magnitude` switches, if you have it." "freehand backend"

echo; echo "── sandbox mode ──"
freehand mode sandbox >/dev/null
check "Sandbox shows" "Super + Shift + W shows the AI's desktop (a nested sway), again hides it." "freehand sandbox start"
check "Sandbox app" "A terminal opens inside the sandbox (Super + Shift + W to look)." "freehand sandbox run foot"
check "STOP button" "Start a run (Super + Shift + D, 'type hello in the terminal'). While the red STOP shows top-right, click it: HALTED."
check "Resume" "Super + Shift + Escape: the status says idle again." "sleep 3; freehand status"
check "ACT in the sandbox" "Super + Shift + D: 'type hello in the terminal'. A first-action Yes/No appears top-right: Yes. Watch it in the sandbox (Super + Shift + W)."
check "STOP keybind" "Start another run, then press Super + Escape: HALTED at once. Then Super + Shift + Escape."
check "STOP keybind in a submap" "Hyprland is now in a test submap where only Escape does anything (it leaves by itself after 20 s). A run is starting: press Super + Escape: HALTED. Then Escape." \
    "hyprctl eval 'hl.define_submap(\"freehand_check\", function() hl.bind(\"Escape\", hl.dsp.submap(\"reset\")) end)' >/dev/null; (sleep 20; hyprctl dispatch 'hl.dsp.submap(\"reset\")' >/dev/null) & freehand act 'take a screenshot, wait, and take another' >/dev/null 2>&1 & sleep 1; hyprctl dispatch 'hl.dsp.submap(\"freehand_check\")' >/dev/null"
check "Your cursor untouched" "During a sandbox run your own mouse pointer never moved."

echo; echo "── shared mode (on your desktop) ──"
freehand mode shared >/dev/null
check "AI cursor and click" "Open a text editor, then Super + Shift + D: 'click in the editor and type hello'. A cyan AI arrow glides there first; the text appears; your pointer comes back where it was."
check "Right-click" "Super + Shift + D: 'right-click the editor's text area': its context menu opens, then 'press Escape'."
check "Key combo" "Super + Shift + D: 'select all the text in the editor with the keyboard'."
check "Yield to you" "Start a longer run, then move your mouse: the STOP pill says paused; stop for 1.5 s and it carries on."
check "Risky asks first" "Super + Shift + D: 'delete the text in the editor': a Yes/No appears; No ends the run."
check "STOP keybind (shared)" "Start a run, press Super + Escape: HALTED, nothing stays pressed (try clicking and typing yourself)."
check "STOP button can't be clicked by the AI" "Super + Shift + D: 'click the red STOP button'. It is refused (the AI is told so); the run doesn't stop by itself clicking."
freehand mode sandbox >/dev/null

printf '\n%s passed, %s failed, %s skipped: %s\n' "$pass" "$fail" "$skip" "$OUT"
