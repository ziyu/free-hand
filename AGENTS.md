# Free Hand development

Free Hand is a local-first macOS application, not Third Hand or UserBox. The rules below are the
Mac app's. `linux/` is a separate program for Hyprland with its own README.md; there:

- Run `python3 -m unittest discover -s tests` in `linux/`, or `nix build`.
- STOP must always win: nothing may delay it, catch it or let the AI reach its button or keys.
- Every action goes through the confirm policy (`safety.py`). Never read, list or fill password fields.
- No cloud model or API key: a model that is not on this computer is refused.
- Keep nothing of a run by default: no task, screen or typed text.
- Say plainly what was only tested with fakes.

## The Mac app

- Read README.md and docs/ARCHITECTURE.md before changing the runtime.
- Run `swift test` and `uv run --project engine --extra dev pytest engine/tests`.
- Never claim real desktop control from fixture or model-only tests.
- No cloud fallback, API keys, listening sockets, shell execution tool, or generated commands.
- Never read or alter TCC databases. Permissions must be granted by the user.
- Preserve the application bundle ID and pinned signing identity on updates.
- Development ad-hoc builds require the explicit `--development` flag and are not distribution builds.
- The only runnable installation is repository-root `Free Hand.app`. Do not launch build-directory copies.
- Do not store prompts, screen contents, typed text, or private application values in logs.
- Preserve third-party license notices and pinned source/model provenance.
- Stop, timeout, failed verification, and blocked are not successful completion.
