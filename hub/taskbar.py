"""Taskleiste: eigenes Symbol + richtiges Anheften.

Ohne das zeigt die Taskleiste das Fenster als "pythonw.exe" mit Tk-Feder, und Anheften
merkt sich Python statt PoE2Hub.exe (bzw. das exe-Standardsymbol, da die exe kein Symbol hat).
Lösung:
- eigene AppUserModelID für den Prozess -> eigener Taskleisten-Knopf
- Fenstereigenschaften RelaunchCommand/-Icon/-DisplayName -> "An Taskleiste anheften"
  startet später PoE2Hub.exe und zeigt hub/icons/hub.ico
- Fenstersymbol per iconbitmap
"""

import ctypes
import os
import uuid
from ctypes import wintypes

APP_ID = "xDynasto.Poe2ToolsHub"
NAME = "Poe2Tools Hub"
HUB_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(HUB_DIR)
ICON = os.path.join(HUB_DIR, "icons", "hub.ico")
EXE = os.path.join(ROOT_DIR, "PoE2Hub.exe")

VT_LPWSTR = 31
FMTID = "{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"
PID_ID, PID_RELAUNCH_CMD, PID_RELAUNCH_ICON, PID_RELAUNCH_NAME = 5, 2, 3, 4


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, s):
        u = uuid.UUID(s)
        super().__init__(u.time_low, u.time_mid, u.time_hi_version,
                         (ctypes.c_ubyte * 8)(*u.bytes[8:]))


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort), ("pwsz", ctypes.c_wchar_p), ("pad", ctypes.c_void_p)]


def set_process_id():
    """Vor dem ersten Fenster aufrufen."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def _set_window_props(hwnd, props):
    store = ctypes.c_void_p()
    iid = GUID("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")   # IPropertyStore
    hr = ctypes.windll.shell32.SHGetPropertyStoreForWindow(
        wintypes.HWND(hwnd), ctypes.byref(iid), ctypes.byref(store))
    if hr != 0 or not store:
        raise OSError(f"SHGetPropertyStoreForWindow: {hr:#x}")
    vtbl = ctypes.cast(ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0],
                       ctypes.POINTER(ctypes.c_void_p))
    SetValue = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY),
                                  ctypes.POINTER(PROPVARIANT))(vtbl[6])
    Commit = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vtbl[7])
    Release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
    try:
        for pid, value in props:   # Relaunch-Werte vor der ID setzen (Vorgabe von Windows)
            key = PROPERTYKEY(GUID(FMTID), pid)
            pv = PROPVARIANT(VT_LPWSTR, 0, 0, 0, value, None)
            hr = SetValue(store, ctypes.byref(key), ctypes.byref(pv))
            if hr != 0:
                raise OSError(f"SetValue({pid}): {hr:#x}")
        Commit(store)
    finally:
        Release(store)


def setup_window(root, log=None):
    """Symbol setzen und das Fenster mit PoE2Hub.exe verknüpfen."""
    try:
        if os.path.isfile(ICON):
            root.iconbitmap(default=ICON)
    except Exception as e:
        log and log(f"[taskleiste] Symbol: {e}")
    # Erst wenn das Fenster wirklich auf dem Bildschirm ist, gibt es das endgültige Handle
    root.after(300, lambda: _link(root, log))


def _link(root, log, tries=10):
    try:
        if not root.winfo_ismapped() and tries > 0:
            root.after(300, lambda: _link(root, log, tries - 1))
            return
        hwnd = ctypes.windll.user32.GetAncestor(wintypes.HWND(root.winfo_id()), 2)  # GA_ROOT
        props = []
        if os.path.isfile(EXE):
            props.append((PID_RELAUNCH_CMD, f'"{EXE}"'))
            props.append((PID_RELAUNCH_NAME, NAME))
            if os.path.isfile(ICON):
                props.append((PID_RELAUNCH_ICON, f"{ICON},0"))
        props.append((PID_ID, APP_ID))
        _set_window_props(hwnd, props)
        log and log(f"[taskleiste] verknüpft mit {os.path.basename(EXE) if len(props) > 1 else 'Python'} "
                    f"(Fenster {hwnd})")
    except Exception as e:
        log and log(f"[taskleiste] Anheften-Infos: {e}")
