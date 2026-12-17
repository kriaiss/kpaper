import objc
import os
import json
import subprocess
from AppKit import NSWorkspace, NSURL, NSScreen, NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorStationary, NSWindowCollectionBehaviorIgnoresCycle
from Foundation import NSDictionary
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QFileDialog, QApplication
from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtCore import Qt, QUrl, QTimer, QThread, pyqtSignal
from PyQt6.QtGui import QAction
from PyQt6.sip import isdeleted
from main import WallpaperWindow


class WallpaperSyncWorker(QThread):
    extracted_signal = pyqtSignal(str)
    status_signal = pyqtSignal(str)

    def __init__(self, mode, path=None, thumb_path=None):
        super().__init__()
        self.mode = mode
        self.path = path
        self.thumb_path = thumb_path

    def run(self):
        import time

        if self.mode == "extract":
            ffmpeg_bin = None
            for p in ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"]:
                if os.path.exists(p) and os.access(p, os.X_OK):
                    ffmpeg_bin = p
                    break
            if not ffmpeg_bin:
                self.status_signal.emit("ffmpeg not found, sync skipped")
                return
            thumb_path = self.thumb_path or os.path.expanduser("~/.kpaper_static.jpg")
            try:
                subprocess.run(
                    [ffmpeg_bin, '-y', '-i', self.path, '-ss', '0', '-vframes', '1', '-q:v', '2', thumb_path],
                    check=True,
                    capture_output=True
                )
                time.sleep(0.3)
                self.extracted_signal.emit(thumb_path)
            except Exception as e:
                self.status_signal.emit("failed to sync static frame")
                print(f"kpaper ffmpeg sync error: {e}")
        elif self.mode == "sync_dock":
            try:
                script = f'tell application "System Events" to set picture of every desktop to "{self.thumb_path}"'
                subprocess.run(['osascript', '-e', script], check=False, capture_output=True)
                subprocess.run(['killall', 'Dock'], check=False, capture_output=True)
                self.status_signal.emit("wallpaper synced")
            except Exception as e:
                self.status_signal.emit("failed to sync static frame")
                print(f"kpaper dock sync error: {e}")

class KPaperWindow(WallpaperWindow):
    def __init__(self, ktools):
        super().__init__(ktools)
        
        # flashes fix
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setStyleSheet("background-color: black;")
        
        kp = self.ktools.plugins.get("kpaper")
        screen = kp.get_target_screen_geometry() if kp and hasattr(kp, 'get_target_screen_geometry') else QApplication.primaryScreen().geometry()
        self.setGeometry(screen)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.video_widget = QVideoWidget(self)
        layout.addWidget(self.video_widget)
        
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.audio_output.setVolume(0.0)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoOutput(self.video_widget)
        # avfoundation leaks textures on infinite loop, seek to start instead
        self.player.mediaStatusChanged.connect(self._on_media_status)

    def _on_media_status(self, status):
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.player.setPosition(0)
            self.player.play()

class Plugin:
    def __init__(self, ktools):
        self.layer = "fixed"
        self.ktools = ktools
        self.name = "kpaper"
        
        self.workspace_center = NSWorkspace.sharedWorkspace().notificationCenter()
        self.workspace_center.addObserver_selector_name_object_(
            self, "handleSleep:", "NSWorkspaceWillSleepNotification", None
        )
        self.workspace_center.addObserver_selector_name_object_(
            self, "handleSleep:", "com.apple.screenIsLocked", None
        )
        self.workspace_center.addObserver_selector_name_object_(
            self, "handleWake:", "NSWorkspaceDidWakeNotification", None
        )
        self.workspace_center.addObserver_selector_name_object_(
            self, "handleWake:", "com.apple.screenIsUnlocked", None
        )
        
        self.plugin_dir = os.path.dirname(os.path.abspath(__file__))
        self.config_path = os.path.join(self.plugin_dir, "kpaper.json")
        self.config = {}
        self.widgets = []
        self.shell = None
        self._sync_workers = []

        self.screen_timer = QTimer()
        self.screen_timer.setSingleShot(True)
        self.screen_timer.timeout.connect(self.on_screen_changed)

        app = QApplication.instance()
        if app:
            app.screenAdded.connect(self._schedule_screen_update)
            app.screenRemoved.connect(self._schedule_screen_update)
            app.primaryScreenChanged.connect(self._schedule_screen_update)
            for s in app.screens():
                s.geometryChanged.connect(self._schedule_screen_update)
                s.availableGeometryChanged.connect(self._schedule_screen_update)

        try:
            from AppKit import NSNotificationCenter
            self.screen_notif_center = NSNotificationCenter.defaultCenter()
            self.screen_notif_center.addObserver_selector_name_object_(
                self, "handleScreenParams:", "NSApplicationDidChangeScreenParametersNotification", None
            )
        except Exception:
            pass
        
        self._load_config()
        self.load_config_and_run() 

    def get_actions(self): 
        return []

    def update_theme(self): 
        pass

    def unload(self):
        if hasattr(self, 'screen_timer') and self.screen_timer:
            self.screen_timer.stop()
            self.screen_timer = None

        app = QApplication.instance()
        if app:
            try:
                app.screenAdded.disconnect(self._schedule_screen_update)
            except Exception:
                pass
            try:
                app.screenRemoved.disconnect(self._schedule_screen_update)
            except Exception:
                pass
            try:
                app.primaryScreenChanged.disconnect(self._schedule_screen_update)
            except Exception:
                pass
            for s in app.screens():
                try:
                    s.geometryChanged.disconnect(self._schedule_screen_update)
                except Exception:
                    pass
                try:
                    s.availableGeometryChanged.disconnect(self._schedule_screen_update)
                except Exception:
                    pass

        try:
            if hasattr(self, 'screen_notif_center') and self.screen_notif_center:
                self.screen_notif_center.removeObserver_(self)
        except Exception:
            pass

        try:
            self.workspace_center.removeObserver_(self)
        except Exception: 
            pass

        for w in list(getattr(self, "_sync_workers", [])):
            try:
                if w.isRunning():
                    w.wait(500)
            except Exception:
                pass
        self._sync_workers = []

        self.unload_wallpaper()

        for w in self.widgets:
            try:
                w.hide()
                w.setParent(None) 
                w.close()
                w.deleteLater()
            except Exception: 
                pass
        self.widgets.clear()

        if hasattr(self, 'action'):
            try:
                self.action.triggered.disconnect()
                self.ktools.menu.removeAction(self.action)
            except Exception: 
                pass
                
        print("kpaper: unloaded and video resources freed")

    def _load_config(self):
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r", encoding='utf-8') as f:
                    self.config = json.load(f)
            except Exception:
                self.config = {"enabled": True}
        else:
            self.config = {"enabled": True}
            self._save_config()

    def _save_config(self):
        try:
            with open(self.config_path, "w", encoding='utf-8') as f:
                json.dump(self.config, f, ensure_ascii=False, indent=4)
        except Exception as e:
            print(f"kpaper: failed to save config {e}")

    def ensure_shell(self):
        if not self.shell:
            self.shell = KPaperWindow(self.ktools)
        return self.shell

    def spawn_widget(self, widget_class, interactive=True):
        try:
            widget = widget_class(self.ktools)
            widget._is_interactive = interactive 
            
            flags = Qt.WindowType.FramelessWindowHint
            if not interactive:
                flags |= Qt.WindowType.WindowDoesNotAcceptFocus
                widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            
            widget.setWindowFlags(flags)
            widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            widget.show()
            
            QTimer.singleShot(100, lambda w=widget: self._apply_widget_native_flags(w))
            
            self.widgets.append(widget)
            # remove destroyed widgets or self.widgets hoards zombies forever
            widget.destroyed.connect(lambda: self.widgets.remove(widget) if widget in self.widgets else None)
            return widget
        except Exception as e:
            print(f"kpaper error spawning: {e}")
            return None

    def _apply_widget_native_flags(self, widget):
        if widget is None or isdeleted(widget):
            return
        try:
            view_ptr = int(widget.winId())
            ns_view = objc.objc_object(c_void_p=view_ptr)
            window = ns_view.window()

            if window:
                is_interactive = getattr(widget, '_is_interactive', True)
                
                if is_interactive:
                    window.setLevel_(-2147483601) 
                    window.setIgnoresMouseEvents_(False)
                    window.setAcceptsMouseMovedEvents_(True)
                else:
                    window.setLevel_(-2147483622)
                    window.setIgnoresMouseEvents_(True)
                    window.setAcceptsMouseMovedEvents_(True)

                behavior = (NSWindowCollectionBehaviorCanJoinAllSpaces | 
                            NSWindowCollectionBehaviorStationary | 
                            NSWindowCollectionBehaviorIgnoresCycle)
                window.setCollectionBehavior_(behavior)

                window.setHasShadow_(False)
                window.setHidesOnDeactivate_(False)
                window.setCanHide_(False)

                if is_interactive:
                    window.setCollectionBehavior_(behavior | 128)
                    
        except Exception as e:
            print(f"kpaper native error: {e}")

    def toggle_wallpaper(self):
        is_enabled = self.config.get("enabled", True)
        new_state = not is_enabled
        
        if new_state:
            last_wall = self.config.get('last_wallpaper')
            if last_wall and os.path.exists(last_wall):
                shell = self.ensure_shell()
                new_src = QUrl.fromLocalFile(last_wall)
                if shell.player.source() != new_src:
                    shell.player.setSource(new_src)
                shell.show()
                shell.player.play()
                self.ktools.notify("live wallpaper: on")
            else:
                self.ktools.notify("no video selected")
                return
        else:
            self.unload_wallpaper()
            self.ktools.notify("live wallpaper: off")

        self.config["enabled"] = new_state
        self._save_config()

    def unload_wallpaper(self):
        if self.shell:
            print("kpaper: destructing player resources")
            self.shell.player.stop()
            self.shell.player.setVideoOutput(None) 
            self.shell.hide()
            self.shell.deleteLater()
            self.shell = None

    # pause instead of nuking player/window or macos desktop layer leaks 8mb per wake
    @objc.python_method
    def handleSleep_(self, notification):
        if self.shell and hasattr(self.shell, 'player'):
            self.shell.player.pause()

    @objc.python_method
    def handleWake_(self, notification):
        if self.shell and hasattr(self.shell, 'player') and self.config.get("enabled", True):
            self.shell.player.play()
        elif self.config.get("enabled", True) and not self.shell:
            QTimer.singleShot(2000, self.load_config_and_run)

    def load_config_and_run(self):
        if not self.config.get("enabled", True): return
        
        last_wall = self.config.get('last_wallpaper')
        if last_wall and os.path.exists(last_wall):
            shell = self.ensure_shell()
            new_src = QUrl.fromLocalFile(last_wall)
            if shell.player.source() != new_src:
                shell.player.setSource(new_src)
            shell.setGeometry(self.get_target_screen_geometry())
            shell.show()
            shell.player.play()

    def get_target_screen_geometry(self):
        screens = QApplication.screens()
        idx = self.config.get("monitor_index", 0)
        if idx < len(screens):
            return screens[idx].geometry()
        return QApplication.primaryScreen().geometry()

    def _schedule_screen_update(self, *args):
        if hasattr(self, 'screen_timer') and self.screen_timer:
            self.screen_timer.start(250)

    import objc
    @objc.python_method
    def handleScreenParams_(self, notification=None):
        self._schedule_screen_update()

    def on_screen_changed(self):
        screens = QApplication.screens()
        if not screens:
            return

        app = QApplication.instance()
        if app:
            for s in screens:
                try:
                    s.geometryChanged.disconnect(self._schedule_screen_update)
                    s.availableGeometryChanged.disconnect(self._schedule_screen_update)
                except Exception:
                    pass
                s.geometryChanged.connect(self._schedule_screen_update)
                s.availableGeometryChanged.connect(self._schedule_screen_update)

        current_idx = self.config.get("monitor_index", 0)
        if current_idx >= len(screens):
            self.config["monitor_index"] = 0
            self._save_config()

        target_geom = self.get_target_screen_geometry()

        if self.shell:
            self.shell.setGeometry(target_geom)
            if hasattr(self.shell, 'video_widget') and self.shell.video_widget:
                self.shell.video_widget.setGeometry(0, 0, target_geom.width(), target_geom.height())

        alive_widgets = []
        for w in self.widgets:
            try:
                from PyQt6.sip import isdeleted
                if isdeleted(w):
                    continue
                if hasattr(w, "on_screen_changed"):
                    w.on_screen_changed(target_geom)
                else:
                    target_x = target_geom.x() + (target_geom.width() - w.width()) // 2
                    target_y = target_geom.y() + (target_geom.height() - w.height()) // 2
                    w.move(target_x, target_y)
                alive_widgets.append(w)
            except Exception:
                pass
        self.widgets = alive_widgets

    def change_monitor(self):
        screens = QApplication.screens()
        if not screens: return
        
        current_idx = self.config.get("monitor_index", 0)
        next_idx = (current_idx + 1) % len(screens)
        self.config["monitor_index"] = next_idx
        self._save_config()
        
        screen_name = screens[next_idx].name()
        self.ktools.notify(f"monitor changed: {screen_name}")
        
        target_geom = self.get_target_screen_geometry()
        
        if self.shell:
            self.shell.setGeometry(target_geom)
            
        alive_widgets = []
        for w in self.widgets:
            try:
                w.move(target_geom.x() + (target_geom.width() - w.width()) // 2, 
                       target_geom.y() + (target_geom.height() - w.height()) // 2)
                alive_widgets.append(w)
            except RuntimeError:
                pass
        self.widgets = alive_widgets

    def select_video_wallpaper(self):
        file_path, _ = QFileDialog.getOpenFileName(None, "Select Video", "", "Videos (*.mp4 *.mov)")
        if file_path:
            try:
                self.config["last_wallpaper"] = file_path
                self._save_config()
                
                self.ktools.notify("applying wallpaper...")
                QTimer.singleShot(100, lambda: self.apply_wallpaper(file_path))
            except Exception as e: 
                self.ktools.notify("error saving config")
                print(f"kpaper config error: {e}")

    def _on_sync_worker_finished(self, worker):
        if worker in self._sync_workers:
            self._sync_workers.remove(worker)
        worker.deleteLater()

    def _on_frame_extracted(self, thumb_path):
        try:
            workspace = NSWorkspace.sharedWorkspace()
            file_url = NSURL.fileURLWithPath_(thumb_path)
            options = NSDictionary.dictionary()
            for screen in NSScreen.screens():
                workspace.setDesktopImageURL_forScreen_options_error_(file_url, screen, options, None)
        except Exception as e:
            print(f"kpaper workspace wallpaper error: {e}")

        dock_worker = WallpaperSyncWorker("sync_dock", thumb_path=thumb_path)
        self._sync_workers.append(dock_worker)
        dock_worker.status_signal.connect(self.ktools.notify)
        dock_worker.finished.connect(lambda w=dock_worker: self._on_sync_worker_finished(w))
        dock_worker.start()

    def apply_wallpaper(self, path):
        shell = self.ensure_shell()
        new_src = QUrl.fromLocalFile(path)
        if shell.player.source() != new_src:
            shell.player.setSource(new_src)
        shell.show()
        shell.player.play()

        thumb_path = os.path.expanduser("~/.kpaper_static.jpg")
        extract_worker = WallpaperSyncWorker("extract", path=path, thumb_path=thumb_path)
        self._sync_workers.append(extract_worker)
        extract_worker.extracted_signal.connect(self._on_frame_extracted)
        extract_worker.status_signal.connect(self.ktools.notify)
        extract_worker.finished.connect(lambda w=extract_worker: self._on_sync_worker_finished(w))
        extract_worker.start()
