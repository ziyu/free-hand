# freehand: the daemon, the CLI, the overlay (share/freehand/overlay) and the tools they run.
# hyprctl and qs come from the system (the service's PATH has /run/current-system/sw/bin).
{ lib, python3Packages, grim, slurp, sway, piper-tts, pipewire, wl-clipboard, dbus }:

python3Packages.buildPythonApplication {
  pname = "freehand";
  version = "0.1.0";
  pyproject = true;
  src = ./.;

  build-system = [ python3Packages.setuptools ];
  dependencies = with python3Packages; [ httpx pillow evdev dbus-fast ];

  # the unit tests (no display, no network): STOP within 200 ms, the coordinate maths, parsing...
  checkPhase = ''
    runHook preCheck
    python -m unittest discover -s tests
    runHook postCheck
  '';

  postInstall = ''
    mkdir -p $out/share/freehand
    cp -r overlay NOTICE ThirdParty $out/share/freehand/
  '';

  makeWrapperArgs = [
    "--prefix" "PATH" ":" (lib.makeBinPath [ grim slurp sway piper-tts pipewire wl-clipboard dbus ])
    "--set-default" "FREEHAND_OVERLAY" "${placeholder "out"}/share/freehand/overlay"
  ];

  meta = {
    description = "A screen-aware assistant for Hyprland: it sees, acts, speaks, and STOP always wins";
    mainProgram = "freehand";
  };
}
