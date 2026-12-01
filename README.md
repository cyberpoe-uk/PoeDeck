# PoeDeck

<p align="center">
  <img src="assets/dashboard-logo.png" alt="PoeDeck" width="480">
</p>

PoeDeck is a native Linux desktop dashboard for Hyprland. Organize your cards
into decks for day-to-day work, development, or your homelab, and save a layout
for each setup.

[Start](#start-poedeck) · [Dashboard](#dashboard) · [Compatibility](#distribution-compatibility) ·
[Updates](#update-poedeck) · [Feature guide](FEATURES.md)

## Start PoeDeck

Install on an existing Linux desktop as your normal user. The launcher needs
Bash, curl, and Git. The installer asks for sudo when it needs to install packages.

```bash
bash <(curl -fsSL https://cyberpoe.uk/poedeck-latest)
```

The launcher selects and verifies the highest stable version tag. To see what
it would download before running the installer:

```bash
bash <(curl -fsSL https://cyberpoe.uk/poedeck-latest) --dry-run
```

### Install from a checkout

Clone the repo if you prefer to inspect the code or test changes on `main`.

```bash
git clone https://github.com/cyberpoe-uk/PoeDeck.git
cd PoeDeck
bash install.sh
```

For the same stable code as the website installer, check out a
[release tag](https://github.com/cyberpoe-uk/PoeDeck/tags) before running `install.sh`.

## Dashboard

[![Live PoeDeck dashboard on Arch Linux showing system metrics, snapshots, media and calendar](assets/screenshots/dashboard.png)](assets/screenshots/dashboard.png)

- **Decks and layouts** — Start with Day-to-day, Dev, or Homelab. Add, duplicate,
  rename, and remove decks, and choose which cards appear in each layout.
- **System and homelab** — View performance, health, connected shares, Git
  projects, containers, and Timeshift snapshots.
- **Desktop tools** — Control playback from the waveform, check Thunderbird
  calendar events, or search packages for your distribution.
- **Appearance** — Customize fonts, date and time, card colours, and edge spacing.

<p align="center">
  <img src="assets/screenshots/edit-menu.png" alt="PoeDeck Edit menu with Cards, Appearance, and Decks and layouts sections" width="774">
</p>

The screenshots are live captures from Arch Linux with Hyprland. Local network
and location details are redacted.

## Distribution compatibility

PoeDeck uses Pacman on Arch and APT on Debian, Kali, and Ubuntu. See the
[Arch](pacman-packages.txt) and [APT](apt-packages.txt) dependency lists.
The APT installer uses your enabled repositories and checks its package
transaction before applying it.

PoeDeck checks for the [Kora icon theme](https://github.com/bikass/kora) during
install and reload. If needed, it installs Kora under your user icon directory.
The dashboard uses it for app icons and falls back to your desktop theme when an
icon is missing.

Automatic startup integration requires Hyprland 0.55+ and a user-owned Lua
configuration at `~/.config/hypr/hyprland.lua`. Use `--hyprland-config PATH` to
select another Lua configuration. ML4W is optional. PoeDeck can integrate with
supported QuickShell or Waybar setups already on the system.

For manual startup on a compatible Wayland compositor with layer-shell support:

```bash
bash <(curl -fsSL https://cyberpoe.uk/poedeck-latest) --no-integrate --no-start
~/.local/bin/poedeck start
```

## Update PoeDeck

```bash
poedeck update
poedeck doctor
```

Updates use stable tags and preserve your saved layouts and settings. The
dashboard updater refreshes its files. Run the installer when a release needs
new system packages.

## Development

Run the unit tests with `python3 -m unittest discover -s tests -v`. See the
[feature guide](FEATURES.md) for GTK and Wayland checks and [source
provenance](SOURCE.md) for project history and attribution. PoeDeck is available
under the [MIT licence](LICENSE).
