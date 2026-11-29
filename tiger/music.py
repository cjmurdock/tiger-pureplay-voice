"""Music: control Spotify on this PC, and turn it down whenever someone needs to be heard.

Ducking ("music.duck_*" in config.json) lowers only Spotify's own volume in the Windows volume
mixer, never Pureplay's, and fades it back afterwards. The music keeps playing. It ducks:
  - as soon as the recogniser hears the wake word, so the command itself is easier to hear,
  - while Tiger is talking,
  - while a chosen sound channel (normally Pureplay's party voice chat) is making sound.

Play, pause, next and previous work through the Windows media keys, and "what song is this" reads
Spotify's window title, so they need no Spotify account setup. Playlists, shuffle and "like this
song" use Spotify's Web API (spotify_web.py), which needs a Spotify Premium account.

Windows only (Core Audio through pycaw). Elsewhere everything here quietly does nothing.
"""
import logging
import os
import subprocess
import sys
import threading
import time

log = logging.getLogger("tiger.music")

IS_WINDOWS = sys.platform == "win32"
SPOTIFY_EXE = "spotify.exe"
IDLE_TITLES = {"spotify", "spotify premium", "spotify free", ""}

DEFAULTS = {
    "enabled": False,           # off until turned on in Tiger Settings > Music
    "volume": 60,               # Spotify's level in the Windows mixer, percent
    "duck_to": 25,              # percent of the music volume while ducked
    "duck_on_wake_word": True,
    "duck_while_tiger_talks": True,
    "duck_for_chat": True,
    "chat_channel": "",         # sound_channels() key of Pureplay's voice chat ("" = not chosen)
    "chat_threshold": 0.04,     # peak level (0-1) that counts as someone talking
    "fade_down_s": 0.25,
    "fade_up_s": 1.2,
    "hold_s": 0.8,              # stay ducked this long after the last sound
    "spotify_client_id": "",
    "spotify_device": "",       # Spotify Connect device to play on ("" = this PC)
}


def settings(cfg):
    m = dict(DEFAULTS)
    m.update((cfg or {}).get("music") or {})
    return m


# ----------------------------------------------------------------------------- sound channels
def _com_init():
    if IS_WINDOWS:
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            pass


def _channel_key(session):
    """A name for an audio session that stays the same between runs: program + stream group."""
    exe = _process_name(session)
    ident = ""
    try:
        ident = session.Identifier or ""
    except Exception:
        pass
    group = ident.rsplit("%b", 1)[1] if "%b" in ident else ""
    return f"{exe}|{group}"


def _process_name(session):
    try:
        p = session.Process
        return p.name().lower() if p is not None else "system sounds"
    except Exception:
        return "unknown"


def _meter(session):
    from pycaw.pycaw import IAudioMeterInformation
    return session._ctl.QueryInterface(IAudioMeterInformation)


def sound_channels():
    """Every program playing through the default speakers, as dicts:
    {key, app, title, level (0-1 now), session}. Each program can have more than one channel
    (a game's voice chat is often separate from its other sound)."""
    if not IS_WINDOWS:
        return []
    from pycaw.pycaw import AudioUtilities
    out, seen = [], {}
    for s in AudioUtilities.GetAllSessions():
        key = _channel_key(s)
        n = seen[key] = seen.get(key, 0) + 1
        if n > 1:
            key = f"{key}#{n}"
        try:
            level = float(_meter(s).GetPeakValue())
        except Exception:
            level = 0.0
        try:
            title = s.DisplayName or ""
        except Exception:
            title = ""
        app = _process_name(s)
        if title.startswith("@"):        # a resource reference, not a readable name
            title = ""
        out.append({"key": key, "app": app, "title": title, "level": level, "session": s})
    return out


def describe_channel(ch, number=None):
    name = ch["app"].removesuffix(".exe")
    if ch["title"]:
        name += f" ({ch['title']})"
    if number:
        name += f", channel {number}"
    return name


# ----------------------------------------------------------------------------- Spotify, locally
def spotify_window_title():
    """Spotify's main window title: "Artist - Song" while playing, "Spotify Premium" when
    paused. None if Spotify isn't running."""
    if not IS_WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes
    import psutil
    pids = {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == SPOTIFY_EXE}
    if not pids:
        return None
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                found.append(buf.value)
        return True
    user32.EnumWindows(cb, 0)
    # The main window is the one with a real title (Spotify also has hidden helper windows,
    # some named "Spotify"). A playing title ("Artist - Song") wins over an idle one.
    real = [t for t in found if t.lower() not in ("default ime", "msctfime ui")
            and not t.startswith("GDI+")]
    for t in real:
        if " - " in t:
            return t
    for t in real:
        if t.lower() in IDLE_TITLES:
            return t
    return "" if found else None


def now_playing_from_title(title):
    """("Song", "Artist") from a playing Spotify window title, else None."""
    if not title or title.lower() in IDLE_TITLES or " - " not in title:
        return None
    artist, song = title.split(" - ", 1)
    return song.strip(), artist.strip()


def spotify_running():
    if not IS_WINDOWS:
        return False
    import psutil
    return any((p.info["name"] or "").lower() == SPOTIFY_EXE for p in psutil.process_iter(["name"]))


def spotify_installed():
    """True if the Spotify desktop app is installed (spotify.com installer or Microsoft Store).
    Without it, opening a spotify: link sends Windows to the Store, so check first."""
    if not IS_WINDOWS:
        return False
    if os.path.exists(os.path.join(os.environ.get("APPDATA", ""), "Spotify", "Spotify.exe")):
        return True
    packages = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages")
    try:
        if any(n.lower().startswith("spotifyab.spotifymusic_") for n in os.listdir(packages)):
            return True
    except OSError:
        pass
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"spotify\shell\open\command"))
        return True
    except OSError:
        return False


def start_spotify():
    """Open the Spotify app (minimized if Windows allows). Returns False if it isn't installed."""
    if not IS_WINDOWS or not spotify_installed():
        return False
    try:
        os.startfile("spotify:")
        return True
    except OSError:
        exe = os.path.join(os.environ.get("APPDATA", ""), "Spotify", "Spotify.exe")
        if os.path.exists(exe):
            subprocess.Popen([exe, "--minimized"])
            return True
    return False


VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}


def media_key(name):
    if not IS_WINDOWS:
        return
    import ctypes
    user32 = ctypes.windll.user32
    vk = VK[name]
    user32.keybd_event(vk, 0, 0x0001, 0)            # KEYEVENTF_EXTENDEDKEY
    user32.keybd_event(vk, 0, 0x0001 | 0x0002, 0)   # + KEYEVENTF_KEYUP


# ----------------------------------------------------------------------------- ducking
class Ducker:
    """Sets Spotify's mixer volume about 25 times a second: the music volume normally, a lower
    level while anything is ducking it. Runs on its own thread (Windows audio objects belong to
    the thread that made them)."""

    def __init__(self, get_cfg, speaker=None, on_message=None):
        self.get_cfg = get_cfg            # () -> the current config.json dict
        self.speaker = speaker
        self.on_message = on_message
        self._lock = threading.Lock()
        self._until = {}                  # reason -> time.monotonic() it ends
        self._current = None              # volume we last set (0-1)
        self._sessions = []               # Spotify's audio sessions
        self._chat = None                 # the voice-chat session being watched
        self._spotify_meters = []         # Spotify's level meters (is it making sound?)
        self._spotify_sound_at = 0.0      # last time Spotify made any sound
        self._last_scan = 0
        self.available = IS_WINDOWS
        self.error = None
        self.chat_active = False
        self.spotify_found = False
        self._stop = threading.Event()
        self._thread = None

    # --- reasons to duck (called from any thread)
    def hold(self, reason, seconds):
        with self._lock:
            self._until[reason] = max(self._until.get(reason, 0), time.monotonic() + seconds)

    def release(self, reason, after=0.0):
        with self._lock:
            if reason in self._until:
                self._until[reason] = min(self._until[reason], time.monotonic() + after)

    def on_wake_word(self):
        """The recogniser has just heard the wake word: duck while the command is spoken."""
        if settings(self.get_cfg()).get("duck_on_wake_word"):
            self.hold("listening", 6)

    def on_heard(self):
        """The recogniser finished a sentence: the command is over (Tiger's reply, if any,
        keeps the music down by itself)."""
        self.release("listening", after=0.6)

    def before_speech(self):
        """Called by the speaker just before Tiger talks: duck, and wait for the fade."""
        m = settings(self.get_cfg())
        if not (m["enabled"] and m["duck_while_tiger_talks"] and self._sessions):
            return
        self.hold("tiger", 30)            # released by after_speech()
        deadline = time.monotonic() + float(m["fade_down_s"]) + 0.15
        while time.monotonic() < deadline and not self.is_ducked_now():
            time.sleep(0.02)

    def after_speech(self):
        self.release("tiger", after=float(settings(self.get_cfg())["hold_s"]))

    def is_ducked_now(self):
        m = settings(self.get_cfg())
        if self._current is None:
            return True
        return self._current <= self._target(m, ducked=True) + 0.01

    # --- running
    def start(self):
        if not self.available or self._thread:
            return
        self._thread = threading.Thread(target=self._run, name="music-ducker", daemon=True)
        self._thread.start()

    def stop(self):
        """Put Spotify back at the music volume (on exit)."""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)

    def _target(self, m, ducked):
        base = max(0.0, min(1.0, float(m["volume"]) / 100))
        if ducked:
            return base * max(0.0, min(1.0, float(m["duck_to"]) / 100))
        return base

    def _ducked(self, m, now):
        with self._lock:
            active = {r for r, t in self._until.items() if t > now}
        if "tiger" in active and not m["duck_while_tiger_talks"]:
            active.discard("tiger")
        if "chat" in active and not m["duck_for_chat"]:
            active.discard("chat")
        return bool(active)

    def _scan(self, m):
        from pycaw.pycaw import AudioUtilities
        sessions, chat = [], None
        want = m.get("chat_channel") or ""
        seen = {}
        for s in AudioUtilities.GetAllSessions():
            name = _process_name(s)
            key = _channel_key(s)
            n = seen[key] = seen.get(key, 0) + 1
            if n > 1:
                key = f"{key}#{n}"
            if name == SPOTIFY_EXE:
                sessions.append(s)
            elif want and key == want:
                chat = s
        self._sessions = sessions
        self._spotify_meters = []
        for s in sessions:
            try:
                self._spotify_meters.append(_meter(s))
            except Exception:
                pass
        self._chat = _meter(chat) if chat is not None else None
        self.spotify_found = bool(sessions)

    def _set(self, level):
        for s in list(self._sessions):
            try:
                s.SimpleAudioVolume.SetMasterVolume(float(level), None)
            except Exception:
                self._last_scan = 0          # Spotify closed or restarted: look again
        self._current = level

    def _run(self):
        _com_init()
        try:
            import pycaw.pycaw  # noqa: F401
        except Exception as e:
            self.available = False
            self.error = ("Music control needs the pycaw package. Run setup.bat again "
                          f"(or: pip install pycaw). ({e})")
            if self.on_message:
                self.on_message(self.error)
            return
        tick = 0.04
        was_enabled = False
        while not self._stop.is_set():
            try:
                m = settings(self.get_cfg())
                now = time.monotonic()
                if not m["enabled"]:
                    if was_enabled and self._current is not None:
                        self._set(self._target(m, ducked=False))   # leave it at the music volume
                    was_enabled = False
                    self._current = None
                    time.sleep(0.5)
                    continue
                was_enabled = True
                if now - self._last_scan > 1:
                    self._last_scan = now
                    self._scan(m)
                    if self._current is not None and self._sessions:
                        self._set(self._current)    # a new Spotify session starts at full volume
                for meter in self._spotify_meters:
                    try:
                        if float(meter.GetPeakValue()) > 0.0005:
                            self._spotify_sound_at = now
                    except Exception:
                        self._last_scan = 0
                if self._chat is not None and m["duck_for_chat"]:
                    try:
                        level = float(self._chat.GetPeakValue())
                    except Exception:
                        level, self._last_scan = 0.0, 0
                    if level >= float(m["chat_threshold"]):
                        self.hold("chat", float(m["hold_s"]) + 0.7)
                    self.chat_active = level >= float(m["chat_threshold"])
                talking = self.speaker is not None and getattr(self.speaker, "talking", None) and \
                    self.speaker.talking.is_set()
                if talking:
                    self.hold("tiger", float(m["hold_s"]))
                ducked = self._ducked(m, now)
                target = self._target(m, ducked)
                if not self._sessions:
                    self._current = None
                elif self._current is None:
                    self._set(target)
                elif abs(self._current - target) > 0.002:
                    span = max(0.05, self._target(m, False) - self._target(m, True))
                    secs = float(m["fade_down_s"] if target < self._current else m["fade_up_s"])
                    step = span * tick / max(0.04, secs)
                    if target < self._current:
                        self._set(max(target, self._current - step))
                    else:
                        self._set(min(target, self._current + step))
            except Exception:
                log.exception("Music ducking failed")
                self._last_scan = 0
                time.sleep(1)
            time.sleep(tick)
        try:
            m = settings(self.get_cfg())
            if m["enabled"] and self._sessions:
                self._set(self._target(m, ducked=False))
        except Exception:
            pass

    def music_playing(self, within=1.5):
        """True if Spotify made any sound in the last `within` seconds."""
        return time.monotonic() - self._spotify_sound_at < within

    def snapshot(self):
        return {"available": self.available, "error": self.error,
                "music_playing": self.music_playing(),
                "spotify_found": self.spotify_found, "chat_watched": self._chat is not None,
                "chat_active": self.chat_active, "ducked": self._current is not None and
                self._ducked(settings(self.get_cfg()), time.monotonic())}
