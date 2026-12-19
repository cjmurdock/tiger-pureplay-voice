"""Which monitors this PC has, and which one is the "main" (Pureplay) and "side" screen."""
import sys


def monitors():
    """[{"name": r"\\\\.\\DISPLAY1", "x", "y", "w", "h", "primary": bool, "label"}]"""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                    ("szDevice", wintypes.WCHAR * 32)]

    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass
    out = []
    Proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                              ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, hdc, rect, data):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            out.append({"name": info.szDevice, "x": r.left, "y": r.top,
                        "w": r.right - r.left, "h": r.bottom - r.top,
                        "primary": bool(info.dwFlags & 1), "handle": int(hmon)})
        return True

    user32.EnumDisplayMonitors(None, None, Proc(cb), 0)
    for i, m in enumerate(out, 1):
        m["label"] = (f"Screen {i}: {m['w']}x{m['h']}" + (" (Windows main display)" if m["primary"] else "")
                      + "  " + m["name"].replace("\\\\.\\", ""))
    return out


def monitor_of_window(title):
    """The monitor showing the window with this exact title (e.g. "Pureplay"), or None."""
    if sys.platform != "win32":
        return None
    import ctypes
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, title)
    if not hwnd:
        return None
    hmon = user32.MonitorFromWindow(hwnd, 2)       # MONITOR_DEFAULTTONEAREST
    return next((m for m in monitors() if m["handle"] == int(hmon)), None)


def pick(screen, side_name="", game_title="Pureplay", mons=None, game=None):
    """(monitor, "side"|"main") for where to show the steps; monitor may be None (no info)."""
    mons = monitors() if mons is None else mons
    if not mons:
        return None, "main"
    main = game if game is not None else (monitor_of_window(game_title) or
                                          next((m for m in mons if m["primary"]), mons[0]))
    if screen == "side":
        others = [m for m in mons if m["name"] != main["name"]]
        chosen = next((m for m in others if m["name"] == side_name), None) or (others[0] if others else None)
        if chosen:
            return chosen, "side"
    return main, "main"


def has_side_screen(mons=None):
    mons = monitors() if mons is None else mons
    return len(mons) > 1
