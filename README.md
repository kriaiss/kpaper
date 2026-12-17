<div align="center">
    <pre>
    ____  __.__________  _____ _______________________________ 
    |    |/ _|\______   \/  _  \\______   \_   _____/\______   \
    |      <   |     ___/  /_\  \|     ___/|    __)_  |       _/
    |    |  \  |    |  /    |    \    |    |        \ |    |   \
    |____|__ \ |____|  \____|__  /____|   /_______  / |____|_  /
            \/                 \/                 \/         \/ 
    </pre>
</div>
<p align="center">
    Live video wallpaper engine and desktop widget host for ktools.
</p>
<p align="center">
    <img src="https://img.shields.io/badge/python-3.9+-blue?style=flat-square" alt="Python">
    <img src="https://img.shields.io/badge/platform-macOS-lightgrey?style=flat-square" alt="Platform">
    <img src="https://img.shields.io/badge/ktools-2.0.0+-brightgreen?style=flat-square" alt="ktools">
</p>

⠀

## What is kpaper?

`kpaper` plays muted looping `.mp4` and `.mov` video wallpapers behind your macOS desktop icons and acts as the desktop layer host for widget plugins such as `kpaperaddon_kclock` and `kshell` desktop widget mode.

## Screenshots section

<div align="center">
<table>
  <tr>
    <td align="center"><b>Light Mode</b><br><img src="kpaper_light.png" alt="Light Mode" width="420"></td>
    <td align="center"><b>Dark Mode</b><br><img src="kpaper_dark.png" alt="Dark Mode" width="420"></td>
  </tr>
</table>
</div>

## Features
* **Looping Video Wallpapers**: Plays muted `.mp4` and `.mov` videos on the desktop layer behind desktop icons and across Spaces.
* **Power-Aware Playback**: Pauses playback when your Mac sleeps or locks and resumes on wake.
* **Optional Static Wallpaper Sync**: When `ffmpeg` is installed, sets macOS's desktop image to the first frame of the selected video.
* **Monitor Switching & Desktop Widgets**: Move live wallpapers and hosted desktop widgets across displays and adapt automatically when monitors change.

⠀

## How to Use (For Users)

1. Open **ktools Plugin Manager → repository manager**, find **kpaper**, and click **install** (or import `kpaper.zip` via **import plugins**).
2. *(Optional, for static desktop frame sync)* Install `ffmpeg` (`brew install ffmpeg`).
3. Open **ktools Plugin Manager → plugins manager → kpaper**:
   * **select video wallpaper**: Choose an `.mp4` or `.mov` file.
   * **toggle wallpaper**: Turn video wallpaper playback on or off while keeping desktop widgets active.
   * **change monitor**: Cycle the wallpaper and hosted desktop widgets across connected displays.

⠀

---

## For Developers

### 1. Architecture & Implementation
* **Window / Layer**: `Plugin.layer = "fixed"`. `Plugin.shell` holds `KPaperWindow(WallpaperWindow)` (`None` until a video is loaded via `ensure_shell()`). `KPaperWindow` sets `WA_TranslucentBackground = False` and `background-color: black;` to prevent flash artifacts, while `WallpaperWindow` places it at level `-2147483623` across Spaces.
* **Video Playback**: `KPaperWindow` embeds `QVideoWidget`, muted `QAudioOutput` (`volume = 0.0`), and `QMediaPlayer`. On `QMediaPlayer.MediaStatus.EndOfMedia`, `_on_media_status()` seeks to `0` (`setPosition(0)`) and restarts `play()` to avoid AVFoundation texture leaks.
* **Sleep & Screen Observers**: Registers on `NSWorkspace.sharedWorkspace().notificationCenter()` for `NSWorkspaceWillSleepNotification` / `com.apple.screenIsLocked` (calls `player.pause()`) and `NSWorkspaceDidWakeNotification` / `com.apple.screenIsUnlocked` (calls `player.play()`, or schedules `load_config_and_run` after `2000 ms` if enabled with no shell). Listens to Qt screen signals (`screenAdded`, `screenRemoved`, `primaryScreenChanged`, `geometryChanged`, `availableGeometryChanged`) and `NSApplicationDidChangeScreenParametersNotification` via a `250 ms` single-shot `screen_timer`.
* **Static Desktop Sync**: `WallpaperSyncWorker(QThread)` checks `/opt/homebrew/bin/ffmpeg`, `/usr/local/bin/ffmpeg`, and `/usr/bin/ffmpeg`, extracts frame `0` to `~/.kpaper_static.jpg`, applies it via `NSWorkspace.setDesktopImageURL_forScreen_options_error_` for each `NSScreen`, and runs a follow-up `"sync_dock"` worker (`osascript` `System Events` desktop picture + `killall Dock`).

### 2. Configuration, Dependencies & Hooks
* **Config (`kpaper.json`, listed in `preserve`)**: Sets `self.config_path`; missing or invalid files initialize to `{"enabled": true}`:
  ```json
  {
      "enabled": true,
      "monitor_index": 0,
      "last_wallpaper": "/path/to/wallpaper.mp4"
  }
  ```
* **Dependencies**: None (`dependencies: []`; `ffmpeg` binary optional for static frame sync).
* **Settings Callbacks (`inf.json["settings"]`)**:
  * `"toggle wallpaper"` → `Plugin.toggle_wallpaper()`
  * `"select video wallpaper"` → `Plugin.select_video_wallpaper()`
  * `"change monitor"` → `Plugin.change_monitor()`
* **Hotkeys & Tray Actions**: `hotkeys: {}`, `get_actions()` returns `[]`.
* **Lifecycle Hooks**:
  * `on_screen_changed()` resets out-of-range `monitor_index` to `0`, resizes `self.shell` + `video_widget`, and updates every live widget in `self.widgets` (`w.on_screen_changed(target_geom)` if defined, otherwise centers it on `target_geom`).
  * `update_theme()` is a no-op.
  * `unload()` stops `screen_timer`, disconnects Qt screen signals, removes `NSNotificationCenter` and `NSWorkspace` observers, waits up to `500 ms` on `_sync_workers`, runs `unload_wallpaper()` (stops `QMediaPlayer` and clears `setVideoOutput(None)`), closes/`deleteLater()`s all hosted `self.widgets`, and clears `self.widgets`.

### 3. API & Extending (`spawn_widget`)
* **`kp.spawn_widget(widget_class, interactive=True)`**: Instantiates `widget_class(self.ktools)`, shows it, tracks it in `kp.widgets` (auto-removed via `widget.destroyed`), and applies native AppKit flags `100 ms` later in `_apply_widget_native_flags`:
  * `interactive=False`: Sets `WindowDoesNotAcceptFocus`, `WA_ShowWithoutActivating`, level `-2147483622`, `setIgnoresMouseEvents_(True)`, `CanJoinAllSpaces | Stationary | IgnoresCycle`.
  * `interactive=True`: Sets level `-2147483601`, `setIgnoresMouseEvents_(False)`, `CanJoinAllSpaces | Stationary | IgnoresCycle | 128` (`FullScreenAuxiliary`).
  * Both set `setHasShadow_(False)`, `setHidesOnDeactivate_(False)`, and `setCanHide_(False)`.
* **`kp.get_target_screen_geometry()`**: Returns the `QRect` geometry of the currently selected monitor (`screens[monitor_index].geometry()`, falling back to primary screen).
* **Display Updates**: Implement `on_screen_changed(target_geom)` on your spawned widget to keep custom screen-relative coordinates across display changes (note: `change_monitor()` centers widgets in `kp.widgets` on `target_geom`).

### 4. Reference Example: Hosting a Passive Desktop Widget

```python
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget


class DesktopBadgeWidget(QWidget):
    def __init__(self, ktools):
        super().__init__()
        self.ktools = ktools
        self.setFixedSize(220, 60)
        layout = QVBoxLayout(self)
        self.label = QLabel("desktop widget")
        layout.addWidget(self.label)

    def on_screen_changed(self, target_geom):
        self.move(
            target_geom.x() + (target_geom.width() - self.width()) // 2,
            target_geom.y() + 40,
        )


class Plugin:
    def __init__(self, ktools):
        self.ktools = ktools
        self.name = "my_wallpaper_widget"
        self.layer = "fixed"
        self.widget = None
        self._unloaded = False
        QTimer.singleShot(300, self._attach)

    def _attach(self):
        if self._unloaded:
            return
        kp = self.ktools.plugins.get("kpaper")
        if kp and hasattr(kp, "spawn_widget"):
            self.widget = kp.spawn_widget(DesktopBadgeWidget, interactive=False)
            if self.widget:
                self.widget.on_screen_changed(kp.get_target_screen_geometry())
        else:
            QTimer.singleShot(300, self._attach)

    def get_actions(self):
        return []

    def update_theme(self):
        if self.widget:
            self.widget.update()

    def unload(self):
        self._unloaded = True
        if self.widget:
            self.widget.close()
            self.widget.deleteLater()
            self.widget = None
```
