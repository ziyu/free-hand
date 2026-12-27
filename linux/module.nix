# services.freehand: Free Hand on Linux, the daemon as a user service, its settings, and what it needs.
#
#   modules = [ inputs.free-hand.nixosModules.default ];
#   services.freehand = { enable = true; user = "you"; };
#
# The keys (STOP is Super + Escape) are Hyprland's, in your Hyprland config (hyprland.lua here has them) like every other
# shortcut (the settings app changes them), not here. "Screen AI model" in Settings → All shells
# changes the backend at runtime; `backend` below is only where it starts.
{ config, lib, pkgs, ... }:
let
  cfg = config.services.freehand;
  inherit (lib) mkOption mkEnableOption mkIf types;

  lessac = pkgs.linkFarm "piper-voice-en_US-lessac-medium" [
    { name = "en_US-lessac-medium.onnx";
      path = pkgs.fetchurl {
        url = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx";
        sha256 = "17q1mzm6xd5i2rxx2xwqkxvfx796kmp1lvk4mwkph602k7k0kzjy";
      }; }
    { name = "en_US-lessac-medium.onnx.json";
      path = pkgs.fetchurl {
        url = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json";
        sha256 = "184hnvd8389xpdm0x2w6phss23v5pb34i0lhd4nmy1gdgd0rrqgg";
      }; }
  ];

  settings = {
    inherit (cfg) mode backend localModel localUrl magnitudeModel confirm blocklist dotfiles keepRuns stopOnUserInput stopOnClientDisconnect;
    atspi = cfg.controls;
    voice = if cfg.voice == null then "" else toString cfg.voice;
  };
in
{
  options.services.freehand = {
    enable = mkEnableOption "Free Hand, the screen AI (ASK, ACT, speech, STOP)";
    package = mkOption {
      type = types.package;
      default = pkgs.callPackage ./package.nix { };
      description = "The freehand package.";
    };
    user = mkOption {
      type = types.nullOr types.str;
      default = null;
      example = "you";
      description = "Added to the input group, so shared mode can tell when you touch the mouse or keyboard.";
    };
    mode = mkOption {
      type = types.enum [ "sandbox" "shared" ];
      default = "shared";
      description = "Where ACT works: your desktop (shared) or its own nested one (sandbox).";
    };
    backend = mkOption {
      type = types.enum [ "local" "magnitude" ];
      default = "local";
      description = "The model it starts with; `freehand backend` changes it.";
    };
    localModel = mkOption {
      type = types.str;
      default = "qwen3-vl:8b";
      description = "The local vision model (pull it once: ollama pull <name>).";
    };
    localUrl = mkOption { type = types.str; default = "http://127.0.0.1:11434/v1"; description = "An OpenAI-compatible endpoint on this computer; any other address is refused."; };
    magnitudeModel = mkOption {
      type = types.str;
      default = "";
      description = "Magnitude's model for the screen (its exact id); empty takes the first it has that can see.";
    };
    controls = mkOption {
      type = types.bool;
      default = true;
      description = "Let the AI press buttons and fill fields by name (turns on the accessibility bus).";
    };
    voice = mkOption {
      type = types.nullOr types.path;
      default = "${lessac}/en_US-lessac-medium.onnx";
      description = "A piper voice (.onnx, with its .onnx.json next to it); null for no speech.";
    };
    confirm = mkOption {
      type = types.enum [ "always" "risky" "never" ];
      default = "risky";
      description = "When ACT asks first: every action, risky ones and each run's first, or never.";
    };
    blocklist = mkOption {
      type = types.listOf types.str;
      default = [ "(?i)keepass" "(?i)bitwarden" "(?i)1password" "(?i)seahorse" "(?i)gnome-keyring" ];
      description = "Regexes on window class and title: such a window on screen and nothing is captured.";
    };
    stopOnUserInput = mkOption { type = types.bool; default = false; description = "Shared mode: touching the mouse or keyboard is STOP, not a pause."; };
    stopOnClientDisconnect = mkOption { type = types.bool; default = false; description = "The client that started a run going away is STOP."; };
    keepRuns = mkOption {
      type = types.ints.unsigned;
      default = 0;
      description = "Runs to keep with their screenshots, in ~/.local/state/freehand/runs, to debug one; 0 keeps nothing.";
    };
    dotfiles = mkOption {
      type = types.str;
      default = "";
      example = "~/Dotfiles";
      description = "A checkout of github.com/Boing-Git/Dotfiles, to give the AI its desktop commands; empty for none.";
    };
  };

  config = mkIf cfg.enable {
    environment.systemPackages = [ cfg.package ];
    # without it NixOS tells GTK apps to keep their controls to themselves
    services.gnome.at-spi2-core.enable = mkIf cfg.controls (lib.mkDefault true);
    users.users = mkIf (cfg.user != null) { ${cfg.user}.extraGroups = [ "input" ]; };

    systemd.user.services.freehand = {
      description = "Free Hand, the screen AI";
      wantedBy = [ "graphical-session.target" ];
      partOf = [ "graphical-session.target" ];
      after = [ "graphical-session.target" ];
      path = [ "/run/current-system/sw" ];  # hyprctl, qs
      environment.FREEHAND_CONFIG = toString (pkgs.writeText "freehand.json" (builtins.toJSON settings));
      serviceConfig = {
        ExecStart = "${cfg.package}/bin/freehandd";
        Restart = "on-failure";
        KillMode = "control-group";  # `freehand stop`'s last resort kills it all: sandbox, overlay, speech
      };
    };
  };
}
