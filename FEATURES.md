# PoeDeck

PoeDeck is a local GTK 3 desktop dashboard for Hyprland. Python builds the
interface directly with GTK and GTK Layer Shell. Eww is not required or started.
Profiles, card layouts, calendar, weather, refresh intervals, history, idle timers
and power integration all use this single interface.

Install with `bash install.sh`, then run `poedeck doctor` and
`poedeck start`. The installer checks the GTK dependencies. A compiler and an
AUR helper are not needed for the dashboard itself.

## PoeDeck Control Hub

Open **PoeDeck Control Hub** from the app launcher, the bar menu or the dashboard’s
**Edit** button. **Edit Rail**, **PoeDeck Frame settings** and each card’s settings shortcut
open their respective Hub pages. Use the sidebar search to filter sections by
name or keyword. Press Enter to open the first match.

The Hub opens on the current workspace, including workspace 1. On Hyprland
it hides when you leave that workspace and returns with your draft.
To arrange cards directly, open **Dashboard** on the dashboard workspace.
**Save** applies the dashboard, rail and bar previews together. **Cancel**
discards them. Actions marked as immediate, including switching providers,
run independently of the draft.

## PoeDeck Frame

The native top bar and a joined side rail form **PoeDeck Frame**. Open its
**Top bar** and **Side bar** sections in the Control Hub. They share the same
gradient, opacity and blur strength when joined. A detached or bottom rail
keeps its own appearance controls. The media pill includes previous, play/pause
and next controls; clicking the artwork or title opens the larger player menu.

## Top bar

Open **Control Hub → Bar provider** to switch between **PoeDeck Native** and
**ML4W**. The choice is saved immediately for all workspaces. ML4W requires
Hyprland and the ML4W QuickShell status bar. PoeDeck uses its native bar
when the selected ML4W bar is unavailable. Switching back disables only
ML4W’s status bar and keeps your native bar customisations.

## Theme Manager

Open **Control Hub → Theme Manager**. Choose Follow wallpaper, Cobalt Night,
Sage Forest, Rose Quartz, Amethyst, Amber Dusk or Arctic Mist separately for
dark and light mode. Pick a colour swatch to edit a custom palette. The six
[upstream dark palettes](assets/templates/themes/README.md) include their MIT
notice. PoeDeck generates the light variants.

Choose Classic to keep the existing shape and opacity, or preview Glass,
Material, Floating, Minimal, Angular or Chrome. Use **Keep my settings** to
retain individual overrides. **Remember this theme** links the selection to
the wallpaper file path. Changing to an unlinked image restores the default
profile. **Save** applies changes. **Cancel** discards them.

Enter a name and select **Add** to save the current combination in My themes.
Select an entry to apply or remove it. Export writes the current profile to
a new JSON file. Import previews a profile before saving. Packs include palette,
style and legacy colour fields for compatibility. Saved gradients are ignored.

For a fresh installation try `bash install.sh --theme cobalt-night`. Omitting
the option preserves existing preferences and defaults to following the wallpaper
on new installs.

## Zoom

Use **− / percentage / +** beside the profile selector to scale the dashboard
from 50% to 200% in 5% steps. **↶** restores 100%. Cards stay within the screen
width and fit within the visible board. Card contents can scroll inside a
card; adding a card never extends the dashboard vertically. The header stays compact so zoom and profile
controls remain accessible. Zoom is saved per profile. During an editing session
it remains a preview until Save. Your saved card arrangement returns when there
is enough room; zoom alone does not replace it.

Resolution changes update the view live. Saved layouts are separate for each
display, resolution and display scale.

Entering and leaving layout editing keeps the card area the same size. Save
preserves the positions, sizes and gaps shown in the preview, including after
reloading the dashboard. Extra available height leaves existing card spacing
intact while layouts from older versions remain readable.

## Decks

Use the **Decks** and **Layouts** pickers in the header. Day-to-day starts with the general
dashboard. Dev adds local Git projects, tasks, and containers. Homelab brings
NAS and remote machine status, mounted shares, containers, and snapshots
together. Each deck remembers the last layout you used and shares its appearance,
app rail, favourites and refresh intervals across its layouts. A layout controls
card visibility, positions and sizes for each display. When older settings are
opened, each deck uses its selected layout's settings and keeps every layout's
card arrangement. PoeDeck backs up the old configuration on the first save.

Use **Edit → Decks** or **Edit → Layouts** to add, rename, duplicate or
remove entries. Rename and Remove let you choose an inactive entry. Configure local project folders
and NAS or server endpoints in each card’s **⋯ → Settings**. Dev displays the
Git branch and working-tree status of the folders you choose and can open them
in a terminal or supported editor.

For seekable media, click the Player waveform to jump to that position. With
the waveform focused, the arrow keys seek by five percent, and Home and End
jump to either end.

A Spotify track also shows **Like** in the Player. Connect once from the
Player's **Spotify connection** menu using a Spotify Developer app Client ID
and the redirect URI shown in PoeDeck. Authorization opens in your browser.
Spotify's Development Mode requires the app owner's Premium account and
limits who can use the app. PoeDeck stores authorization locally with
user-only access. Use **Disconnect Spotify** to remove the local authorization.

Add **Favorite Apps** under **Edit → Add / hide cards**. Open its **⋯ → Settings**
to set card opacity, choose Static, Bounce, or Wiggle for icons, or use **Add apps** to pick installed apps and create named
rows. **Order cards** lets you sort by order added, alphabetically, by local focus
frequency, or manually. Drop one tile onto another to swap their places.
PoeDeck keeps the resulting arrangement as the manual order. In Manual mode,
drop a tile onto a row heading to move it there. Each row wraps as needed. Resize the
card to fit more tiles at the same icon size. **All apps** opens Rofi's app
search, or Walker when Rofi is unavailable. Use the up and down arrows in **Add apps**
to reorder named rows. Right-click empty space on the app rail for **Edit Rail**,
then use **Show apps** to choose **Recent** or **Favourites**.
Both views show pinned and running apps. Right-click an app to **Pin to rail**
or **Unpin from rail**. Drag a pinned app to the leading or trailing half of
another pin to insert it there. In **Favourites**, **Add apps** opens a searchable
list of installed apps. **Recent** also shows recently used apps and offers
**Clean recent apps** to clear closed apps from that history.
Under **PoeDeck Frame → Side bar**, choose whether to show the rail and move it left,
right, or bottom. Set the side width or the bottom rail's width and minimum height.
Under **Edit Rail → Rail appearance**, **Running indicator** defaults to
**Glow stand**. Open apps have a downward glow and closed apps a thin line.
Choose **Dot** for the original running indicator instead.
On Hyprland, set shared blur strength in **Top bar** or **Side bar** for a joined rail, or use **Rail appearance** for a standalone rail. Even at zero opacity, blur uses a 3% fill so the compositor
can detect the rail. Turn off blur to restore full transparency.
Below 64 px, the bottom rail reduces padding and scales icons down as needed.
Larger icons and visible labels expand the rail only when they need more room.
Smaller icons and labels leave its saved dimensions unchanged. App text accepts 1–48 px.
The bottom rail keeps the selected icon size as it grows, with a 24 px baseline
that scales down only when space is tight. Reducing a side rail's width reduces
its icon size. Left, right and bottom remember
their own dimensions and icon size. A position’s first use inherits the current settings.
Align apps to the top, middle or bottom on a side rail, or left, middle or right
on the bottom rail. The same page controls app name visibility, text and icon sizes, tile rounding
and opacity, rail background and border opacity, and icon animation. Open apps have a dot.
Enable **Show rail on all workspaces** to keep the rail on the dashboard’s monitor
when you leave workspace 1 or turn off the dashboard with QuickLauncher.
The standalone rail stays in place when the dashboard appears or disappears.
PoeDeck leaves room for it in the dashboard, and Hyprland reserves space for it
when tiling windows. With **Show rail on all workspaces** off, the rail is part
of the dashboard. **Show app rail** hides the rail in either mode.
Right-click the standalone rail to edit its settings or manage apps.
The workspace strip shows the current workspace and other workspaces with open apps.
Click a workspace to switch to it. On the bottom rail, the strip sits to the
left of centered apps, or in the middle when apps are aligned left or right.
**Show empty workspaces** includes slots 1–5. Higher-numbered workspaces appear
when they have open apps or are active.
Turn it off in the App rail settings if you prefer to show only apps.

## Bar settings

**Top bar → Interface density** changes the spacing between top bar
controls and menu rows. Comfortable keeps the original spacing.
Compact fits more controls into the same space. Spacious adds room, with
smaller gaps on narrow bars. The setting preserves icon sizes, bar and rail
dimensions and card layouts.

**Control Hub → Top bar → Workspace style** offers Classic (the existing
layout), Numbers, Dots, Pills, Applications and Minimal. Pills expand on
selection. Dots mark empty workspaces with a ring. Minimal uses smaller marks.
Both extend the active mark. Applications shows icons with a number for empty
workspaces. Classic and Pills remember the app icon switch. Rail settings
are independent. **Icons per workspace** limits the icons on each top bar
button. Set it to 0 for unlimited icons. A +N count shows how many more
apps are open. The accessible description still lists all apps.

Choose **Top bar → Sleek controls (QuickShell)** for larger
[Lucide icons](assets/templates/quickshell/icons/lucide/README.md), rounded
highlights, a larger clock and wider spacing on the native top bar. Empty
workspaces fade until hovered. Custom button colours appear on hover and
selection. Turn Sleek off to return to the original controls. The setting is
independent of the desktop theme and leaves your saved layout unchanged.

Sleek connects the PoeDeck, maintenance, power profile, session power and
right-click settings menus to the bar. Escape dismisses the drawer. The
power profile menu marks the current profile and stays open on failure.

**Top bar → Now playing beside the clock** shows a separate music pill for a
playing or paused MPRIS player. It shows artwork, title, waveform, remaining
time, and previous, play/pause and next controls. Click the artwork or title
to open the larger player menu. On narrow bars, previous and next hide first.
Turn off the option to hide the music pill.

All native bar tray menus use the Power Profiles dropdown style. Right-click
an app icon for its menu. Spotify, NetworkManager, Blueman and menu-only
applets also open it on left-click. Other apps retain their left-click action.
Choose **Back** to return from a submenu.
Click volume to choose an output and input from the dropdowns. Click a level
label to mute or drag its slider to adjust volume. Live PipeWire playback
streams appear below the selectors. Browsers may supply a tab title or just
the browser name. **Audio settings** opens the full mixer.

With no playback streams, **Play Spotify in background** resumes the existing
session or launches Spotify on a workspace hidden on every Hyprland monitor.
**Open Spotify**, the rail and PoeDeck app search bring the existing window
to your current workspace. On the reserved dashboard they focus Spotify on
its own workspace. Workspace 1 works normally when the dashboard is disabled.

The side rail and native QuickShell bar form an L with a curved inner corner.
The curve fits within Hyprland’s outer gaps and becomes square when the gap is zero. A narrower
bar aligns to the same side. A shared tint continues down the rail.
**PoeDeck Frame → Top bar** sets rounding, opacity, blur, edge highlights, border transparency,
density and Sleek controls for both parts of the L. At zero rounding only
workspace-facing edges have an outline. The inside bend stays curved.
The shared radius is capped at half the bar height. Cards and dashboard
background retain their own rounding.

**PoeDeck Frame → Side bar** controls position, app icons, labels and running indicators.
Moving the rail to the bottom or using a different bar provider restores
the rail's own appearance controls and saved values.

Right-click the bar and choose **PoeDeck Frame settings** to change the native bar.
Drag a slider or enter an exact value beside it. Changing opacity overrides the
theme's bar opacity. Clear **Theme Manager → Keep my settings → Bar opacity**
to follow the theme again.

**Hyprland blur size** controls all blurred surfaces in the session, including
other applications. At 0, PoeDeck leaves the compositor's configured size in
control. Use **Blur behind the bar** to turn the effect on or off for the bar
and its attached rail. A separate rail retains its own blur switch. The slider
uses runtime settings and leaves the Hyprland configuration files untouched.

**Top bar → Top bar button size** scales workspace buttons, icons, tray
items and button spacing. **Top bar text size** sets labels and the clock from
1–54 px. Increasing either size raises the saved height only when needed.
To shrink the bar again, change **Height**. This also caps the rendered sizes
until there is enough room.

The **Desktop** tab also contains the light/dark switch, wallpaper picker,
GTK font and icon matching, SDDM login wallpaper and profile picture.
Use Save or Cancel to finish editing.
Without a native bar, run `python3 ~/.config/poedeck/scripts/quicklauncher.py bar-settings`.

## Edit

Edit opens the Control Hub. Escape or × goes back one page. **Save** applies the
entire draft and **Cancel** restores the saved settings. Open a card’s
**⋯** menu for its settings. Useful details, such as source errors, appear above them.

The header puts the PoeDeck logo on the left, date and time in the middle,
and controls on the right. Kernel, uptime, package counts, and updates share
the **System** card with the hostname and hardware details. New installations
start with the bundled Daily card arrangement, which reflows on narrower displays.
The native quicklauncher estimates the background behind its left, center and
right controls from the wallpaper's top strip, bar tint and opacity.
In **Edit → Appearance → Colours & transparency**, choose **Dashboard blur**
on Hyprland. **Cards only** follows the visible cards and their rounded corners.
**Whole dashboard** includes the header and gaps. **Off** is the default.
Adjust card and workspace corner radii separately under **Appearance → General**.
Dashboard blur stays independent of the bar and rail.

The dashboard tint extends behind the bar. Native text rendering keeps labels
free of outlines. Bar settings lets you change text and button sizes separately.
The bar grows to fit larger controls. On Hyprland with blur enabled, a 3% minimum
fill lets the compositor blur a transparent bar on every workspace.
The quicklauncher's refresh menu offers **Reload PoeDeck** to reread local
settings and **Update PoeDeck** to install a release. **Updates** on the System
card opens the package manager in a centered 800 × 520 floating terminal on
the current Hyprland workspace.
Reload and updates preserve saved layouts and appearance. On Wayland,
PoeDeck uses monitor bounds, so an always-visible launcher cannot shrink it.

PoeDeck uses a single wallpaper accent for active buttons, hover highlights
and the joined bar and rail. A faint fill marks clickable controls at rest. Named themes
can supply their own accent. Old two-colour and button gradients are ignored.
In **Control Hub → Appearance → Colours & transparency**, turn on **Glass cards**
to use the saved opacity. Turn it off to make cards opaque. Dashboard blur is
independent and requires compositor support.

Add the **PoeDeck** card under **Edit → Add / hide cards** to see the installed
version, source, package backend and current accent.

The **Edit** menu shows a description when you hover over each option. Under
**Appearance**, choose one installed font for the dashboard. Under **Clock & date**,
choose the clock style, time and date formats, date position, and a separate font
for the clock and date. Font pickers open inside the dashboard and preview changes
as you make them.

The **Edit** button beside **Packages** provides:

- **Fit cards to screen**: fills the available board and closes excess gaps to
  the configured Card spacing. Space below the last card extends it downward,
  leaving cards above unchanged. Space at the right extends the rightmost card.
  Excess space between neighbors is shared equally between their widths or
  heights. Existing rows and columns are retained where possible. Staggered
  arrangements that cannot be filled as-is are packed in reading order.
  From the Edit menu, Fit applies and saves in one click. During an existing
  editing session it updates the draft, with Undo, Redo, Save and Cancel.
- **Move & resize cards**: drag inside a card to move it; drag any edge or corner
  to resize. Only releasing within the central 65% of another card exchanges
  their slots, fitting each card to its new space; hovering or dropping on an
  edge does not swap cards. Expanding an edge into a neighbour shrinks that
  neighbour along the affected side. Resizing stops at usable minimum sizes.
  Nearby edge/gap snapping and alignment guides are optional. Moving/resizing
  uses the configured card spacing as the minimum gap; live measurements show
  when the spacing matches. Invalid placements roll back. Use **Save**, **Cancel**,
  **Undo**, **Redo**, or **Reset layout**. Ctrl+Z and Ctrl+Shift+Z/Ctrl+Y work in
  layout mode; Escape cancels the editing session.
- **Card refresh intervals**: choose a visible card to edit its data sources in
  seconds. Intervals apply to all layouts in the active deck. Performance has separate CPU, temperature, GPU
  and RAM intervals. Intervals range from 1 second to 24 hours. Restore defaults
  is available. Changes take effect when saved.
- **Appearance**: preview colours, transparency, fonts, card corners, spacing, history graphs,
  graph range and snap grid.
- **App rail**: choose the view, position, dimensions and alignment, and preview changes
  to the tiles. Both rails use the active deck’s settings and favourites.
- **Add / hide cards**: control which cards appear in the current layout.
  Configure optional data sources in each card’s settings.
- **Layouts**: add, rename, duplicate or remove views. Daily, Monitoring and
  Minimal are supplied. Each layout has its own card selection and positions for
  each display and resolution.
- **Reset dashboard to defaults**: restore the original appearance, decks and
  layouts after confirming. PoeDeck backs up the old dashboard settings and
  keeps notes, tasks and integrations.

Adding cards fits them into the available space while preserving existing cards.
If another card cannot fit, PoeDeck asks you to hide a card or reduce zoom.
Other display layouts remain saved. Short displays scroll the board; individual
cards also scroll when their content exceeds their chosen height. Recent Apps
remains in its own sidebar. Layout editing temporarily captures clicks so that
moving a card does not activate its normal controls.

## History and health

Performance displays CPU/RAM and CPU-temperature graphs, Connectivity displays
upload/download history, and Power displays battery-consumption history.
Performance and Connectivity readings and graph legends share their line colours.
Choose 5, 15, 30 or 60 minutes in Appearance. History is stored locally and limited to
one hour; collection gaps are not filled with invented samples.

Open **Health** to choose which checks the health bar reports. Set expected
mount paths and VPNs in that menu and select **Save** to apply the changes.
Click the health summary and select a warning for troubleshooting steps.
**Check again** refreshes the list. **Configure health monitors** opens settings.
For a disconnected share with a unique NFS or SMB entry in /etc/fstab, **Fix now**
requests administrator approval, reloads systemd, retries that mount and checks
the kernel mount table. It leaves the file and other mounts unchanged.
Health checks can run even when their cards are hidden.

The health strip reports disks at least 90% full, failed system/user services,
network disconnection, low battery, disconnected monitored shares and selected
VPNs. Select **Health/Details** to inspect issues or jump to a card. Use **Monitor
these mounts** on Mounted Shares, or enter expected paths and choose monitored
VPNs in Edit → Cards. Monitoring a VPN is opt-in.

Hover over a card's ↻ button to see its last update time. Collection errors and
stale readings change the button to a warning indicator, with details on hover.
Cards reserve their full body height for content, without an update footer.
Enable **Audio** under **Edit → Cards** to choose the default output and input.
The card refreshes every five seconds and excludes playback monitors. Apps
that explicitly selected a device can keep using it. The card needs a modern
`pactl` with JSON support (libpulse on Arch, pulseaudio-utils on Debian and
Ubuntu) and either PulseAudio or PipeWire with pipewire-pulse. It does not
require a particular desktop or compositor.

The shared audio visualiser pauses whenever the dashboard is hidden. While
visible, it draws orange, red, purple and blue waveforms directly at 15 fps on
AC or 10 fps on battery, avoiding per-frame SVG file decoding.
On battery, collectors also pause while the dashboard
is hidden. On AC, collection continues. Custom refresh intervals are retained
across power-source changes. A card's ↻ button requests an immediate update.

Click a calendar date to show cached Thunderbird events for that day. Clicking
today restores the next-two-weeks agenda. Returning to the dashboard workspace
automatically returns the calendar to today. Date selection is temporary and
does not change Thunderbird or your saved dashboard settings.

## Card actions

- Mounted Shares opens a mount in the file manager and can monitor its presence.
- Top Processes filters/sorts its list and opens process details without exposing
  command-line arguments. btop remains available for deeper inspection.
- Connectivity opens addresses/routes; System expands storage/service details.
- Failed units in the health summary and System card open their exact system or
  user status and recent journal entries. Details load in the background and can
  be refreshed; opening them does not change the unit.
- Player scales artwork to the available card space and keeps the audio visualiser,
  seeking and playback controls at the bottom.
- Session & Idle adjusts and applies the existing Hypridle configuration.
- Power reads the existing power-profile policy and offers supported profiles.
- Notes saves locally after typing; Tasks saves a local checklist.

## Optional cards

Enable cards and enter their settings in Edit → Cards:

| Card | Configuration |
| --- | --- |
| Weather | Latitude and longitude; uses Open-Meteo, no key required |
| RSS Feeds | One HTTP(S) RSS/Atom URL per line, up to 20 feeds |
| Containers | Uses existing local `docker ps -a` access; Docker is not installed automatically |
| NAS | HTTP(S) endpoint returning a JSON object; optional bearer token |
| Remote Machine | HTTP(S) endpoint returning a JSON object; optional bearer token |
| Notes / Tasks | No external service required |

NAS and Remote Machine accept an existing service or agent's JSON endpoint, for
example:

```json
{"host":"nas", "status":"healthy", "disk_free_gib":240, "cpu_percent":18}
```

Fields are displayed as readable details. PoeDeck does not install a server
agent or discover credentials. Requests occur only for cards that are enabled
and configured. Responses have a 2 MB limit and bounded timeouts. Feed links
open in your browser. Weather data is attributed to
[Open-Meteo](https://open-meteo.com/).

## Settings and recovery

The installation root defaults to `~/.config/poedeck`. Profiles, layouts,
integration settings, notes and tasks are stored in `dashboard.json` with
user-only permissions. History is in `state/history.sqlite3`. Existing
The monitor, name and calendar preference live in `settings.json`. Palette and
power/idle state are retained. The calendar preference from an old `layout.json`
is migrated, and obsolete density and renderer settings are retired.

Writes are atomic. An invalid dashboard configuration is copied to a dated
`dashboard.invalid-*.json` before defaults are recovered. Installer updates
preserve `dashboard.json` and state, and create a backup as before.

### Optional integrations

`poedeck doctor` separates core startup checks from optional tools and
desktop integrations. An optional tool alone does not fail the command.
Missing Thunderbird, Timeshift, sensors and unavailable NAS or share data
affect only the relevant cards. A stale reading is marked as such, rather than
being shown as a new reading. Remote endpoints use separate workers so they
cannot delay the local cards while they are waiting for a response.

### Recovering from an update

The in-app updater stages the candidate separately. It does not change system
packages, desktop integrations, or your startup preferences. After it switches
versions, an enabled dashboard or standalone Apps rail must answer from the
new process through the GTK event loop. On failure the previous installation
and state are restored, and an active dashboard is restarted. The update still
reports failure, with its original error and recovery status.

See `$XDG_CACHE_HOME/poedeck/update.log` (normally
`~/.cache/poedeck/update.log`) for the exact transaction directory. If recovery
could not finish, stop any running PoeDeck process and keep the transaction
files. If that directory has a `previous` tree, move the incomplete
installation aside, then move `previous` back to the original installation
path (normally `~/.config/poedeck`). If there is no `previous` tree and the
original installation still exists, the original was not replaced, or has
already been restored. Keep `candidate` and `failed` for troubleshooting.
Use `poedeck doctor` and, if it was enabled or the standalone rail was in use,
`poedeck start`. Do not retry while another update is running.
Forced process termination or power loss can require this manual recovery.

An upgrade launched by a release installed before this protection still uses
that release's updater. This recovery applies once the protected updater is
installed.

`poedeck start`, `stop`, `reload`, `enable` and `disable` handle the native
surface. Its local control socket is user-only. For GUI verification without
changing the installed dashboard, prepare a temporary root and run:

```sh
GDK_BACKEND=x11 xvfb-run -a python3 assets/scripts/dashboard_native.py --root /tmp/poedeck-preview --preview --smoke
```

The offscreen check exercises pointer-driven swapping, resize handles, undo/
redo, settings panels, profile operations, save/cancel and card bounds. Results
and a screenshot are written under that temporary root's `state` directory.

For a compositor-level input regression check, run:

```sh
python tests/gui/check_wayland.py --run
```

This opt-in check requires `wayland-scanner`, a C compiler and Wayland client
headers. It creates an isolated temporary configuration, briefly overlays a
Wayland test surface, and sends real virtual-pointer events through the
compositor. It checks card actions, Health, drag/swap, corner resize, visible
Save/Cancel controls, refresh interval editing, appearance preview/cancel and
layout saving. The pointer is restored and the temporary surface closes. The
installed dashboard settings are not used or changed.

To check the header against a reserved top input region, run
`python3 tests/gui/check_header_wayland.py --run` in Hyprland.
It creates a temporary transparent panel, checks Edit, Packages and zoom with
real clicks, reproduces the old overlap, and verifies the corrected placement.
It briefly visits workspace 1 and restores
the original workspace and pointer; application launches are mocked.

Card clicks, seeking and expanded details across refreshes can also be checked
on a separate display without interacting with the desktop:

```sh
POEDECK_GUI_TEST=1 GDK_BACKEND=x11 xvfb-run -a -s '-screen 0 2560x1440x24' \
    python3 -m unittest discover -s tests -p test_dashboard_buttons_ui.py -v
```

Weather locations are chosen in **Edit → Cards → Weather location**. Search for a town or city, select the matching region/country, then Save. Existing coordinate-based settings remain compatible. Search results are provided by Open-Meteo geocoding (GeoNames); locations must exist in its database.

Weather shows original local SVG condition artwork, a condition-coloured current summary and a three-day forecast with high/low temperatures and precipitation probabilities. Clear nights use moon artwork. Icons are static and add no animation timers or image downloads.

Each card’s ⋯ editor includes inline − / + refresh controls for that card only, with a directly editable seconds value and Save/Cancel. The complete interval list remains under the dashboard’s top-right **Edit → Card refresh intervals**. Cards such as Notes and Tasks need no polling interval.

Adding or hiding cards preserves the existing layout, including narrow custom cards. New cards use free space first. On a full dashboard, cards in the chosen column share the height reduction equally. Adding a card does not extend the scroll area; additions are refused if minimum usable sizes cannot be maintained. **Edit → Fit cards to screen** compacts an existing tall layout while retaining columns and gaps. Hidden cards remember their previous slot and return there when it is still free.


## GTK layout checks

The layout check runs on an isolated display and verifies fixed-height fitting,
adding cards without extending the board, and saving display-specific layouts:

```sh
GDK_BACKEND=x11 xvfb-run -a python3 tests/gui/check_fitted_layout.py --size 1440x960
```

Updates automatically replace old dashboard assets while preserving profiles,
notes, history, palette, calendar preferences and idle/power state. Old backend
selectors, Eww templates, host modules and renderer-only helpers are removed.
Only the upgrade code recognises older Eww installations so it can stop and
retire the dashboard safely. It never installs Eww or changes unrelated widgets.
Recovery snapshots remain outside the checkout under
`~/.local/state/poedeck/backups`.

## Timeshift snapshots

Add **Snapshots** from **Edit → Add / hide cards**. The card shows the configured
Timeshift mode, free space on its snapshot device, enabled schedule levels,
and the last loaded snapshot count and date. **Manage snapshots** lists dates,
descriptions and schedule tags. **Create** makes a manual snapshot;
deletion requires confirmation for the selected snapshot. **Open Timeshift**
opens the existing system application. Dashboard restore is not implemented.

**Schedule** controls monthly, weekly, daily, hourly and boot snapshots, with
1–100 snapshots retained per level. Apply requires administrator authentication,
preserves unrelated Timeshift settings and saves a dated copy of the previous
configuration beside `/etc/timeshift/timeshift.json`. Concurrent configuration
changes are rejected; close Timeshift and reopen Schedule before trying again.
Lower retention limits take effect during subsequent Timeshift runs.

Timeshift and a compatible cron service must be installed. **Apply schedule**
asks Timeshift to refresh its cron jobs and enables and starts the installed
cron service when a schedule is enabled. Clearing all schedules removes the
Timeshift jobs and leaves cron available for other tasks. Background status checks never
authenticate, mount snapshot devices or create snapshots. Loading or refreshing
the snapshot list requires authentication, as do Create, Delete and Apply
schedule. The list is cached with its check time; refresh it to include changes
from Timeshift or scheduled jobs. Completed Create/Delete requests refresh the
list within the same authenticated operation. Cancelling authentication preserves
the last successful list. No passwordless privilege rules or root services are
installed. The normal dashboard continues to run as your user.

Card titles are centred and emphasized. Use a card’s **⋯ → Settings** to preview its background colour. **Use deck background** restores the shared card colour. Save keeps changes and Cancel restores the previous appearance.

Open **PoeDeck Control Hub → Appearance** for width, height and content size. Width and height range from 40–100% of the monitor; appearance and card colours are stored per deck. Use **Card edge spacing** to set separate left, right, and bottom margins for the cards and Recent Apps rail. Use **Fit cards to screen** to extend an existing saved layout into newly available space.

Use **Edit → Appearance → Colours & transparency** to adjust background opacity and choose a colour for one card or all cards. Applying a colour to All cards replaces every individual override, including hidden cards. Later individual edits affect only that card. Opening the editor does not change colours, and Cancel restores the previous settings.


## APT development preview

In PoeDeploy's optional installer, choose **PoeDeck desktop dashboard** under setup sections.
From a checkout of the development branch you can also run
`bash install.sh --no-integrate --no-start`. From the PoeDeploy
menu, Hyprland 0.55 or later with a user-owned Lua configuration enables
startup at the next Hyprland login. For manual use, start it as your desktop
user with `~/.local/bin/poedeck start` from a Wayland compositor that supports
layer-shell.

The preview installs the distribution's GTK bindings and uses APT metadata for
package and cached update counts. **Packages** opens the same search interface
using the enabled APT repositories and their cached metadata. APT installs or
updates the selected package in an interactive terminal. It refuses transactions
that remove packages. Arch keeps its Pacman and AUR choices. Ubuntu requires the
Universe repository for Rofi.

Matugen package installation and power-profile integration are outside the
bundled APT setup.
PoeDeck refresh on APT follows `main`. Installations from a local
`feature/debian-support` checkout refresh from that checkout. Desktop rendering on
Debian, Kali and Ubuntu still needs validation in real desktop sessions.

On laptops with an internal battery, **PoeDeck automatic battery power
profiles** enables the policy separately from the dashboard. It reuses a
supported power manager when present and can preflight and install
`power-profiles-daemon` when no competing manager is detected.

## Homelab ideas for later

- **Prometheus Metrics** could render a native chart from a read-only PromQL
  range query. Choose a server, metric query, time range, and refresh interval,
  with an option to open the source in the browser.
- **Web page card** could fill a card with an embedded browser view for a
  Prometheus or Grafana dashboard. A Grafana panel image with an Open in
  Grafana button is another option when rendering and viewer access are set up.
- **Self-hosted Apps** could provide editable shortcuts to user-configured
  services, with a name, URL, and optional icon.

These are deferred ideas.


## Native desktop feature inventory

The native install covers the desktop surfaces and actions that PoeDeck
presents. The compatibility install continues to use your ML4W setup.

| ML4W area reviewed | PoeDeck decision |
| --- | --- |
| Status bar, workspaces, dock and application launcher | PoeDeck uses its own bar and app rail. The rail handles search, running apps, and pins. The Quickshell workspace strip includes workspaces 1–5 and shows running app icons. APT uses Waybar as the Hyprland fallback and uses the desktop’s own bar outside Hyprland. |
| Notification pop-ups, notification centre and quiet mode | PoeDeck provides a styled SwayNC configuration and a GTK fallback with history, dismiss and clear actions, and Do Not Disturb. It respects a notification server already running in the session. |
| Wallpaper browser, renderer and wallpaper colours | PoeDeck provides a folder carousel, wallpaper restore, and one accent shared by the dashboard, bar and notification centre. |
| Network, Bluetooth, volume, battery, calendar and power | PoeDeck keeps these in the bar. It can start NetworkManager and Blueman tray applets when the corresponding services are active. Power profiles come from the installed power service. |
| Desktop settings, region capture and locking | PoeDeck exposes its appearance settings, launches HyprMod on Hyprland with an install prompt when needed, captures a region, and delegates locking to the installed locker. |
| App switcher, full-screen workspace overview, clipboard history, terminal and welcome app | The app rail and workspace strip cover PoeDeck's navigation. The extra desktop-wide utilities stay optional. |
| Hyprland layouts, window rules, keybindings, monitor arrangements, compositor effects and hardware presets | User-owned compositor settings. PoeDeck manages only its startup and dashboard workspace integration. |
| Display-manager themes, cursor packs, portal and authentication policies, idle rules, shell setup, package cleanup and dotfiles updates | The distribution or desktop session owns these settings. PoeDeck ships its own visuals and updates its own files. |

The inventory uses publicly documented ML4W features and the installed
integration as references. The native interface uses PoeDeck layouts, styling,
and code. [ML4W project and licence](https://github.com/mylinuxforwork/dotfiles)
 · [ML4W settings overview](https://www.ml4w.com/os/ml4w-apps/dotfiles-app)
 · [Desktop Notifications Specification](https://xdg.pages.freedesktop.org/xdg-specs/notification/latest-single/)
