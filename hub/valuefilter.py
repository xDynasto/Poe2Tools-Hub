"""Wert-Lootfilter = NeverSink-Filter + Aufwertung wertvoller Items.

Basis ist immer der vom Hub installierte NeverSink-Filter (unverändert, alle seine Regeln).
Davor setzt der Hub eigene Blöcke für Items, die laut poe.ninja mindestens X Exalted wert
sind. Da im Lootfilter der erste passende Block gilt, bekommen genau diese Items die
Hub-Hervorhebung (und werden sicher gezeigt, auch wenn NeverSink sie ausblenden würde);
alles andere sieht exakt so aus wie bei NeverSink.

Die Datei landet unter festem Namen im Filterordner von PoE 2 (Standard "Hub Wert.filter").
Nach einem Update im Spiel den Filter neu laden (Reload-Knopf neben dem Filter-Dropdown).

Grenzen eines Lootfilters:
- Uniques lassen sich nur über Basistyp + Rarity Unique filtern, nicht über den Namen.
  Ein Basistyp wird aufgewertet, sobald EIN Unique darauf genug wert ist.
- Uncut Gems: Stufe über GemLevel. Andere Items mit "(Level N)" (z.B. Thaumaturgic Flux):
  Stufe nicht filterbar -> Basis wird aufgewertet, wenn irgendeine Stufe genug wert ist.
"""

import os
import re
import shutil
import time

import lootfilter

LEVEL_RE = re.compile(r"^(.*?)\s*\(Level (\d+)\)\s*$")
SOUNDS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds")
# Eigene Sounds je Basistyp (Datei aus hub/sounds, wird in den Filterordner kopiert).
# In hub_settings.json über "valuefilter_sounds" erweiterbar/überschreibbar.
CUSTOM_SOUNDS = {"Mirror of Kalandra": "Spiegel.mp3"}
SOUND_VOLUME = 300

# Stufen nach Wert in Exalted: (ab_ex, Name, Schrift, Text, Rahmen, Hintergrund, Sound, Effekt, Minimap)
TIERS = [
    (None, "T1 · ab 1 Divine", 45, "255 0 0 255", "255 0 0 255", "255 255 255 255", "6 300", "Red", "0 Red Star"),
    (50, "T2 · ab 50 ex", 42, "255 255 255 255", "255 255 255 255", "180 40 40 255", "1 300", "Red", "0 Red Diamond"),
    (10, "T3 · ab 10 ex", 40, "0 0 0 255", "0 0 0 255", "240 200 90 255", "2 250", "Yellow", "1 Yellow Circle"),
    (0, "T4 · ab Mindestwert", 36, "240 200 90 255", "240 200 90 255", "40 30 15 230", "2 200", "Yellow Temp", "2 Yellow Triangle"),
]


def target_file(cfg):
    name = re.sub(r'[\\/:*?"<>|]', "", cfg.get("valuefilter_name") or "Hub Wert").strip()
    return os.path.join(lootfilter.filter_dir(), f"{name}.filter")


def base_choices(cfg):
    """Filterdateien im PoE-Ordner, die als Basis taugen (ohne den Wert-Filter selbst)."""
    own = os.path.basename(target_file(cfg)).lower()
    try:
        names = [f[:-7] for f in os.listdir(lootfilter.filter_dir())
                 if f.lower().endswith(".filter") and f.lower() != own]
    except OSError:
        names = []
    return sorted(names, key=str.lower)


def base_file(cfg):
    """Gewählte Basis (valuefilter_base, Name ohne .filter); leer = vom Hub geladener NeverSink."""
    name = re.sub(r'[\\/:*?"<>|]', "", cfg.get("valuefilter_base") or "").strip()
    if name:
        return os.path.join(lootfilter.filter_dir(), f"{name}.filter")
    return lootfilter.target_file(cfg)


def _read(path):
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def read_base(cfg):
    """Text der Basis-Filterdatei oder None."""
    return _read(base_file(cfg))


def sounds(cfg):
    m = dict(CUSTOM_SOUNDS)
    m.update(cfg.get("valuefilter_sounds") or {})
    return {b: f for b, f in m.items() if f}


def install_sounds(cfg):
    """Sounddateien aus hub/sounds in den Filterordner kopieren (PoE sucht sie dort)."""
    done = {}
    for base, fn in sounds(cfg).items():
        src = os.path.join(SOUNDS_DIR, fn)
        dst = os.path.join(lootfilter.filter_dir(), fn)
        if os.path.isfile(src):
            if not os.path.isfile(dst) or os.path.getsize(dst) != os.path.getsize(src):
                shutil.copyfile(src, dst)
            done[base] = fn
        elif os.path.isfile(dst):   # Datei liegt schon direkt im Filterordner
            done[base] = fn
    return done


def known_bases(text):
    """Alle Basistypen im NeverSink-Text. PoE2 verweigert den GANZEN Filter, wenn ein
    BaseType == "…" auf keinen echten Basistyp passt (poe.ninja nennt z.B. "Thaumaturgic Flux",
    das Spiel kennt das so nicht). NeverSink gilt als Liste gültiger Namen."""
    names = set()
    for line in (text or "").splitlines():
        s = line.strip().lstrip("#").strip()
        if s.startswith("BaseType"):
            names.update(re.findall(r'"([^"]+)"', s))
    return names or None


def q(s):
    return '"' + s.replace('"', "") + '"'


def collect(prices, min_ex):
    """-> (items, info). items: {"plain": {base: ex}, "gems": {base: {lvl: ex}}, "uniques": {base: {...}}}"""
    with prices.lock:
        entries = list(prices.entries)
        ex = prices.unit.get("ex")
        div = prices.unit.get("div")
    if not ex:
        raise RuntimeError("kein Exalted-Kurs – Preise noch nicht geladen")
    if entries and not any(len(e) > 3 for e in entries):
        raise RuntimeError("alte Preisdaten ohne Kategorien – bitte Preise neu laden")
    limit = min_ex * ex
    gems, plain, uniques = {}, {}, {}
    for e in entries:
        lid, name, v = e[0], e[1], e[2]
        extra = e[3] if len(e) > 3 else {}
        if not name or v is None or v < limit:
            continue
        vex = v / ex
        if extra.get("unique"):
            base = extra.get("base")
            if base:
                u = uniques.setdefault(base, {"ex": 0, "names": []})
                u["ex"] = max(u["ex"], vex)
                u["names"].append(name)
            continue
        m = LEVEL_RE.match(name)
        if m and m.group(1).startswith("Uncut "):
            b, lvl = m.group(1), int(m.group(2))
            g = gems.setdefault(b, {})
            g[lvl] = max(g.get(lvl, 0), vex)
            continue
        base = extra.get("base") or (m.group(1) if m else name)
        plain[base] = max(plain.get(base, 0), vex)
    info = {"ex_per_div": (div / ex) if div else None, "limit_div": limit}
    return {"plain": plain, "gems": gems, "uniques": uniques}, info


def tier_of(vex, ex_per_div):
    for i, (lo, *_r) in enumerate(TIERS):
        lo = ex_per_div if lo is None else lo
        if lo is not None and vex >= lo:
            return i
    return len(TIERS) - 1


def style(i):
    _lo, _name, size, text, border, bg, sound, effect, icon = TIERS[i]
    out = [f"\tSetFontSize {size}", f"\tSetTextColor {text}", f"\tSetBorderColor {border}",
           f"\tSetBackgroundColor {bg}"]
    if sound:
        out.append(f"\tPlayAlertSound {sound}")
    out += [f"\tPlayEffect {effect}", f"\tMinimapIcon {icon}"]
    return out


def build(prices, base_text, min_ex=3.0, league="", known_text=None, custom=None, base_name="NeverSink"):
    """-> (text, anzahl, ausgelassen). base_text: Basis-Filter, der unverändert angehängt wird;
    Basistypen aus base_text (+ known_text) gelten als gültig, andere Namen werden ausgelassen.
    custom: {Basistyp: Sounddatei} – eigene Blöcke ganz oben, egal welcher Preis."""
    if not base_text:
        raise RuntimeError("Basis-Filter fehlt")
    known = known_bases(base_text + "\n" + (known_text or ""))
    custom = {b: f for b, f in (custom or {}).items() if known is None or b in known}
    data, info = collect(prices, min_ex)
    epd = info["ex_per_div"]
    skipped = []
    if known is not None:
        for key in ("plain", "gems", "uniques"):
            for base in list(data[key]):
                if base not in known:
                    v = data[key].pop(base)
                    ex = v if isinstance(v, (int, float)) else \
                        v["ex"] if "ex" in v else max(v.values())
                    names = v.get("names") if isinstance(v, dict) and "names" in v else None
                    skipped.append((ex, base + (f" (Unique: {', '.join(names)})" if names else "")))
        skipped.sort(reverse=True)
    ns_ver = re.search(r"^#\s*VERSION:\s*(\S+)", base_text, re.M)
    lines = [
        "# Poe2Tools Hub – Wert-Lootfilter (automatisch erzeugt, nicht von Hand ändern)",
        f"# Stand: {time.strftime('%Y-%m-%d %H:%M')} · Basis: {base_name} {ns_ver.group(1) if ns_ver else ''}".rstrip(),
        f"# Liga: {league or prices.league} · Preise: poe.ninja · aufgewertet ab {min_ex:g} Exalted",
        f"# 1 Divine = {epd:.0f} Exalted" if epd else "#",
    ]
    if skipped:
        lines.append(f"# Nicht aufgewertet ({len(skipped)}, Name ist kein bekannter Basistyp):")
        lines += [f"#   {b} · {v:.1f} ex" for v, b in skipped]
    lines += ["", "# ===== Hub-Aufwertung (vor der Basis, damit sie Vorrang hat) =====", ""]
    count = 0

    # Eigene Sounds (z.B. Mirror of Kalandra) – ganz oben, Stil wie T1, Ton aus Datei
    for base, fn in sorted(custom.items()):
        st = [l for l in style(0) if not l.strip().startswith("PlayAlertSound")]
        lines += [f"# Eigener Sound: {base}", "Show", f"\tBaseType == {q(base)}"] + st + \
                 [f'\tCustomAlertSound "{fn}" {SOUND_VOLUME}', ""]
        data["plain"].pop(base, None)

    # Normale Items (Währung, Fragmente, Runen, Essences, …) – nach Stufe gebündelt
    by_tier = {}
    for base, vex in data["plain"].items():
        by_tier.setdefault(tier_of(vex, epd), []).append((vex, base))
    for i in sorted(by_tier):
        items = sorted(by_tier[i], reverse=True)
        lines.append(f"# {TIERS[i][1]}: {len(items)} Items")
        lines.append("Show")
        lines.append("\tBaseType == " + " ".join(q(b) for _v, b in items))
        lines += style(i)
        lines.append("")
        count += len(items)

    # Uncut Gems je Stufe
    for base, lv in sorted(data["gems"].items()):
        for lvl, vex in sorted(lv.items(), reverse=True):
            i = tier_of(vex, epd)
            lines += [f"# {base} Stufe {lvl}: {vex:.1f} ex", "Show", f"\tGemLevel == {lvl}",
                      f"\tBaseType == {q(base)}"] + style(i) + [""]
            count += 1

    # Uniques über Basistyp
    by_tier = {}
    for base, u in data["uniques"].items():
        by_tier.setdefault(tier_of(u["ex"], epd), []).append((u["ex"], base, u["names"]))
    for i in sorted(by_tier):
        items = sorted(by_tier[i], reverse=True)
        lines.append(f"# Uniques {TIERS[i][1]}: " + ", ".join(n for _v, _b, ns in items for n in ns)[:3000])
        lines += ["Show", "\tRarity Unique", "\tBaseType == " + " ".join(q(b) for _v, b, _n in items)]
        lines += style(i) + [""]
        count += sum(len(ns) for _v, _b, ns in items)

    lines += [f"# ===== Ab hier: {base_name} unverändert =====", ""]
    return "\n".join(lines) + "\n" + base_text, count, skipped


def write(cfg, prices):
    """-> (pfad, anzahl, ausgelassen)"""
    path = base_file(cfg)
    base = _read(path)
    if not base:
        if cfg.get("valuefilter_base"):
            raise RuntimeError(f"Basis-Filter „{cfg['valuefilter_base']}“ nicht gefunden")
        raise RuntimeError("NeverSink-Filter fehlt – er ist die Basis des Wert-Filters. "
                           "Bitte oben unter „Lootfilter“ installieren.")
    ns = lootfilter.target_file(cfg)
    known_text = _read(ns) if os.path.normcase(ns) != os.path.normcase(path) else None
    os.makedirs(lootfilter.filter_dir(), exist_ok=True)
    text, count, skipped = build(prices, base, float(cfg.get("valuefilter_min_ex", 3)),
                                 known_text=known_text, custom=install_sounds(cfg),
                                 base_name=os.path.basename(path)[:-7])
    os.makedirs(lootfilter.filter_dir(), exist_ok=True)
    dest = target_file(cfg)
    tmp = dest + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, dest)
    return dest, count, skipped
