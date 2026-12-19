"""Spielfenster und Mauszeiger abfragen (nur lesen, keine Eingaben ans Spiel)."""

import ctypes
from ctypes import wintypes


def cursor_pos():
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def poe_window():
    """PoE im Vordergrund? -> dict(left, top, width, height) des Spielbereichs."""
    u32 = ctypes.windll.user32
    hwnd = u32.GetForegroundWindow()
    if not hwnd:
        return None
    n = u32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    u32.GetWindowTextW(hwnd, buf, n + 1)
    if not buf.value.strip().lower().startswith("path of exile"):
        return None
    rc = wintypes.RECT()
    u32.GetClientRect(hwnd, ctypes.byref(rc))
    pt = wintypes.POINT(0, 0)
    u32.ClientToScreen(hwnd, ctypes.byref(pt))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    if w < 200 or h < 200:
        return None
    return {"left": pt.x, "top": pt.y, "width": w, "height": h}
