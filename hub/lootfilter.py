"""NeverSink-Lootfilter automatisch aktuell halten.

Holt die gewählte Strictness/Style-Datei vom neuesten GitHub-Release
(NeverSinkDev/NeverSink-Filter-for-PoE2) und schreibt sie immer unter
demselben Namen in den Filterordner von PoE 2. Im Spiel bleibt der Filter
dadurch ausgewählt; nach einem Update reicht der Reload-Knopf neben dem
Filter-Dropdown (oder ein Neustart des Spiels).
"""

import ctypes
import os
import re
import urllib.request

import gh
import settings

REPO = "NeverSinkDev/NeverSink-Filter-for-PoE2"
ALLOWED = ("https://raw.githubusercontent.com/NeverSinkDev/NeverSink-Filter-for-PoE2/",)
VERSION_RE = re.compile(r"^#\s*VERSION:\s*(\S+)", re.M)


def documents_dir():
    """Echter Dokumente-Ordner (auch wenn er auf OneDrive umgeleitet ist)."""
    try:
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD),
                        ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]
        fid = GUID(0xFDD39AD0, 0x238F, 0x46AF,
                   (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
        p = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None,
                                                      ctypes.byref(p)) == 0:
            path = p.value
            ctypes.windll.ole32.CoTaskMemFree(p)
            return path
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "Documents")


def filter_dir():
    return os.path.join(documents_dir(), "My Games", "Path of Exile 2")


def repo_path(strictness, style):
    if not style:
        return f"NeverSink's filter 2 - {strictness}.filter"
    return f"(STYLE) {style.upper()}/NeverSink's filter 2 - {strictness} ({style.lower()}) .filter"


def target_file(cfg):
    name = re.sub(r'[\\/:*?"<>|]', "", cfg.get("filter_file_name") or "NeverSink Hub").strip()
    return os.path.join(filter_dir(), f"{name}.filter")


def read_version_text(text):
    m = VERSION_RE.search(text[:4000])
    return m.group(1) if m else None


def installed_version(cfg):
    try:
        with open(target_file(cfg), encoding="utf-8", errors="replace") as f:
            head = f.read(4000)
        ver = read_version_text(head)
        kind = re.search(r"^#\s*TYPE:\s*(\S+)", head, re.M)
        style = re.search(r"^#\s*STYLE:\s*(\S+)", head, re.M)
        return ver, (kind.group(1) if kind else None), (style.group(1) if style else None)
    except FileNotFoundError:
        return None, None, None


def check(cfg):
    """-> dict(local, remote, tag, needs_update, reason)"""
    rel = gh.latest_release(REPO)
    local, kind, style = installed_version(cfg)
    want_style = (cfg.get("filter_style") or "DEFAULT").upper()
    changed = (kind and kind.upper() != cfg["filter_strictness"].upper()) or \
              (style and style.upper() != want_style)
    needs = local is None or changed or gh.newer(rel["version"], local)
    reason = ("nicht installiert" if local is None else
              "Einstellung geändert" if changed else
              f"neue Version {rel['version']}" if needs else "aktuell")
    return {"local": local, "remote": rel["version"], "tag": rel["tag"],
            "needs_update": needs, "reason": reason}


def install(cfg, tag):
    path = repo_path(cfg["filter_strictness"], cfg.get("filter_style", ""))
    url = gh.raw_url(REPO, tag, path)
    if not url.startswith(ALLOWED):
        raise RuntimeError("unerwartete Download-Adresse")
    req = urllib.request.Request(url, headers={"User-Agent": gh.UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read()
    text = data.decode("utf-8", errors="replace")
    ver = read_version_text(text)
    if not ver or "Show" not in text:
        raise RuntimeError("Download sieht nicht nach einem Lootfilter aus")
    os.makedirs(filter_dir(), exist_ok=True)
    dest = target_file(cfg)
    tmp = dest + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)
    settings.state_set("filter_installed", {"version": ver, "tag": tag, "file": dest})
    return ver, dest
