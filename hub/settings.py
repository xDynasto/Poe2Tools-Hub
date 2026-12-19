"""Einstellungen des Poe2Tools Hub (hub_settings.json neben diesem Ordner)."""

import json
import os
import threading

HUB_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(HUB_DIR)               # Ordner mit PoE2Hub.exe (z.B. Dokumente\PoE2Hub)
SETTINGS_FILE = os.path.join(ROOT_DIR, "hub_settings.json")
STATE_FILE = os.path.join(ROOT_DIR, "hub_state.json")

DEFAULTS = {
    # Lootfilter
    "filter_enabled": True,
    "filter_strictness": "3-STRICT",      # 0-SOFT .. 6-UBER-PLUS-STRICT
    "filter_style": "",                   # "" = Standard, sonst z.B. "darkmode", "cobalt", "vaal"
    "filter_file_name": "NeverSink Hub",  # Name im Spiel-Dropdown (Datei: <Name>.filter)
    # Exiled Exchange 2
    "ee2_enabled": True,
    "ee2_autostart": True,
    "ee2_auto_install": True,             # neue Version automatisch installieren, falls EE2 sie nicht selbst holt
    "ee2_exe": "",                        # leer = automatisch suchen
    # Runeshape Overlay
    "runeshape_enabled": True,
    "runeshape_autostart": True,
    "runeshape_dir": "",                  # leer = automatisch (Dokumente\RuneshapeOverlay\...)
    # Hover-Preischeck (Ritual Favours & alles mit Tooltip)
    "hover_enabled": True,
    "hover_hotkey": "<ctrl>+r",
    "hover_seconds": 6,                   # so lange bleibt das Preis-Label sichtbar
    "hover_auto": True,                   # Preis automatisch beim Hovern in Inventar/Truhe (nicht Ritual-Favours)
    "essence_auto": True,                 # Essence-Preise automatisch beim Hovern über Essence-Monster
    # Allgemein
    "league": "",                         # leer = aktuelle Challenge-League (poe.ninja)
    "update_check_hours": 3,
    "stream_visible": True,               # Overlays in Discord/OBS sichtbar (False = ausblenden)
}

FILTER_STRICTNESS = ["0-SOFT", "1-REGULAR", "2-SEMI-STRICT", "3-STRICT", "4-VERY-STRICT",
                     "5-UBER-STRICT", "6-UBER-PLUS-STRICT"]
FILTER_STYLES = ["", "aura", "cobalt", "darkmode", "mythic", "nebula", "sunprism", "vaal", "zen"]

_lock = threading.Lock()


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _write(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def load():
    s = dict(DEFAULTS)
    s.update(_read(SETTINGS_FILE))
    if not os.path.exists(SETTINGS_FILE):
        _write(SETTINGS_FILE, s)          # Vorlage zum Bearbeiten anlegen
    return s


def save(s):
    with _lock:
        _write(SETTINGS_FILE, s)


def state_get(key, default=None):
    return _read(STATE_FILE).get(key, default)


def state_set(key, value):
    with _lock:
        st = _read(STATE_FILE)
        st[key] = value
        _write(STATE_FILE, st)
