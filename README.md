# PoeDeck

PoeDeck is a local GTK 3 desktop dashboard for Hyprland, with optional ML4W
QuickShell/Waybar integration. It includes editable layouts and profiles, system
and GPU readings, media controls, Thunderbird calendar, package search, network
shares, idle controls and power profiles. See [the feature guide](FEATURES.md).

## Clean install

Run as your normal desktop user, without sudo:

```bash
git clone --branch v0.1.2 https://github.com/cyberpoe-uk/PoeDeck.git
cd PoeDeck
bash install.sh --dry-run --no-integrate
bash install.sh
poedeck doctor
poedeck start
```

The default install requires an existing Hyprland 0.55+ Lua configuration at
`~/.config/hypr/hyprland.lua`. Use `--hyprland-config PATH` for another location.
ML4W is optional; existing supported QuickShell/Waybar configuration is integrated
when present. The installer does not install ML4W or change your display manager.
For a compositor without that configuration, use `--no-integrate --no-start`,
then start the dashboard manually in a compatible Wayland session. Review
`poedeck doctor` output for missing runtime or optional desktop tools.

Arch dependencies are listed in `pacman-packages.txt`. Debian and derivatives
identified through `ID`/`ID_LIKE` use `apt-packages.txt` and the shared transaction
helpers in `installer/`. They check the configured repositories and reject APT
removals and boot-package changes. They never add distro-specific repositories.
Optional applications, proprietary drivers and ML4W are managed separately.

The standalone installer and PoeDeploy use the same dashboard assets. PoeDeck
ships its logo and JetBrains Mono font, and its dependency lists include the
icon themes and emoji font used for fallback glyphs. It keeps application icons
from the user's desktop theme when available. `poedeck doctor` checks that the
bundled font can load. The font is registered in PoeDeck's process. Its license
ships with the font in `fonts/OFL.txt`.

`--dry-run` prints the installation plan without installing packages or writing
settings. `--skip-deps` is for file-only updates after dependencies are installed.
`bash bootstrap.sh --dry-run` only fetches and verifies the newest stable tag;
it never runs its installer. `POEDECK_REPOSITORY=file:///path/to/repo` supports
local release tests; normal installs use the public PoeDeck repository.

## Manual migration from PoeDash

PoeDeck does not automatically migrate or remove PoeDash or other dashboards.

1. Back up `~/.config/poedash`, `~/.local/state/poedash`, and any compositor,
   Matugen, QuickShell or Waybar configuration you customised.
2. Run `poedash stop` and `poedash uninstall` using the old installed command.
   Review and remove any remaining PoeDash autostart or bar entries. Log out and
   back in before enabling PoeDeck's workspace rules.
3. Install PoeDeck with the steps above. Its command is `poedeck`; settings are
   in `~/.config/poedeck`, cache in `~/.cache/poedeck`, and backups/state in
   `~/.local/state/poedeck` (or the corresponding XDG directories).
4. With both dashboards stopped, optionally copy your `dashboard.json`,
   `settings.json`, `colors.scss` and personal `state/` data into the new
   settings directory. Do not copy generated scripts, sockets, `install.json`,
   `hyprland.lua` or old launchers. Review saved filesystem paths and custom
   commands; replace old `poedash` commands with `poedeck` where appropriate.
5. Run `poedeck reload`, `poedeck doctor`, then `poedeck start`. Keep your backup
   until layouts, media, calendar and integrations have been checked.

Updates use the newest stable `vX.Y.Z` tag in this repository and preserve saved
settings and personal data. Use `poedeck update`; it does not install packages.
Use `poedeck uninstall` to remove managed startup integration and the command;
settings and backups remain available.

## Validation and provenance

```bash
python3 -m unittest discover -s tests -v
find . -path ./.git -prune -o -name '*.sh' -exec bash -n {} \;
```

GUI tests in `tests/gui/` require GTK/Wayland development tools and a compositor;
the feature guide documents how to run them. Headless unit tests do not establish
physical GPU, battery, audio or desktop-session compatibility.

[Source and history](SOURCE.md) describes the extraction and retained attribution.
The MIT licence and vendored calendar dependency licences are included.
Custom boards and infrastructure shortcuts are future work, separate from this
repository split and initial release.
