"""Updater für den Hub selbst (öffentliche GitHub-Releases, ohne Token).

Ein Release enthält u. a. das Asset  Poe2Tools-Hub-update-<version>.zip  (nur der Ordner hub\\)
und  Poe2Tools-Hub-update-<version>.zip.sha256 . Ablauf:
1) check(): neuestes Release abfragen, mit version.VERSION vergleichen.
2) install(): Zip laden (nur von github.com / objects.githubusercontent.com), SHA-256 prüfen,
   nach hub_neu\\ entpacken, prüfen (hub.py + version.py vorhanden, Version passt),
   hub\\ -> hub_alt\\ umbenennen, hub_neu\\ -> hub\\. Bei Fehlern wird hub_alt zurückgeholt.
3) restart(): PoE2Hub.exe ohne sichtbares Fenster neu starten, sobald sich der laufende Hub beendet hat.

Einstellungen, Preise, Logs und gelernte Vorlagen liegen neben hub\\ und bleiben erhalten.
Die Python-Runtime und PoE2Hub.exe werden nicht angefasst (ändern sich selten; dafür
gibt es das Komplettpaket).
"""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import zipfile

import gh
import version
from settings import HUB_DIR, ROOT_DIR

ALLOWED = ("https://github.com/", "https://objects.githubusercontent.com/",
           "https://release-assets.githubusercontent.com/")
ASSET_RE = re.compile(r"^(?:Poe2Tools-Hub|PoE2Hub)-update-(.+)\.zip$")


def repo():
    return (version.UPDATE_REPO or "").strip()


def check():
    """-> dict(local, remote, needs_update, asset, sha_url) oder None ohne Repo."""
    r = repo()
    if not r:
        return None
    rel = gh.latest_release(r)
    asset = next((n for n in rel["assets"] if ASSET_RE.match(n)), None)
    return {"local": version.VERSION, "remote": rel["version"], "tag": rel["tag"],
            "needs_update": bool(asset) and gh.newer(rel["version"], version.VERSION),
            "asset": rel["assets"].get(asset) if asset else None,
            "sha_url": rel["assets"].get(asset + ".sha256") if asset else None}


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def install(info, log=print, progress=None):
    if not info or not info.get("asset"):
        raise RuntimeError("kein Update-Paket im Release gefunden")
    if not info.get("sha_url"):
        raise RuntimeError("Prüfsumme (.sha256) fehlt im Release – Update abgebrochen")
    tmp_dir = os.path.join(ROOT_DIR, "update_tmp")
    shutil.rmtree(tmp_dir, ignore_errors=True)
    os.makedirs(tmp_dir)
    try:
        zpath = gh.download(info["asset"], os.path.join(tmp_dir, "update.zip"), ALLOWED,
                            progress=progress)
        spath = gh.download(info["sha_url"], os.path.join(tmp_dir, "update.sha256"), ALLOWED)
        with open(spath, encoding="utf-8") as f:
            want = f.read().split()[0].strip().lower()
        got = _sha256(zpath)
        if got != want:
            raise RuntimeError("Prüfsumme stimmt nicht – Download beschädigt oder manipuliert")

        new_dir = os.path.join(ROOT_DIR, "hub_neu")
        shutil.rmtree(new_dir, ignore_errors=True)
        with zipfile.ZipFile(zpath) as z:
            for n in z.namelist():                       # nur hub/… und keine Pfad-Tricks
                p = n.replace("\\", "/")
                if not p.startswith("hub/") or ".." in p.split("/") or os.path.isabs(p):
                    raise RuntimeError(f"unerwarteter Inhalt im Update: {n}")
            z.extractall(tmp_dir)
        shutil.move(os.path.join(tmp_dir, "hub"), new_dir)
        vfile = os.path.join(new_dir, "version.py")
        if not (os.path.isfile(os.path.join(new_dir, "hub.py")) and os.path.isfile(vfile)):
            raise RuntimeError("Update unvollständig")
        with open(vfile, encoding="utf-8") as f:
            m = re.search(r'VERSION\s*=\s*"([^"]+)"', f.read())
        if not m or m.group(1) != info["remote"]:
            raise RuntimeError("Versionsnummer im Update passt nicht zum Release")

        old_dir = os.path.join(ROOT_DIR, "hub_alt")
        shutil.rmtree(old_dir, ignore_errors=True)
        os.rename(HUB_DIR, old_dir)
        try:
            os.rename(new_dir, HUB_DIR)
        except OSError:
            os.rename(old_dir, HUB_DIR)                  # zurückrollen
            raise
        log(f"[update] Hub {info['local']} → {info['remote']} installiert (alte Version in hub_alt)")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# Läuft in einem eigenen pythonw-Prozess (ohne Fenster): wartet, bis der alte Hub beendet ist,
# gibt dem Starter eine Sekunde (nur eine Instanz erlaubt) und startet PoE2Hub.exe neu.
_RESTART_CODE = """
import ctypes, os, sys, time
k = ctypes.windll.kernel32
k.OpenProcess.restype = ctypes.c_void_p
h = k.OpenProcess(0x00100000, False, int(sys.argv[2]))
if h:
    k.WaitForSingleObject(ctypes.c_void_p(h), 15000)
time.sleep(1)
os.startfile(sys.argv[1])
"""


def restart():
    """PoE2Hub.exe neu starten, sobald sich dieser Hub beendet hat."""
    exe = os.path.join(ROOT_DIR, "PoE2Hub.exe")
    subprocess.Popen([sys.executable, "-c", _RESTART_CODE, exe, str(os.getpid())], cwd=ROOT_DIR,
                     creationflags=0x08000000)   # CREATE_NO_WINDOW
