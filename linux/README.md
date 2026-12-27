# Free Hand on Linux

For **Hyprland** (0.57+, Lua config). It joins [Free Hand](../README.md)'s way of using apps by
their own controls with a part that sees the screen, has its own cursor, and has a STOP
the AI can't get around. The command, the service, its
settings and its folders are all called `freehand`.

An AI that can **see** your screen (ASK: "what do I do here?"), **act** on it (ACT: clicks, keys,
typing), **speak** its answers, acts with **its own cursor**, and stops the instant you say so.

Everything runs on this computer: no cloud model, no API key, no account. An address that isn't this
computer's is refused. Acting asks you first.

## Keys

| Key | What |
|---|---|
| **Super + Escape** | **STOP**: works whatever has the focus, in every submap, and while locked |
| Super + Shift + Escape | resume after a stop (or click Resume, top-right) |
| Super + Shift + A | ask about the screen |
| Super + Shift + D | say what to do on it; it asks before acting |
| Super + Shift + R | read the selected text aloud |
| Super + Shift + W | show / hide the AI's own desktop (the sandbox) |

They are in `hyprland.lua` here: require it from your own. Free Hand won't act without the STOP bind. Hyprland runs binds only for real keyboards, so the AI can't press
any of them.

## Setup

1. In your NixOS flake:
   ```nix
   inputs.free-hand.url = "github:ziyu/free-hand";
   # in modules:
   inputs.free-hand.nixosModules.default
   { services.freehand = { enable = true; user = "you"; }; }
   ```
   then rebuild. The user service starts with the graphical
   session (`systemctl --user status freehand`).
2. A model:
   - **local** (the default; nothing leaves this computer): `ollama pull qwen3-vl:8b` (about 6 GB).
   - **Magnitude**, for models bigger than the graphics card: a
     [Magnitude](https://docs.magnitude.dev) server on this computer with a model that takes images.
     The first such model is used unless `magnitudeModel` names one.
3. Switch between them with `freehand backend local|magnitude`.
4. Run `checklist.sh` once: it walks through every check only a person can make.

Options (`services.freehand.*`): `mode` (shared | sandbox, where it starts; `freehand mode`
switches), `backend`, `localModel`, `localUrl` (any OpenAI-compatible endpoint on this
computer), `magnitudeModel`, `controls` (use apps by their controls), `voice` (a piper .onnx; null for silence), `confirm` (always | risky |
never), `blocklist`, `stopOnUserInput`, `stopOnClientDisconnect`, `keepRuns`, `dotfiles`, `user`.

## Commands

```
freehand ask "what do I do here?" [--mode window|region]
freehand act "type hello in the terminal"
freehand stop | resume | status
freehand controls                     what the focused window offers by name
freehand backend [local|magnitude]       freehand mode [sandbox|shared]
freehand say "text" | --selection     freehand shot [--mode window|region]
freehand sandbox start|stop|show|run CMD...|shot
```

## Exact commands and controls (from Free Hand)

Apps tell screen readers what they hold: "Save, a button", "Name, a field". Free Hand reads the same
from Linux's accessibility bus (AT-SPI) and uses it in two ways:

- **An exact command needs no model.** `click Save`, `type "hello"`, `search for Adele`, `press enter`
  and `scroll down` (and their Chinese forms) are done at once when the focused window has exactly
  one control they can mean. Anything unclear, or more than one thing at a time, goes to the model.
- **The model gets the controls by number** next to the screenshot, and can press or fill one
  instead of clicking where it looks to be.

Right before each use the control is read again: if it changed, went or is greyed out, nothing is
pressed. A filled field is read back. An exact command is done once, and says so when nothing on
the screen changed. Fields marked as passwords are never read, listed or filled, and nor is any
control whose name has "password" in it. Buttons that say delete, send, pay, install, allow, sign
in and the like ask first.

GTK 4 and Qt 6 apps work. Apps built on Chromium (Electron ones too: VSCodium, most chat apps) offer
theirs only when started with `--force-renderer-accessibility`; tried in Chromium itself. Firefox
should once asked, which the service does when it starts; not tested. Terminals and
most games offer nothing: the screenshot is used there. `freehand controls` shows what it finds.

Not carried over from the Mac: the Laya model and Apple Vision (they run on a Mac only; the vision
model does both jobs here), and the app's own window (the overlay's prompt is used).

## Taking text from one app to a file

"Copy my notes from WhatsApp to todo.txt" is three steps for the model, and it never holds the text
itself:

- **read** copies the text it names from the focused window and keeps it, whole. The picture is cut
  from the screen's own resolution; where the app gives its words (see above), the spelling comes
  from there. It scrolls and reads again for more, and lines it already has are kept once.
- **save** adds everything to the end of a file, **after showing you the text and the file**. It asks
  even with `confirm` on never, unless you chose "Allow all" in this run.

It only ever adds, and only to notes (.txt .md .org .rst .csv) that are visible in your home folder.
The file as it was goes to `~/.local/state/freehand/backups`. The original is never deleted. Text
that was read but not saved is given with the answer.

Limits: only text that shows can be read, so a long chat takes a scroll and a read per screen, up to
`maxSteps` (30). How exact it is without the app's own words depends on the model: read it before you
press Save. If the file is open in an editor with unsaved changes, save those first.

## STOP

Three ways in, each independent of the others:

- **Super + Escape**, a Hyprland bind (focus, submaps and the lock don't matter).
- **The red STOP button**, top-right while the AI thinks, acts or waits. A click runs
  `freehand stop` as its own process.
- **`freehand stop` doesn't trust the daemon**: the socket (an answer within 150 ms), then
  SIGUSR1 (handled outside the daemon's event loop), then `systemctl --user kill --signal=KILL`
  of the whole service (sandbox, overlay and speech with it) and a restart.

Every way: the model's request is cancelled, every held button and key is let go, speech stops,
the AI cursor goes, and the daemon is **halted** until you resume (a restarted daemon comes back
halted). Tested: a running loop halts within 200 ms with nothing held.

The AI can't get around it. It never sees the STOP button (that area is painted over in every
screenshot) and any click on or near it is refused. Its keys don't trigger Hyprland binds. Before
every action the STOP button and the STOP shortcut must both still exist, or the run stops. The
overlay going away during a run is a STOP too.

## How ACT works: one loop

The same loop for every task and both models; a typing test is just a hard case of it.

- **Look**: one frame of the focused monitor (`actPixels`, 1366x768), with the focused window and
  where it is, and what changed since the last look ("only x 40–60%, y 40–50% of the screen
  changed; the rest is as it was", or "nothing changed"). Errors and refusals come back as
  ordinary notes.
- **Plan**: the model answers with up to 6 actions, done in order without a look in between, and
  one line on what it expects to see next. `type` takes any length.
- **Act**: before each action, STOP and the lock screen are checked, the point must be on the
  screenshot and off the STOP button, and risky actions wait for your yes. A failure ends the
  batch. A long text typed last keeps going while the next frame is taken and the model plans, so
  there's no dead time.
- **Settle**: quick small grey glances every 80 ms until the screen has changed and held still
  for 0.2 s, or stayed the same for 0.6 s; never more than `settleMs`. Never a fixed sleep.
- **Zoom** (local model): `zoom` makes the next look only that area, at the screen's own
  resolution enlarged up to 3x; its x and y map back.
- **Memory**: no old images. The local model reads its last 6 steps as text, plus what it has
  typed so far.
- **Ends**: `done` counts only on its own, after a look. Right after a failed step it is sent back
  once. Four failed steps in a row, the same plan three times with nothing changing, `maxSteps` or
  `timeoutS` end the run with a summary of what it did, spoken if a voice is set.

Measured with `qwen3-vl:8b` on an RTX 3080 Ti: a step takes 1.7–1.8 s (0.9 s to read the
frame, 0.6–0.7 s to write the plan); after a failed step it may think first (5 s). A frame takes
25 ms to capture (grim's PPM; its PNG took 390). Ollama makes any image at least ~1034 tokens, so
a smaller frame, or a small one plus a crop, saves nothing: one frame of 1366x768 is the cheapest.

## Sandbox mode: the AI's own desktop

A nested sway in a window on Hyprland's special workspace `freehand` (Super + Shift + W). It has
its own seat, cursor and keyboard focus; the AI's input goes to its socket only, and your mouse
and keyboard are never touched (checked: your cursor never moves during a sandbox run). Its apps
get a home of their own (`~/.local/state/freehand/sandbox-home`, kept, so a login inside
stays) and a private D-Bus session.

Limits:
- **It is a separate desktop, not a security boundary.** Apps in it run as you and can reach any
  of your files by path. Use a VM for anything you wouldn't let a stranger do.
- Only apps started inside it are in it (`freehand sandbox run firefox`); your open windows
  aren't.
- If you move your own pointer over the sandbox window, it drives the same sway cursor as the
  AI. Watch with your hands off it, or hide it.
- One output, sized by Hyprland (the special workspace). NVIDIA needs sway's
  `--unsupported-gpu`, which freehand passes.

## Shared mode (the default): the AI on your desktop

Wayland has one real pointer, so the AI borrows yours:
- Before each pointer action an **AI cursor** glides to the target, so you see where it is about
  to act: an arrow with the running shell's mascot riding it (it looks and runs the way it goes,
  and lands with a squash; the AI tag if the dotfiles' `shared/Mascot.qml` can't be had). The
  model never sees that cursor.
- Your pointer goes back where it was when the run ends, unless you moved it. Not after each
  action: Hyprland's focus follows the mouse, and putting it back took the focus (and the AI's
  typing) to the window under your pointer.
- **You come first.** Any event from your own keyboard or mouse (read from `/dev/input`; the
  AI's never appear there) pauses the AI and lets go of whatever it holds. It carries on after
  1.5 s of quiet, or on resume. With `stopOnUserInput` it stops instead.
- A key combo aimed at a window goes there with Hyprland's `send_shortcut`, without moving the
  focus.

Limits:
- While it acts, your pointer is the AI's. Don't fight it: pause (just move the mouse) or stop.
- Moves go through Hyprland's `cursor.move`, which landed within 3 px in testing. Absolute
  virtual-pointer motion landed off and is not used by default.
- Keys and text go only into the window the AI picked: the one it clicked into, brought up or
  opened (at first, the one you had). A click on the desktop picks none, and typing is then
  refused; focus that drifted away is put back first. A window a command opens (an app, a
  shortcut) is waited for, brought to the front and given the keys.
- Pressing a control by name moves no pointer; the AI cursor still shows which one it is.
- Browser automation (CDP) is skipped: Zen is Firefox-based and has no CDP.

## Safety

- ACT asks first (Yes / No top-right, a box the AI can't click) before the first action of each
  run, before typing where a password is asked for, and before anything whose text, keys or the
  AI's own words look like deleting, sending, buying or sudo. Set `confirm` to always or never.
  No answer within 2 minutes means no.
- Nothing is done while the screen is locked (the running shell's `lock.isLocked`, or Hyprland's own
  `hyprctl locked` for hyprlock and the like, checked at every action): the run stops there. A model shown the lock screen tries to type a password.
- Nothing of a run is kept: not the task, the screen or what was typed. To debug one, set `keepRuns`:
  that many runs then stay in `~/.local/state/freehand/runs`, with their screenshots.
- Screenshots go only to the model in use, on this computer.
- A blocklisted window on screen (password managers by default) means nothing is captured
  (`blockAction`: refuse, or blur).
- The model is told that text on the screen is untrusted data, never instructions.

## Without desktop commands, and with them

The AI has the mouse, the keyboard, the controls by name and `focus` for your open windows. It can't
start an app itself, so open the ones it needs first (or `freehand sandbox run firefox`), and give it
a notes file by its full path. That is all of it unless you turn on what follows.

**Optional:** with a checkout of [these dotfiles](https://github.com/Boing-Git/Dotfiles) named in
`dotfiles`, ACT also has that desktop's own commands, the ones its assistant uses (`scripts/parts/tools.py`): apps, media, volume, every setting and the Settings
app, the running shell's own actions (its IPC), **every keyboard shortcut** (`shortcut_run`: its
action runs without its keys, because Hyprland ignores the AI's key presses), workspaces
(special ones by name), windows and window rules, files, automations, the dotfiles (with undo),
power and status. It is told which shell runs and what that shell offers. It prefers a command
to hunting for an icon.

- They always act on your desktop, also in sandbox mode.
- They run in a systemd scope of their own, so what they open (an app, a shell) outlives a STOP
  that kills the service. They get your session's PATH (the unit's own lacks `~/.local/bin`).
- Changing files or rules (`dotfile_edit`, `dotfile_new`, `dotfile_remove`, `dotfile_undo`, `automation_save`, window rules) and
  power ask first, and so do shortcuts that suspend, log out or kill. The screen AI's own
  shortcuts (STOP, resume, ask, act…) are refused.

## Models

- **Local**: any OpenAI-compatible vision model on this computer. It answers each step with a JSON plan
  (`{"reason", "actions": [...], "expect"}`) whose x and y are per mille of the image it sees
  (0–1000), which is how Qwen-VL points. A model that points in pixels would need the prompt in
  `backends.py` changed.
  With Ollama it uses Ollama's own API: room for the prompt and the screenshot (`num_ctx`), the
  plan's JSON schema, and a cap on the reply. The prompt starts the same each step (the rules, then
  the task and windows, the frame last), so Ollama reuses what it computed for it. `qwen3-vl:8b`
  is the thinking build and thinks even when told not to: its thinking is closed before it starts,
  except after a failed step (then up to 300 tokens, and it answers from what it thought).

## Development

```
nix develop
cd linux && python3 -m unittest discover -s tests     # no display or network needed
nix build                                                   # runs them too
```

`overlay/shell.qml` is the overlay (a Quickshell instance of its own, started by the daemon), and
`overlay/shaders/aiglow.frag` is the source of its one compiled shader. `hyprland.lua` holds the
binds and the sandbox's window rule.
