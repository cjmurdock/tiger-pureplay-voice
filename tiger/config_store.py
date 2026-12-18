"""Reading and safely saving config.json, plus the small files Tiger shares with the
Settings window (status.json and tiger_request.json).

Saving is shared by the Settings window and Tiger's own voice commands, so it:
  * re-reads the file and changes only the settings it was asked to change,
  * keeps the previous version as config.backup.json,
  * writes to a temporary file first and then swaps it in, so a crash or power cut never
    leaves a half-written config.json behind.

Pure Python with no Windows dependencies, so it can be tested anywhere.
"""
import json
import os
import sys
import time

CONFIG = "config.json"
BACKUP = "config.backup.json"
STATUS = "status.json"
REQUEST = "tiger_request.json"

MUTEX_NAME = "Local\\TigerVoiceControl"   # held by a listening Tiger (see app.main)

DELETE = object()   # pass as a value to update_config() to remove that setting


class ConfigError(Exception):
    pass


def config_path(base_dir):
    return os.path.join(base_dir, CONFIG)


def _parse(text, name=CONFIG):
    try:
        cfg = json.loads(text)
    except ValueError as e:
        line = getattr(e, "lineno", None)
        where = f" on line {line}" if line else ""
        raise ConfigError(f"{name} has a mistake{where} ({getattr(e, 'msg', e)}). "
                          f"Fix it, or copy {BACKUP} over it.") from None
    if not isinstance(cfg, dict):
        raise ConfigError(f"{name} should start with {{ and end with }}.")
    return cfg


def load_config(base_dir):
    path = config_path(base_dir)
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        raise ConfigError(f"Can't read {path}: {e}") from None
    return _parse(text)


def config_mtime(base_dir):
    try:
        return os.stat(config_path(base_dir)).st_mtime_ns
    except OSError:
        return None


def get(cfg, path, default=None):
    """get(cfg, "voice.name") -> value, or default if any part is missing."""
    cur = cfg
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _set(cfg, path, value):
    parts = path.split(".")
    cur = cfg
    for part in parts[:-1]:
        if not isinstance(cur.get(part), dict):
            cur[part] = {}
        cur = cur[part]
    if value is DELETE:
        cur.pop(parts[-1], None)
    else:
        cur[parts[-1]] = value


def _write_atomic(path, text):
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    # On Windows the swap can fail for a moment if another program is reading the file.
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            time.sleep(0.05)


def update_config(base_dir, changes):
    """Apply {"voice.name": "Linda", "carry_yards.Iron7": 160, ...} to config.json.

    Everything else in the file is kept as it is. Returns the new config dict.
    Raises ConfigError (and writes nothing) if the current file can't be read.
    """
    path = config_path(base_dir)
    with open(path, "r", encoding="utf-8-sig") as f:
        old_text = f.read()
    cfg = _parse(old_text)
    for key, value in changes.items():
        _set(cfg, key, value)
    new_text = json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"
    if new_text == old_text:
        return cfg
    try:
        _write_atomic(os.path.join(base_dir, BACKUP), old_text)
    except OSError:
        pass   # a missing backup shouldn't stop the save
    _write_atomic(path, new_text)
    return cfg


# ---------- status.json (written by Tiger, read by the Settings window) ----------
def _running_file():
    """Where the running Tiger says which folder it's in (shared by every copy on this PC)."""
    root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(root, "TigerVoice", "running.json")


def same_folder(a, b):
    return bool(a and b) and os.path.normcase(os.path.realpath(a)) == \
        os.path.normcase(os.path.realpath(b))


def write_status(base_dir, status):
    status = dict(status, updated=time.time(), pid=os.getpid())
    try:
        _write_atomic(os.path.join(base_dir, STATUS), json.dumps(status, indent=2))
    except OSError:
        pass
    try:
        path = _running_file()
        if status.get("running"):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _write_atomic(path, json.dumps({"base_dir": os.path.abspath(base_dir),
                                            "pid": status["pid"], "updated": status["updated"]}))
        elif same_folder((_read_json(path) or {}).get("base_dir"), base_dir):
            os.remove(path)
    except OSError:
        pass


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def tiger_running_elsewhere(base_dir):
    """If the Tiger that's running is a different copy from this folder, its folder ("" if it
    can't tell which, e.g. an older Tiger). None if no Tiger runs, or it's this one."""
    if not tiger_is_running(base_dir):
        return None
    st = read_status(base_dir)
    here = bool(st and st.get("running") and time.time() - st.get("updated", 0) < 8)
    info = _read_json(_running_file()) or {}
    fresh = time.time() - info.get("updated", 0) < 8
    if fresh and info.get("base_dir"):
        return None if same_folder(info["base_dir"], base_dir) else info["base_dir"]
    return None if here else ""


def has_speech_model(base_dir, cfg=None):
    """True if this copy has the speech model Tiger needs (setup.bat downloads it)."""
    model = (cfg or {}).get("vosk_model") or os.path.join("models", "vosk-model-small-en-us-0.15")
    if not os.path.isabs(model):
        model = os.path.join(base_dir, model)
    return os.path.isdir(model)


def read_status(base_dir):
    try:
        with open(os.path.join(base_dir, STATUS), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ---------- tiger_request.json (written by the Settings window, handled by Tiger) ----------
def send_request(base_dir, action, **data):
    _write_atomic(os.path.join(base_dir, REQUEST), json.dumps(dict(data, action=action)))


def take_request(base_dir):
    """Return and remove a pending request from the Settings window, or None."""
    path = os.path.join(base_dir, REQUEST)
    try:
        with open(path, "r", encoding="utf-8") as f:
            req = json.load(f)
    except (OSError, ValueError):
        return None
    try:
        os.remove(path)
    except OSError:
        pass
    return req if isinstance(req, dict) else None


def tiger_is_running(base_dir):
    """True if a listening Tiger holds its single-instance lock, or status.json is fresh."""
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenMutexW.restype = ctypes.c_void_p
        h = k32.OpenMutexW(0x00100000, False, MUTEX_NAME)    # SYNCHRONIZE
        if h:
            k32.CloseHandle(h)
            return True
    st = read_status(base_dir)
    return bool(st and st.get("running") and time.time() - st.get("updated", 0) < 8)

def launch_tiger(base_dir):
    """Start Tiger minimized in its own window (run_tiger.bat). The window title must be
    quoted for "start": unquoted, "start Tiger" opens the tiger\\ folder in Explorer instead."""
    import subprocess
    bat = os.path.join(base_dir, "run_tiger.bat")
    if sys.platform != "win32" or not os.path.exists(bat):
        return False
    subprocess.Popen(f'cmd /c start "Tiger" /min "{bat}"', cwd=base_dir,
                     creationflags=0x08000000)     # CREATE_NO_WINDOW (for cmd itself)
    return True
