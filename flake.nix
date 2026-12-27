{
  description = "Free Hand on Linux: an AI that uses your apps by name, sees the screen, and always stops";

  inputs.nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      pkgs = nixpkgs.legacyPackages.x86_64-linux;
    in
    {
      # services.freehand (linux/README.md)
      nixosModules.default = import ./linux/module.nix;
      packages.x86_64-linux.default = pkgs.callPackage ./linux/package.nix { };
      devShells.x86_64-linux.default = pkgs.mkShell {
        packages = [
          (pkgs.python3.withPackages (ps: with ps; [ httpx pillow evdev dbus-fast ]))
          pkgs.grim pkgs.slurp pkgs.sway pkgs.piper-tts pkgs.wl-clipboard
        ];
      };
    };
}
