<p align="center">
  <img src="assets/dashboard-logo.png" alt="PoeDeck" width="480">
</p>

PoeDeck is a native GTK dashboard for Hyprland. Create decks for day-to-day
work, development, or homelab monitoring, with separate card layouts and app
shortcuts.

[Install](#start-poedeck) · [Dashboard](#dashboard) · [Apps rail](#apps-rail) ·
[Examples](#examples) · [Compatibility](#distribution-compatibility) · [Updates](#update-poedeck)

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

[![PoeDeck dashboard showing the side Apps rail, system metrics, and the snapshot list](assets/screenshots/dashboard.jpg)](assets/screenshots/dashboard.jpg)

- **Decks and layouts** — Start with Day-to-day, Dev, or Homelab. Add, rename, or
  remove decks. Each deck shares its appearance and refresh settings across
  layouts with different cards and arrangements.
- **System tools** — Track CPU, memory, networking, and system health. Open a
  process for details or terminate it with confirmation. Check updates and search
  packages through APT, Pacman, or yay as available.
- **Homelab and recovery** — Monitor configured shares and containers, open Git
  projects, and manage Timeshift snapshots on supported setups.
- **Daily tools** — Seek directly on the player waveform, view Thunderbird events,
  and keep favourite apps in a card or the Apps rail.
- **Appearance** — Set card colours, transparency, corner radius, fonts, spacing,
  and clock layout. The PoeDeck card shows the installed version and source and
  lets supported ML4W setups choose a classic or two-colour wallpaper palette.
  The installer defaults to two-colour when ML4W supports it and no palette
  preference is saved. ML4W manages its own Matugen installation.

<p align="center">
  <img src="assets/screenshots/edit-menu.png" alt="PoeDeck Edit menu with Appearance, Decks and layouts, and Cards settings" width="774">
</p>

## Apps rail

Switch between **Recent** and **Favourites** in **Edit → App rail**. Right-click
the rail to open its settings, add installed apps to Favourites, or clear closed
apps from Recent. Drag a favourite onto another to swap them, or drop it outside
the rail to remove it.

Place the rail on the left, right, or bottom. Each position remembers its own
dimensions and icon size. Choose icons-only or labels, alignment, animation, and
opacity. The workspace viewer highlights your current workspace. Click a workspace
to switch to it. Turn on **Show empty workspaces** to include slots 1–5. Higher
workspaces appear when they are active or have open apps.

**Show rail on all workspaces** lets the rail reserve space outside the dashboard
so tiled windows keep their Hyprland gaps. It can stay available when you turn the
dashboard off through QuickLauncher.

<p align="center">
  <img src="assets/screenshots/app-rail-settings.png" alt="PoeDeck App rail settings for visibility, placement, sizing, and icon appearance" width="656">
</p>

Screenshots show the current PoeDeck interface rendered on Arch Linux with
sample app and system data.

## Examples

- **Build a daily layout.** Start with **Day-to-day**, add System, Calendar, and
  Favourite Apps, then open **Edit → Layouts** to save your arrangement.
- **Keep a launcher on other workspaces.** Open **Edit → App rail**, select
  **Favourites**, set **Position** to **Bottom**, and enable **Show rail on all
  workspaces**. Right-click the rail and choose **Add apps**.
- **Set up a homelab view.** Switch to **Homelab** and add cards for shares,
  containers, and snapshots. Configure each integration in that card’s settings.

## Distribution compatibility

PoeDeck uses Pacman on Arch and APT on Debian, Kali, and Ubuntu. See the
[Arch](pacman-packages.txt) and [APT](apt-packages.txt) dependency lists.
The APT installer uses your enabled repositories and checks its package
transaction before applying it.

PoeDeck checks for the [Kora icon theme](https://github.com/bikass/kora) during
install and reload. If needed, it installs Kora under your user icon directory.
The dashboard uses it for app icons and falls back to your desktop theme when an
icon is missing.

PoeDeck installs a systemd user service that waits for a Wayland display before
starting the dashboard. It works independently of Hyprland startup hooks and
XDG Autostart. The dashboard needs a Wayland compositor with layer-shell
support. Optional workspace integration requires Hyprland 0.55+ and a
user-owned Lua configuration. Use `--hyprland-config PATH` to select another
Lua configuration. ML4W is optional.

Use `--no-integrate --autostart` to configure the user service without Hyprland
or ML4W integration.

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

**Update** in the dashboard and `poedeck update` fetch the latest stable tag
and preserve your decks, layouts, and settings. Run `poedeck reload` to
refresh the installed dashboard locally and rerun its integration checks.
Run the installer when a release needs new system packages.

See the [feature guide](FEATURES.md) for card controls, setup details, and
supported integrations.

## Development

Run the unit tests with `python3 -m unittest discover -s tests -v`. See the
[feature guide](FEATURES.md) for GTK and Wayland checks and [source
provenance](SOURCE.md) for project history and attribution. PoeDeck is available
under the [MIT licence](LICENSE).
