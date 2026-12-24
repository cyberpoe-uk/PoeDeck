# PoeDeck shell improvements

The sequence below records the agreed desktop improvements and the implementation path.

| Order | Improvement | Implementation |
| --- | --- | --- |
| 1 | Animated workspace transitions | QuickShell workspace sizing and fade transitions |
| 2 | Workspace hover previews | QuickShell workspace app preview popup |
| 3 | Advanced workspace customisation | Styles, app icons, icon limits and bar control placement |
| 4 | Native on-screen displays for volume and brightness | QuickShell volume and brightness popups; brightness requires `brightnessctl` and a backlight device |
| 5 | Smart Capsule around the clock | Separate now-playing capsule with artwork, controls and waveform |
| 6 | Unified Control Hub | Dashboard, rail, bar and theme settings in the hub |
| 7 | Advanced wallpaper colour engine | Wallpaper sampling, optional Matugen, one accent and adaptive bar contrast |
| 8 | Intelligent system diagnostics | Health source checks, contextual advice and guarded share repair |
| 9 | Animated wallpapers | GIF via swww/awww and video via mpvpaper with FFmpeg frame palette extraction |
| 10 | Advanced application launcher | Wallpaper-aware Rofi launcher, rail pin actions and Alt+G app groups |
| 11 | Per-monitor configuration | Monitor-specific height, width, opacity, button and text sizes, and auto-hide |
| 12 | Non-destructive Hyprland integration | Marked, reversible Hyprland config hook |

The optional wallpaper renderers are used when installed; PoeDeck keeps the static wallpaper path available.
