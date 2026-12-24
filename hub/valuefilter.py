"""Wert-Lootfilter = NeverSink-Filter + Aufwertung wertvoller Items, billige ausgeblendet.

Basis ist immer der vom Hub installierte NeverSink-Filter (unverändert, alle seine Regeln).
Davor setzt der Hub eigene Blöcke für Items, die laut poe.ninja mindestens X Exalted wert
sind. Da im Lootfilter der erste passende Block gilt, bekommen genau diese Items die
Hub-Hervorhebung (und werden sicher gezeigt, auch wenn NeverSink sie ausblenden würde);
Danach folgen Hide-Blöcke für alle Items, die laut poe.ninja WENIGER als X Exalted wert sind
(abschaltbar: "valuefilter_hide_below": false in hub_settings.json). Alles ohne Preis (Rares,
Gold, Waystones, unbekannte Items …) sieht exakt so aus wie bei NeverSink.
Ausnahme: nicht-unique Items der Klassen in ALWAYS_SHOW (Amulette) werden immer gezeigt.

Die Datei landet unter festem Namen im Filterordner von PoE 2 (Standard "Hub Wert.filter").
Nach einem Update im Spiel den Filter neu laden (Reload-Knopf neben dem Filter-Dropdown).

Grenzen eines Lootfilters:
- Uniques lassen sich nur über Basistyp + Rarity Unique filtern, nicht über den Namen.
  Ein Basistyp wird aufgewertet, sobald EIN Unique darauf genug wert ist.
- Uncut Gems: Stufe über GemLevel. Bei anderen Items mit "(Level N)" (Thaumaturgic Flux)
  gehört die Stufe im Spiel zum Basistyp-Namen.
- Ausgeblendet wird vorsichtig: Stapel nur, solange der ganze Stapel unter dem Mindestwert
  liegt; ein Unique-Basistyp nur, wenn ALLE gelisteten Uniques darauf billig sind (auch
  corrupted; nur doppelt corrupted oder mit Vaal-Unique-Mod bleibt wie im Basis-Filter).
"""

import math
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
# Itemklassen, deren normale, magische und seltene Items immer gezeigt werden, auch wenn die
# Basis sie ausblendet. In hub_settings.json über "valuefilter_always_show" änderbar ([] = aus).
ALWAYS_SHOW = ["Amulets"]
ALWAYS_SHOW_STYLE = ["\tSetFontSize 40", "\tSetBorderColor 120 180 255 255",
                     "\tSetBackgroundColor 20 30 50 235"]
RARITIES = ["Normal", "Magic", "Rare", "Unique"]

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
        base = extra.get("base") or name
        plain[base] = max(plain.get(base, 0), vex)
    info = {"ex_per_div": (div / ex) if div else None, "limit_div": limit}
    return {"plain": plain, "gems": gems, "uniques": uniques}, info


def collect_cheap(prices, min_ex):
    """Items unter dem Mindestwert -> {"stack": {base: ex}, "single": {base: ex},
    "tablets": {base: ex}, "gems": {base: {lvl: ex}}, "uniques": {base: ex}}.
    Es zählt immer der höchste bekannte Preis; ohne Preis wird nichts ausgeblendet."""
    with prices.lock:
        entries = list(prices.entries)
        ex = prices.unit.get("ex")
    if not ex:
        raise RuntimeError("kein Exalted-Kurs – Preise noch nicht geladen")
    out = {"stack": {}, "single": {}, "tablets": {}, "gems": {}, "uniques": {}}
    for e in entries:
        name, v = e[1], e[2]
        extra = e[3] if len(e) > 3 else {}
        if not name or not v:
            continue
        m = LEVEL_RE.match(name)
        if "unique" in extra:                      # Stash-Kategorien: Uniques und Tablets
            kind, base, v = "uniques" if extra["unique"] else "tablets", extra.get("base"), extra.get("base_max")
            if not base or not v:                  # Preisdaten aus älterer Hub-Version
                continue
        elif m and m.group(1).startswith("Uncut "):
            g = out["gems"].setdefault(m.group(1), {})
            lvl = int(m.group(2))
            g[lvl] = max(g.get(lvl, 0), v / ex)
            continue
        else:
            kind = "single" if extra.get("type") == "LineageSupportGems" else "stack"
            base = name
        out[kind][base] = max(out[kind].get(base, 0), v / ex)
    for kind in ("stack", "single", "tablets", "uniques"):
        out[kind] = {b: x for b, x in out[kind].items() if x < min_ex}
    out["gems"] = {b: {l: x for l, x in lv.items() if x < min_ex} for b, lv in out["gems"].items()}
    return out


def hide_blocks(cheap, min_ex, known, skip=()):
    """-> (zeilen, anzahl). Hide-Blöcke für Items unter dem Mindestwert."""
    def ok(b):
        return b not in skip and (known is None or b in known)

    def names(bases):
        return "\tBaseType == " + " ".join(q(b) for b in sorted(bases))

    lines, count = [], 0

    def add(title, conds, bases):
        nonlocal count
        if bases:
            lines.extend([f"# {title}: {len(bases)} Items", "Hide", *conds, names(bases), ""])
            count += len(bases)

    # Stapelbares: erst ab so vielen Stück zeigen, dass der Stapel den Mindestwert erreicht
    by_n = {}
    for b, x in cheap["stack"].items():
        if ok(b):
            by_n.setdefault(max(2, math.ceil(min_ex / x - 1e-9)), []).append(b)
    for n in sorted(by_n):
        add(f"Stapel unter {n} Stück", [f"\tStackSize < {n}"], by_n[n])
    add("Lineage-Gems", [], [b for b in cheap["single"] if ok(b)])
    add("Tablets", ["\tRarity Normal Magic Rare"], [b for b in cheap["tablets"] if ok(b)])
    for b, lv in sorted(cheap["gems"].items()):
        if ok(b):
            for lvl in sorted(lv):
                lines.extend([f"# {b} Stufe {lvl}: {lv[lvl]:.1f} ex", "Hide", f"\tGemLevel == {lvl}",
                              f"\tBaseType == {q(b)}", ""])
                count += 1
    add("Unique-Basistypen", ["\tTwiceCorrupted False", "\tHasVaalUniqueMod False", "\tRarity Unique"],
        [b for b in cheap["uniques"] if ok(b)])
    return lines, count


def _non_unique(line):
    """Rarity-Zeile -> passende Seltenheiten ohne Unique."""
    ops = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b,
           ">=": lambda a, b: a >= b}
    words = line.replace('"', " ").split()[1:]
    if words and words[0] in ops:
        ref = RARITIES.index(words[1].capitalize())
        return [r for i, r in enumerate(RARITIES[:3]) if ops[words[0]](i, ref)]
    return [r for r in RARITIES[:3] if r.lower() in {w.lower() for w in words}]


def show_classes(text, classes):
    """Vor jeden Hide-Block der Basis, der nicht-unique Items dieser Klassen träfe, einen
    Show-Block mit denselben Bedingungen setzen. So bleiben die Hervorhebungen der Basis
    erhalten, nur das Ausblenden entfällt. -> (text, anzahl eingefügter Blöcke)"""
    if not classes:
        return text, 0
    lines = text.splitlines()
    out, count = [], 0
    for i, line in enumerate(lines):
        if re.match(r"Hide\b", line):
            conds, rar, hit, cont = [], RARITIES[:3], list(classes), False
            bases, has_class = "", False
            for l in lines[i + 1:]:
                s = l.strip()
                if re.match(r"(Show|Hide|Minimal)\b", s):
                    break
                if not s or s.startswith("#") or re.match(r"(Set|Play|Minimap|Custom|Disable|Enable)", s):
                    continue
                word = s.split()[0]
                if word == "Continue":
                    cont = True
                elif word == "Rarity":
                    rar = [r for r in rar if r in _non_unique(s)]
                elif word == "Class":
                    has_class = True
                    vals = [v.lower() for v in re.findall(r'"([^"]+)"', s) or s.split()[1:]]
                    exact = "==" in s.split('"')[0]
                    hit = [c for c in hit if any(v == c.lower() if exact else v in c.lower() for v in vals)]
                else:
                    conds.append("\t" + s)
                    if word == "BaseType":
                        bases += s.lower()
            if bases and not has_class:   # z.B. Gem-Blöcke: nur wenn die Klasse im Namen steckt
                hit = [c for c in hit if c.lower().rstrip("s") in bases]
            if rar and hit and not cont:
                out += ["Show # Hub: immer zeigen", "\tRarity " + " ".join(rar),
                        "\tClass == " + " ".join(q(c) for c in hit)] + conds + ALWAYS_SHOW_STYLE + [""]
                count += 1
        out.append(line)
    return "\n".join(out) + "\n", count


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


def build(prices, base_text, min_ex=3.0, league="", known_text=None, custom=None, base_name="NeverSink",
          hide_below=True, always_show=()):
    """-> (text, anzahl, ausgelassen, ausgeblendet). base_text: Basis-Filter, der angehängt wird (nur always_show ergänzt);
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

    # Alles unter dem Mindestwert ausblenden (nach den Show-Blöcken: die haben Vorrang)
    hidden = 0
    if hide_below:
        block, hidden = hide_blocks(collect_cheap(prices, min_ex), min_ex, known,
                                    skip=custom)
        lines += [f"# ===== Ausgeblendet: laut poe.ninja unter {min_ex:g} Exalted =====", ""] + block

    base_text, shown = show_classes(base_text, always_show)
    extra = f", dazu immer gezeigt (nicht unique): {', '.join(always_show)}" if shown else " unverändert"
    lines += [f"# ===== Ab hier: {base_name}{extra} =====", ""]
    return "\n".join(lines) + "\n" + base_text, count, skipped, hidden


def write(cfg, prices):
    """-> (pfad, anzahl, ausgelassen, ausgeblendet)"""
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
    text, count, skipped, hidden = build(prices, base, float(cfg.get("valuefilter_min_ex", 3)),
                                 known_text=known_text, custom=install_sounds(cfg),
                                 base_name=os.path.basename(path)[:-7],
                                 hide_below=cfg.get("valuefilter_hide_below", True),
                                 always_show=cfg.get("valuefilter_always_show", ALWAYS_SHOW))
    os.makedirs(lootfilter.filter_dir(), exist_ok=True)
    dest = target_file(cfg)
    tmp = dest + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, dest)
    return dest, count, skipped, hidden
