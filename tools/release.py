"""Baut die Release-Pakete des Poe2Tools Hub (nur Dateien, die weitergegeben werden dürfen).

Aufruf (mit der Hub-Runtime oder jedem Python 3.10+):
    python tools/release.py --repo BESITZER/PoE2Hub [--version 0.5.1] [--runtime PFAD] [--no-full]

Ergebnis in dist/:
    Poe2Tools-Hub-<v>.zip                  Komplettpaket für neue Nutzer: PoE2Hub.exe, hub/, runtime/, README.md
    Poe2Tools-Hub-update-<v>.zip           nur hub/ – daraus aktualisiert sich der Hub selbst
    Poe2Tools-Hub-update-<v>.zip.sha256    Prüfsumme, die der Updater verlangt

--version setzt VERSION und --repo setzt UPDATE_REPO in hub/version.py (vorher speichern!).
Danach das Release auf GitHub anlegen, z.B.:
    gh release create v<v> dist/Poe2Tools-Hub-<v>.zip dist/Poe2Tools-Hub-update-<v>.zip dist/Poe2Tools-Hub-update-<v>.zip.sha256

Persönliche Daten kommen NIE ins Paket: es wird nur eine feste Liste aufgenommen (WHITELIST),
alles andere im Ordner (Einstellungen, Preise, Logs, Debug-Bilder, gelernte Vorlagen,
runtime_pfad.txt, CLAUDE.md …) bleibt draußen. Zusätzlich prüft check_private() den
Paketinhalt auf Benutzername/Pfade.
"""

import argparse
import hashlib
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HUB = os.path.join(ROOT, "hub")
DIST = os.path.join(ROOT, "dist")
VERSION_PY = os.path.join(HUB, "version.py")

# Was ins Komplettpaket darf (relativ zum Projektordner). hub/ wird gefiltert kopiert.
WHITELIST_FILES = ["PoE2Hub.exe", "README.md", "launcher.c"]
HUB_SKIP_DIRS = {"__pycache__"}
HUB_SKIP_EXT = {".pyc", ".pyo", ".tmp", ".part", ".log"}
RUNTIME_SKIP_DIRS = {"__pycache__"}


def default_runtime():
    local = os.path.join(ROOT, "runtime")
    if os.path.isfile(os.path.join(local, "python.exe")):
        return local
    try:
        with open(os.path.join(ROOT, "runtime_pfad.txt"), encoding="utf-8-sig") as f:
            p = f.read().strip()
        if os.path.isfile(os.path.join(p, "python.exe")):
            return p
    except OSError:
        pass
    return None


def set_version(version=None, repo=None):
    with open(VERSION_PY, encoding="utf-8") as f:
        text = f.read()
    if version:
        text = re.sub(r'^VERSION = ".*"$', f'VERSION = "{version}"', text, flags=re.M)
    if repo is not None:
        text = re.sub(r'^UPDATE_REPO = ".*"$', f'UPDATE_REPO = "{repo}"', text, flags=re.M)
    with open(VERSION_PY, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    m = re.search(r'^VERSION = "(.+)"$', text, re.M)
    r = re.search(r'^UPDATE_REPO = "(.*)"$', text, re.M)
    return m.group(1), r.group(1)


def hub_files():
    for d, dirs, files in os.walk(HUB):
        dirs[:] = sorted(x for x in dirs if x not in HUB_SKIP_DIRS)
        for f in sorted(files):
            if os.path.splitext(f)[1].lower() in HUB_SKIP_EXT:
                continue
            full = os.path.join(d, f)
            yield full, os.path.relpath(full, ROOT).replace("\\", "/")


def runtime_files(rt):
    for d, dirs, files in os.walk(rt):
        dirs[:] = sorted(x for x in dirs if x not in RUNTIME_SKIP_DIRS)
        for f in sorted(files):
            full = os.path.join(d, f)
            yield full, "runtime/" + os.path.relpath(full, rt).replace("\\", "/")


def private_markers():
    """Begriffe, die nie im Paket stehen dürfen (Benutzername, Home-Pfad)."""
    user = os.environ.get("USERNAME") or os.path.basename(os.path.expanduser("~"))
    marks = {os.path.expanduser("~").lower(), ("\\users\\" + user + "\\").lower(),
             ("/users/" + user + "/").lower()}
    return [m for m in marks if len(m) > 8]


def check_private(entries):
    """Textdateien aus hub/ und die Wurzeldateien auf persönliche Pfade prüfen."""
    marks = private_markers()
    bad = []
    for full, arc in entries:
        if arc.startswith("runtime/") or not arc.endswith((".py", ".md", ".txt", ".json", ".c", ".cfg")):
            continue
        with open(full, encoding="utf-8", errors="ignore") as f:
            low = f.read().lower()
        bad += [f"{arc}: enthält '{m}'" for m in marks if m in low]
        if re.search(r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_", low, re.I):
            bad.append(f"{arc}: sieht nach einem GitHub-Token aus")
    if bad:
        raise SystemExit("Abbruch – persönliche Daten gefunden:\n  " + "\n  ".join(bad))


def write_zip(path, entries, prefix=""):
    tmp = path + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for full, arc in entries:
            z.write(full, prefix + arc)
    os.replace(tmp, path)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", help="GitHub-Repo BESITZER/NAME für Hub-Updates")
    ap.add_argument("--version", help="neue Versionsnummer, z.B. 0.5.1")
    ap.add_argument("--runtime", help="Python-Runtime fürs Komplettpaket (Standard: runtime/ bzw. runtime_pfad.txt)")
    ap.add_argument("--no-full", action="store_true", help="nur das Update-Zip bauen")
    a = ap.parse_args()

    if a.repo is not None and a.repo and not re.fullmatch(r"[\w.-]+/[\w.-]+", a.repo):
        raise SystemExit("--repo bitte als BESITZER/NAME angeben")
    version, repo = set_version(a.version, a.repo)
    if not repo:
        print("Hinweis: UPDATE_REPO ist leer – die Hubs deiner Freunde können sich dann nicht selbst "
              "aktualisieren. Mit --repo BESITZER/NAME setzen.")
    os.makedirs(DIST, exist_ok=True)

    hub = list(hub_files())
    check_private(hub)
    upd = os.path.join(DIST, f"Poe2Tools-Hub-update-{version}.zip")
    write_zip(upd, hub)
    with open(upd + ".sha256", "w", encoding="ascii", newline="\n") as f:
        f.write(f"{sha256(upd)}  {os.path.basename(upd)}\n")
    print(f"Update-Paket:  {upd} ({os.path.getsize(upd) / 1e6:.1f} MB, {len(hub)} Dateien)")

    if a.no_full:
        return
    rt = a.runtime or default_runtime()
    if not rt or not os.path.isfile(os.path.join(rt, "python.exe")):
        raise SystemExit("Python-Runtime nicht gefunden (--runtime PFAD angeben)")
    root = [(os.path.join(ROOT, f), f) for f in WHITELIST_FILES if os.path.isfile(os.path.join(ROOT, f))]
    check_private(root)
    full = os.path.join(DIST, f"Poe2Tools-Hub-{version}.zip")
    entries = root + hub + list(runtime_files(rt))
    print(f"Komplettpaket wird gebaut ({len(entries)} Dateien, dauert etwas) …")
    write_zip(full, entries, prefix="Poe2Tools-Hub/")
    print(f"Komplettpaket: {full} ({os.path.getsize(full) / 1e6:.0f} MB)")
    print(f"\nRelease anlegen:\n  gh release create v{version} \"{full}\" \"{upd}\" \"{upd}.sha256\" "
          f"--title \"Poe2Tools Hub {version}\"")


if __name__ == "__main__":
    sys.exit(main())
