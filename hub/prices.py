"""Preise von poe.ninja (PoE2 Economy API) mit Cache.

Wichtig: Die Exchange-Übersicht liefert pro Zeile nur eine ID (oft ein Kürzel
wie "alch" oder "perfect-chaos-orb"); Namen stehen nur für wenige Kern-Währungen
in core.items. Darum gleichen wir gegen Name UND ID ab und pflegen eine
Alias-Tabelle für die kurzen Kürzel.
"""

import difflib
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request

from settings import ROOT_DIR

BASE = "https://poe.ninja/poe2/api/economy"
EXCHANGE_TYPES = ["Currency", "Fragments", "Abyss", "UncutGems", "LineageSupportGems",
                  "Essences", "SoulCores", "Idols", "Runes", "Ritual", "Expedition",
                  "Delirium", "Breach", "Verisium", "Forgemarks"]
STASH_TYPES = ["UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks",
               "UniqueCharms", "UniqueJewels", "UniqueSanctumRelics", "UniqueTablets",
               "PrecursorTablets"]
CACHE_FILE = os.path.join(ROOT_DIR, "hub_prices_cache.json")
REFRESH_MIN = 30
UA = "poe2tools-hub/1.0 (personal desktop use)"

# Kurze poe.ninja-IDs -> Anzeigename im Spiel
ALIASES = {
    "alch": "Orb of Alchemy", "aug": "Orb of Augmentation", "regal": "Regal Orb",
    "gcp": "Gemcutter's Prism", "vaal": "Vaal Orb", "transmute": "Orb of Transmutation",
    "annul": "Orb of Annulment", "mirror": "Mirror of Kalandra", "chance": "Orb of Chance",
    "artificers": "Artificer's Orb", "bauble": "Glassblower's Bauble",
    "whetstone": "Blacksmith's Whetstone", "scrap": "Armourer's Scrap",
    "wisdom": "Scroll of Wisdom", "etcher": "Arcanist's Etcher",
    "chaos": "Chaos Orb", "exalted": "Exalted Orb", "divine": "Divine Orb",
}


def norm(s):
    s = str(s).lower().replace("’", "'").replace("`", "'")
    return re.sub(r"[^a-z0-9]", "", s)


def slug_to_name(slug):
    if slug in ALIASES:
        return ALIASES[slug]
    words = slug.replace("_", "-").split("-")
    small = {"of", "the", "and", "in"}
    out = [w if (i and w in small) else w.capitalize() for i, w in enumerate(words)]
    return " ".join(out)   # Apostrophe fehlen (Kopecs), der Abgleich über norm() ignoriert sie


def _http_json(path, params=None):
    url = f"{BASE}/{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


class Prices:
    def __init__(self, league=""):
        self.lock = threading.Lock()
        self.cfg_league = league
        self.league = league
        self.values = {}      # norm-Schlüssel -> Wert in Primärwährung
        self.names = {}       # norm-Schlüssel -> Anzeigename
        self.unit = {}        # ex / c / div -> Wert in Primärwährung
        self.updated = 0.0
        self.entries = []     # Rohdaten [id, name, wert, {type, cat, base, unique}]
        self.status = "noch keine Preise"

    # ------------------------------------------------------------------ laden
    def load_cache(self):
        try:
            with open(CACHE_FILE, encoding="utf-8") as f:
                c = json.load(f)
            self._apply(c["entries"], c["league"], c["ts"])
            return time.time() - c["ts"] < REFRESH_MIN * 60
        except Exception:
            return False

    def refresh(self, log=print):
        self.status = "lade Preise..."
        try:
            league = self.cfg_league
            if not league:
                lg = _http_json("leagues")
                league = lg[0]["id"] if isinstance(lg[0], dict) else lg[0]
            entries = []          # [id/slug, name|None, wert]
            for t in EXCHANGE_TYPES:
                try:
                    d = _http_json("exchange/current/overview", {"league": league, "type": t})
                    core = d.get("core") or {}
                    id2name, id2cat = {}, {}
                    for lst in (core.get("items") or [], d.get("items") or []):
                        for it in lst:
                            if isinstance(it, dict) and it.get("id") is not None:
                                id2name[str(it["id"])] = it.get("name") or it.get("text")
                                id2cat[str(it["id"])] = it.get("category")
                    for ln in d.get("lines") or []:
                        if ln.get("primaryValue") is None:
                            continue
                        lid = str(ln.get("id"))
                        # 4. Feld: Zusatzinfos für den Wert-Lootfilter (valuefilter.py)
                        entries.append([lid, id2name.get(lid), float(ln["primaryValue"]),
                                        {"type": t, "cat": id2cat.get(lid)}])
                except Exception as e:
                    log(f"[preise] {t}: {e}")
                time.sleep(0.4)
            base_max = {}         # (unique?, Basistyp) -> höchster Preis aller Zeilen dieser Basis
            for t in STASH_TYPES:
                try:
                    d = _http_json("stash/current/item/overview", {"league": league, "type": t})
                    best, base = {}, {}
                    for ln in d.get("lines") or []:
                        if ln.get("primaryValue") is not None and ln.get("baseType"):
                            k = (t.startswith("Unique"), ln["baseType"])
                            base_max[k] = max(base_max.get(k, 0), float(ln["primaryValue"]))
                        if ln.get("corrupted") or ln.get("primaryValue") is None or not ln.get("name"):
                            continue
                        v = float(ln["primaryValue"])
                        best[ln["name"]] = min(v, best.get(ln["name"], v))
                        base[ln["name"]] = ln.get("baseType")
                    entries += [[None, n, v, {"type": t, "base": base.get(n), "unique": t.startswith("Unique")}]
                                for n, v in best.items()]
                except Exception as e:
                    log(f"[preise] {t}: {e}")
                time.sleep(0.4)
            # Fürs Ausblenden im Wert-Filter zählt das teuerste Item (auch corrupted) auf der Basis
            for e in entries:
                if "unique" in e[3]:
                    e[3]["base_max"] = base_max.get((e[3]["unique"], e[3].get("base")))
            if not entries:
                raise RuntimeError("keine Daten erhalten")
            ts = time.time()
            self._apply(entries, league, ts)
            with open(CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump({"entries": entries, "league": league, "ts": ts}, f)
            log(f"[preise] {len(entries)} Einträge ({league})")
        except Exception as e:
            self.status = f"Preisfehler: {e}"
            log(f"[preise] Fehler: {e}")

    def _apply(self, entries, league, ts):
        values, names = {}, {}
        self.entries = entries
        for lid, name, v, *_extra in entries:
            disp = name or (slug_to_name(lid) if lid else None)
            for key in {norm(k) for k in (lid, name, disp, ALIASES.get(lid or "")) if k}:
                values.setdefault(key, v)
                names.setdefault(key, disp)

        def u(*keys):
            for k in keys:
                if norm(k) in values:
                    return values[norm(k)]
            return None

        unit = {"ex": u("Exalted Orb", "exalted"), "c": u("Chaos Orb", "chaos"),
                "div": u("Divine Orb", "divine")}
        with self.lock:
            self.values, self.names, self.unit = values, names, unit
            self.league, self.updated = league, ts
            self.status = f"{league} · Preise von {time.strftime('%H:%M', time.localtime(ts))}"

    # --------------------------------------------------------------- abfragen
    def lookup(self, text, cutoff=0.86, level=None):
        """Name -> (Anzeigename, Wert). Mit level (z.B. Uncut Gems, Thaumaturgic Flux)
        wird zuerst die passende Stufe gesucht. Unscharfe Treffer dürfen keine
        anderen Zahlen enthalten (sonst würde Level 19 zu Level 9 passen)."""
        base = norm(text)
        if len(base) < 3:
            return None, None
        keys = ([base + str(level)] if level else []) + [base]
        with self.lock:
            for key in keys:
                if key in self.values:
                    return self.names[key], self.values[key]
            for key in keys:
                want = re.findall(r"\d+", key)
                for m in difflib.get_close_matches(key, self.values.keys(), n=5, cutoff=cutoff):
                    if re.findall(r"\d+", m) == want:
                        return self.names[m], self.values[m]
        return None, None

    def convert(self, value):
        with self.lock:
            return {k: (value / v if v else None) for k, v in self.unit.items()}


def fmt(v):
    if v is None:
        return "?"
    if v >= 100000:
        return f"{v / 1000:.0f}k"
    if v >= 10000:
        return f"{v / 1000:.1f}k"
    if v >= 100:
        return f"{v:.0f}"      # kein Tausenderpunkt: "1.977" sah aus wie 1,977
    if v >= 10:
        return f"{v:.1f}"
    if v >= 1:
        return f"{v:.2f}"
    return f"{v:.3f}".rstrip("0").rstrip(".") if v >= 0.001 else "<0.001"
