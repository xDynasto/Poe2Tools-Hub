"""Essence-Preise: Maus auf ein Essence-Monster (Tooltip "The monster is imprisoned by
powerful Essences") -> Preis jeder Essence neben der Zeile + Summe.

Die Stufe wird getrennt geprüft (Lesser / normal / Greater / Perfect) und nur gegen
Essences DIESER Stufe abgeglichen. Fehlt das Stufenwort in der OCR oder ist es
unklar, wird nicht geraten, sondern "Stufe unklar" angezeigt.

Ablauf (schnell):
1) Lernen: Der erste Treffer läuft über die langsame OCR (scan). Dabei wird die feste
   Kopfzeile "The monster is imprisoned by powerful Essences" als Bildvorlage gespeichert
   (hub_essence_template.png/.json), dazu die Lage der Essence-Zeilen relativ zur Kopfzeile.
2) Danach sucht der EssenceWatcher alle ~0,1 s per Bildvergleich (matchTemplate, ohne OCR)
   nach dieser Kopfzeile im ganzen PoE-Fenster.
3) Gefunden -> zuerst Ergebnis-Cache (gleicher Tooltip schon gelesen?), sonst EINE OCR
   genau auf dem Tooltip-Ausschnitt.
"""

import difflib
import json
import os
import re
import threading
import time

import ocr
import settings

TIERS = ("lesser", "greater", "perfect")
TIER_LABEL = {"": "normal", "lesser": "Lesser", "greater": "Greater", "perfect": "Perfect"}
NAME_RE = re.compile(r"^(?:(Lesser|Greater|Perfect) )?Essence of (?:the )?(.+)$", re.I)
LINE_RE = re.compile(r"^(.*?)e?s{1,2}e?n[cs]e?o[fl](.+)$")      # tolerant: "esenceof", "essenceo1"

TEMPLATE_PNG = os.path.join(settings.ROOT_DIR, "hub_essence_template.png")
TEMPLATE_JSON = os.path.join(settings.ROOT_DIR, "hub_essence_template.json")
DEBUG_PNG = os.path.join(settings.ROOT_DIR, "debug_essence.png")

HIT_SCORE = 0.62        # matchTemplate-Wert, ab dem die Kopfzeile als gefunden gilt
BAND_SCORE = 0.85       # Cache: jede Essence-Zeile muss mindestens so gut übereinstimmen
SCALE = 0.5             # Suche in halber Auflösung


def norm(s):
    return re.sub(r"[^a-z]", "", str(s).lower().replace("’", "'"))


def build_index(prices):
    """{(stufe, element_norm): (anzeigename, wert)} aus der Preisliste"""
    idx = {}
    with prices.lock:
        items = list(prices.names.items())
        values = dict(prices.values)
    for key, name in items:
        m = NAME_RE.match(name or "")
        if not m:
            continue
        tier = (m.group(1) or "").lower()
        elem = norm(m.group(2))
        idx.setdefault((tier, elem), (name, values[key]))
    return idx


def parse_line(text):
    """OCR-Zeile -> (stufe|None, element_norm) oder None, wenn keine Essence-Zeile.
    stufe None = Stufenwort vorhanden, aber nicht sicher lesbar."""
    n = norm(text)
    if "imprisoned" in n or len(n) < 9:
        return None
    m = LINE_RE.match(n)
    if not m:
        return None
    pre, elem = m.group(1), m.group(2)
    if elem.startswith("the"):
        elem = elem[3:]
    if not elem:
        return None
    if pre == "":
        tier = ""
    elif pre in TIERS:
        tier = pre
    else:
        best = difflib.get_close_matches(pre, TIERS, n=1, cutoff=0.7)
        tier = best[0] if best else None
    return tier, elem


def match(idx, tier, elem):
    """-> (name, wert) oder (None, grund)"""
    if tier is None:
        return None, "Stufe unklar"
    cands = {e: v for (t, e), v in idx.items() if t == tier}
    if elem in cands:
        return cands[elem]
    m = difflib.get_close_matches(elem, cands.keys(), n=1, cutoff=0.75)
    if m:
        return cands[m[0]]
    return None, "nicht gelistet"


def read_rows(img, idx, ox=0, oy=0):
    """EINE OCR auf img. -> (rows, header_box). Koordinaten um (ox, oy) verschoben.
    header_box = (x0, y0, x1, y1) der Zeile "…imprisoned…" oder None."""
    import numpy as np
    rows, header, right = [], None, 0
    for box, text, _c in ocr.run(np.ascontiguousarray(img), native=True):
        bx = [p[0] + ox for p in box]
        by = [p[1] + oy for p in box]
        right = max(right, max(bx))
        if "imprison" in norm(text):
            hb = (int(min(bx)), int(min(by)), int(max(bx)), int(max(by)))
            if header is None or (hb[2] - hb[0]) > (header[2] - header[0]):
                header = hb
            continue
        p = parse_line(text)
        if not p:
            continue
        name, val = match(idx, *p)
        rows.append({"text": text, "tier": p[0], "x0": min(bx), "x1": max(bx),
                     "y0": min(by), "y1": max(by), "y": sum(by) / 4,
                     "name": name, "value": val if name else None,
                     "note": None if name else val})
    right = max([r["x1"] for r in rows], default=right)   # Labels direkt neben die Essence-Zeilen
    for r in rows:
        r["right"] = right
    return rows, header


def only_essence_color(rgb):
    """Nur blau-lila Text (Essence-Namen) behalten, Rest schwarz. Weiße Monster-Mods und die
    graue Kopfzeile fallen weg -> OCR liest weniger Zeilen (~3x schneller)."""
    import cv2
    import numpy as np
    r, g, b = (rgb[..., i].astype(np.int16) for i in range(3))
    mask = ((b > 140) & (b > r + 35) & (b > g + 35)).astype(np.uint8)
    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8))
    return np.where(mask[..., None] > 0, rgb, 0).astype(np.uint8)


def scan(shot, prices, idx=None, want_header=False):
    """Langsamer Weg (ohne gelernte Vorlage). shot: Bildausschnitt (RGB).
    -> Liste von dicts (Koordinaten im Ausschnitt); leer, wenn kein Essence-Tooltip.
    Mit want_header=True -> (rows, header_box)."""
    import cv2
    import numpy as np
    idx = idx or build_index(prices)
    h = shot.shape[0]
    # 1) schneller Vorab-Check in halber Auflösung
    small = cv2.resize(shot, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    pre = ocr.run(np.ascontiguousarray(small))
    marks = [b for b, t, _c in pre if "essen" in norm(t) or "imprison" in norm(t)]
    if not marks:
        return ([], None) if want_header else []
    # 2) Tooltip-Bereich in voller Auflösung lesen (genaue Stufenwörter)
    xs = [p[0] * 2 for b in marks for p in b]
    ys = [p[1] * 2 for b in marks for p in b]
    pad_x, pad_y = int(0.25 * h), int(0.06 * h)
    x0, x1 = max(0, int(min(xs)) - pad_x), min(shot.shape[1], int(max(xs)) + pad_x)
    y0, y1 = max(0, int(min(ys)) - pad_y), min(h, int(max(ys)) + pad_y)
    rows, header = read_rows(shot[y0:y1, x0:x1], idx, x0, y0)
    return (rows, header) if want_header else rows


# ---------------------------------------------------------------------------
# Schneller Weg: gelernte Kopfzeile + Ergebnis-Cache
# ---------------------------------------------------------------------------
def to_gray(rgb):
    import cv2
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)


class Detector:
    """Findet die Kopfzeile des Essence-Tooltips per Bildvergleich (ohne OCR)."""

    def __init__(self, log=print):
        self.log = log
        self.tpl = None          # Graustufen, halbe Auflösung
        self.layout = None       # dict, Maße in Bruchteilen der Fensterhöhe H
        self._scaled = (None, None)
        self.load()

    def ready(self):
        return self.tpl is not None and self.layout is not None

    def load(self):
        try:
            import cv2
            import numpy as np
            with open(TEMPLATE_JSON, encoding="utf-8") as f:
                layout = json.load(f)
            with open(TEMPLATE_PNG, "rb") as f:
                tpl = cv2.imdecode(np.frombuffer(f.read(), np.uint8), cv2.IMREAD_GRAYSCALE)
            if tpl is not None and tpl.shape[0] >= 4 and tpl.shape[1] >= 20:
                self.tpl, self.layout = tpl, layout
        except (OSError, ValueError):
            pass

    def forget(self):
        self.tpl = self.layout = None
        self._scaled = (None, None)
        for p in (TEMPLATE_PNG, TEMPLATE_JSON):
            try:
                os.remove(p)
            except OSError:
                pass

    def learn(self, gray_full, header, rows, H, rgb=None):
        """gray_full: Graustufen (Fensterkoordinaten), header/rows ebenfalls in Fensterkoordinaten."""
        import cv2
        if not header or not rows:
            return False
        hx0, hy0, hx1, hy1 = header
        p = max(2, int(0.002 * H))
        g = gray_full[max(0, hy0 - p):hy1 + p, max(0, hx0 - p):hx1 + p]
        tpl = cv2.resize(g, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)
        if tpl.shape[0] < 4 or tpl.shape[1] < 20:
            return False
        ox, oy = max(0, hx0 - p), max(0, hy0 - p)       # Bezugspunkt = Ecke der Vorlage
        below = sum(r["y"] for r in rows) / len(rows) > (hy0 + hy1) / 2
        rx0 = min([r["x0"] for r in rows] + [hx0])
        rx1 = max([r["x1"] for r in rows] + [hx1])
        ry0 = min([r["y0"] for r in rows] + [hy0])
        ry1 = max([r["y1"] for r in rows] + [hy1])
        line = max(r["y1"] - r["y0"] for r in rows)
        extra = 4 * line + 0.02 * H                     # Platz für weitere Essence-Zeilen
        layout = {
            "H": H,
            "x0": (rx0 - ox) / H - 0.10, "x1": (rx1 - ox) / H + 0.10,
            "y0": (ry0 - oy - (0 if below else extra)) / H - 0.01,
            "y1": (ry1 - oy + (extra if below else 0)) / H + 0.01,
        }
        try:
            ok, buf = cv2.imencode(".png", tpl)
            with open(TEMPLATE_PNG, "wb") as f:
                f.write(buf.tobytes())
            with open(TEMPLATE_JSON, "w", encoding="utf-8") as f:
                json.dump(layout, f, indent=1)
            if rgb is not None:
                x0, y0, x1, y1 = self.crop_box(ox, oy, H, rgb.shape[1], rgb.shape[0], layout)
                ok, buf = cv2.imencode(".png", cv2.cvtColor(rgb[y0:y1, x0:x1], cv2.COLOR_RGB2BGR))
                with open(DEBUG_PNG, "wb") as f:
                    f.write(buf.tobytes())
        except OSError as e:
            self.log(f"[essence] Vorlage nicht gespeichert: {e}")
        self.tpl, self.layout = tpl, layout
        self._scaled = (None, None)
        self.log(f"[essence] Vorlage gelernt ({tpl.shape[1]}x{tpl.shape[0]} px, "
                 f"Zeilen {'unter' if below else 'über'} der Kopfzeile)")
        return True

    def _tpl_for(self, H):
        import cv2
        if self._scaled[0] == H:
            return self._scaled[1]
        f = H / self.layout["H"]
        t = self.tpl if abs(f - 1) < 0.01 else cv2.resize(
            self.tpl, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
        self._scaled = (H, t)
        return t

    def find(self, gray_small, H):
        """gray_small: Fenster in halber Auflösung. -> (wert, (x, y) Vorlagen-Ecke in Fensterkoordinaten)"""
        import cv2
        t = self._tpl_for(H)
        if gray_small.shape[0] < t.shape[0] or gray_small.shape[1] < t.shape[1]:
            return 0.0, (0, 0)
        res = cv2.matchTemplate(gray_small, t, cv2.TM_CCOEFF_NORMED)
        _mn, mx, _l, loc = cv2.minMaxLoc(res)
        return float(mx), (int(loc[0] / SCALE), int(loc[1] / SCALE))

    def crop_box(self, hx, hy, H, W, WH, layout=None):
        lo = layout or self.layout
        x0, x1 = int(hx + lo["x0"] * H), int(hx + lo["x1"] * H)
        y0, y1 = int(hy + lo["y0"] * H), int(hy + lo["y1"] * H)
        return max(0, x0), max(0, y0), min(W, x1), min(WH, y1)


class ResultCache:
    """Merkt sich gelesene Tooltips. Treffer, wenn jede Essence-Zeile (Graustufen-Ausschnitt,
    relativ zur Kopfzeile) wieder genauso aussieht und darunter/darüber keine neue Zeile steht."""

    TTL = 90

    def __init__(self, size=12):
        self.size = size
        self.entries = []        # dicts: rows_rel, bands, extra, t

    def clear(self):
        self.entries.clear()

    @staticmethod
    def _band(gray, hx, hy, r, pad=0):
        x0, y0 = int(hx + r["x0"]) - pad, int(hy + r["y0"]) - pad
        x1, y1 = int(hx + r["x1"]) + pad, int(hy + r["y1"]) + pad
        if x0 < 0 or y0 < 0 or x1 > gray.shape[1] or y1 > gray.shape[0]:
            return None
        return gray[y0:y1, x0:x1]

    @staticmethod
    def _next_row(rows_rel):
        """Bereich, in dem eine weitere Essence-Zeile stehen würde (relativ)."""
        line = max(r["y1"] - r["y0"] for r in rows_rel)
        ys = sorted(rows_rel, key=lambda r: r["y"])
        step = (ys[-1]["y"] - ys[0]["y"]) / (len(ys) - 1) if len(ys) > 1 else line * 1.4
        last = ys[-1] if ys[-1]["y"] > 0 else ys[0]
        dy = step if last is ys[-1] else -step
        return {"x0": min(r["x0"] for r in rows_rel), "x1": max(r["x1"] for r in rows_rel),
                "y0": last["y0"] + dy, "y1": last["y1"] + dy}

    def add(self, gray, hx, hy, rows):
        rows_rel = [{**r, "x0": r["x0"] - hx, "x1": r["x1"] - hx, "y0": r["y0"] - hy,
                     "y1": r["y1"] - hy, "y": r["y"] - hy, "right": r["right"] - hx} for r in rows]
        bands = [self._band(gray, hx, hy, r) for r in rows_rel]
        if any(b is None or b.size == 0 for b in bands):
            return
        nb = self._band(gray, hx, hy, self._next_row(rows_rel))
        extra = float(nb.std()) if nb is not None and nb.size else None
        e = {"rows": rows_rel, "bands": [b.copy() for b in bands], "extra": extra, "t": time.time()}
        self.entries.insert(0, e)
        del self.entries[self.size:]
        return id(e)

    def lookup(self, gray, hx, hy):
        import cv2
        now = time.time()
        self.entries = [e for e in self.entries if now - e["t"] < self.TTL]
        for e in self.entries:
            ok = True
            for r, b in zip(e["rows"], e["bands"]):
                reg = self._band(gray, hx, hy, r, pad=4)
                if reg is None or reg.shape[0] < b.shape[0] or reg.shape[1] < b.shape[1]:
                    ok = False
                    break
                if float(cv2.minMaxLoc(cv2.matchTemplate(reg, b, cv2.TM_CCOEFF_NORMED))[1]) < BAND_SCORE:
                    ok = False
                    break
            if not ok:
                continue
            if e["extra"] is not None:            # neue Zeile dazugekommen?
                nb = self._band(gray, hx, hy, self._next_row(e["rows"]))
                if nb is not None and nb.size and float(nb.std()) > e["extra"] * 1.5 + 8:
                    continue
            return id(e), [{**r, "x0": r["x0"] + hx, "x1": r["x1"] + hx, "y0": r["y0"] + hy,
                            "y1": r["y1"] + hy, "y": r["y"] + hy, "right": r["right"] + hx}
                           for r in e["rows"]]
        return None, None


class EssenceWatcher(threading.Thread):
    """Läuft dauerhaft: Kopfzeile suchen (ohne OCR) -> Cache -> sonst eine OCR -> Anzeige.

    show(rows, win): rows in Fensterkoordinaten. hide(): Anzeige weg.
    active(): False, wenn gerade nicht gesucht werden soll (z.B. Panel offen)."""

    def __init__(self, prices, state, poe_window, show, hide, active, log=print):
        super().__init__(daemon=True)
        self.prices, self.state, self.poe_window = prices, state, poe_window
        self.show_cb, self.hide_cb, self.active = show, hide, active
        self.log = log
        self.det = Detector(log)
        self.cache = ResultCache()
        self.idx, self.idx_ts = None, None
        self.shown = None              # (hx, hy, id(rows)) der aktuellen Anzeige
        self.misses = 0
        self.last_empty = None         # (hx, hy, t): OCR an dieser Stelle fand nichts
        self._near_log = 0.0

    def index(self):
        if self.idx is None or self.idx_ts != self.prices.updated:
            self.idx, self.idx_ts = build_index(self.prices), self.prices.updated
            self.cache.clear()         # neue Preise -> neu lesen
        return self.idx

    def learn(self, rgb_win, rows, header, H):
        """Vom langsamen Weg aufgerufen (Koordinaten im Fenster)."""
        if self.det.learn(to_gray(rgb_win), header, rows, H, rgb=rgb_win):
            self.cache.clear()
            threading.Thread(target=self.warmup, daemon=True).start()

    def _hide(self):
        if self.shown:
            self.hide_cb()
        self.shown = None

    def warmup(self):
        """OCR einmal auf dem gespeicherten Tooltip-Bild laufen lassen, damit die erste echte
        Erkennung nicht die Aufwärmzeit (~1 s) trägt."""
        try:
            import cv2
            import numpy as np
            with open(DEBUG_PNG, "rb") as f:
                img = cv2.imdecode(np.frombuffer(f.read(), np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                for _ in range(2):
                    ocr.run(np.ascontiguousarray(img[..., ::-1]), native=True)
        except Exception:
            pass

    def run(self):
        if self.det.ready():
            self.warmup()
        while True:
            try:
                self._loop()
            except Exception as e:
                self.log(f"[essence] Fehler, Neustart in 2 s: {e}")
                self._hide()
                time.sleep(2)

    def _loop(self):
        import cv2
        import mss
        import numpy as np
        with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
            while True:
                time.sleep(0.05 if self.shown else 0.1)
                if not self.det.ready() or not self.state.get("essence_auto") or not self.active():
                    self._hide()
                    continue
                win = self.poe_window()
                if not win:
                    self._hide()
                    continue
                t0 = time.perf_counter()
                H, W = win["height"], win["width"]
                full = np.ascontiguousarray(np.array(sct.grab(
                    {"left": win["left"], "top": win["top"], "width": W, "height": H}))[..., :3][..., ::-1])
                for key in ("es_rects", "rs_rects"):            # eigene Labels übermalen
                    for (lx, ly, lw, lh) in list(self.state.get(key) or []):
                        full[max(0, int(ly) - 6):int(ly + lh) + 6, max(0, int(lx) - 6):int(lx + lw) + 6] = 0
                gray = to_gray(full)
                small = cv2.resize(gray, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)
                score, (hx, hy) = self.det.find(small, H)
                t_find = (time.perf_counter() - t0) * 1000
                if score < HIT_SCORE:
                    if score > 0.45 and time.time() - self._near_log > 10:
                        self._near_log = time.time()
                        self.log(f"[essence] knapp daneben: Vorlage {score:.2f} (< {HIT_SCORE})")
                    self.misses += 1
                    if self.misses >= 2:
                        self._hide()
                    continue
                self.misses = 0
                self.state["es_active_until"] = time.time() + 2.0   # Runeshape-OCR pausiert
                idx = self.index()
                eid, rows = self.cache.lookup(gray, hx, hy)
                if rows is not None:
                    s = self.shown
                    if s is None or s[2] != eid or abs(s[0] - hx) > 2 or abs(s[1] - hy) > 2:
                        self.show_cb(rows, win)
                        self.shown = (hx, hy, eid)
                    continue
                le = self.last_empty
                if le and abs(le[0] - hx) < 10 and abs(le[1] - hy) < 10 and time.time() - le[2] < 1.5:
                    continue
                x0, y0, x1, y1 = self.det.crop_box(hx, hy, H, W, H)
                crop = full[y0:y1, x0:x1]
                # a) schnell: nur Essence-Farbe lesen und sofort anzeigen
                t1 = time.perf_counter()
                fast, _ = read_rows(only_essence_color(crop), idx, x0, y0)
                t_fast = (time.perf_counter() - t1) * 1000
                if fast:
                    self.show_cb(fast, win)
                    self.shown = (hx, hy, None)
                # b) Kontrolle: ganzer Ausschnitt (falls eine Essence andersfarbig ist)
                t2 = time.perf_counter()
                rows, _ = read_rows(crop, idx, x0, y0)
                t_full = (time.perf_counter() - t2) * 1000
                if len(fast) >= len(rows):
                    rows = fast
                if not rows:
                    self.last_empty = (hx, hy, time.time())
                    self._hide()
                    self.log(f"[essence] Vorlage gefunden ({score:.2f}), aber keine Essence gelesen")
                    continue
                eid = self.cache.add(gray, hx, hy, rows)
                if rows is not fast:
                    self.show_cb(rows, win)
                self.shown = (hx, hy, eid)
                names = ", ".join(r["name"] or f"? ({r['text']})" for r in rows)
                self.log(f"[essence] {names} · Suche {t_find:.0f} ms, OCR schnell {t_fast:.0f} ms"
                         f" ({len(fast)} Zeilen), Kontrolle {t_full:.0f} ms (Vorlage {score:.2f})")
