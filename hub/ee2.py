"""Exiled Exchange 2: finden, starten, installieren und aktuell halten.

EE2 aktualisiert sich nach der Installation selbst (electron-updater). Der Hub
installiert es beim ersten Mal, zeigt die Version an und springt nur ein,
wenn die installierte Version hinter dem neuesten GitHub-Release liegt und
EE2 gerade nicht läuft (z.B. weil es lange nicht gestartet wurde).
Downloads nur vom offiziellen Repo Kvan7/Exiled-Exchange-2.
"""

import os
import subprocess
import tempfile

import gh

REPO = "Kvan7/Exiled-Exchange-2"
ALLOWED = ("https://github.com/Kvan7/Exiled-Exchange-2/releases/download/",
           "https://github.com/kvan7/exiled-exchange-2/releases/download/")
EXE_NAME = "Exiled Exchange 2.exe"
NO_WINDOW = 0x08000000


def _uninstall_entries():
    try:
        import winreg
    except ImportError:
        return []
    out = []
    roots = [(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
             (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
             (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall")]
    for root, path in roots:
        try:
            with winreg.OpenKey(root, path) as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    try:
                        with winreg.OpenKey(k, winreg.EnumKey(k, i)) as sk:
                            def val(n):
                                try:
                                    return winreg.QueryValueEx(sk, n)[0]
                                except OSError:
                                    return None
                            name = val("DisplayName") or ""
                            if name.lower().startswith("exiled exchange 2"):
                                out.append({"version": val("DisplayVersion"),
                                            "location": val("InstallLocation"),
                                            "icon": val("DisplayIcon")})
                    except OSError:
                        continue
        except OSError:
            continue
    return out


def find(cfg):
    """-> (exe_pfad oder None, version oder None)"""
    if cfg.get("ee2_exe") and os.path.isfile(cfg["ee2_exe"]):
        return cfg["ee2_exe"], None
    for e in _uninstall_entries():
        for cand in (os.path.join(e["location"] or "", EXE_NAME),
                     (e["icon"] or "").split(",")[0].strip('"')):
            if cand and os.path.isfile(cand):
                return cand, e["version"]
    default = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs",
                           "exiled-exchange-2", EXE_NAME)
    if os.path.isfile(default):
        return default, None
    return None, None


def is_running():
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE_NAME}", "/NH"],
                             capture_output=True, creationflags=NO_WINDOW).stdout
        out = out.decode("mbcs" if os.name == "nt" else "utf-8", errors="replace")
        return EXE_NAME.lower() in out.lower()
    except Exception:
        return False


def start(exe):
    subprocess.Popen([exe], cwd=os.path.dirname(exe), creationflags=0x00000008)  # DETACHED


def check(cfg):
    exe, local = find(cfg)
    rel = gh.latest_release(REPO)
    return {"exe": exe, "local": local, "remote": rel["version"], "tag": rel["tag"],
            "assets": rel["assets"], "installed": bool(exe),
            "needs_update": (not exe) or (local is not None and gh.newer(rel["version"], local))}


def install(info, progress=None):
    """Lädt den offiziellen Installer und installiert still (nur für den aktuellen Benutzer)."""
    ver = info["remote"]
    name = f"exiled-exchange-2-Setup-{ver}.exe"
    url = info["assets"].get(name) or \
        f"https://github.com/Kvan7/Exiled-Exchange-2/releases/download/{info['tag']}/{name}"
    dest = os.path.join(tempfile.gettempdir(), name)
    gh.download(url, dest, ALLOWED, progress=progress)
    r = subprocess.run([dest, "/S"], creationflags=NO_WINDOW)
    try:
        os.remove(dest)
    except OSError:
        pass
    if r.returncode != 0:
        raise RuntimeError(f"Installer beendet mit Code {r.returncode}")
    return ver
