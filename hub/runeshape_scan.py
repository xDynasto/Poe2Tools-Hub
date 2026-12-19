"""Runeshape-Preise (neu gebaut, ersetzt das alte Runeshape Overlay im Hub).

Zeigt neben jeder Runeshape Combination den Wert der Belohnung und markiert
das wertvollste Rezept. Liest nur den Bildschirm (Screenshot + OCR).

Verbesserungen gegenüber der alten Version:
- Mengen als Präfix ("3x Chaos Orb") UND Suffix ("Chaos Orb x3") werden erkannt
  (vorher wurde "x3" ignoriert -> Preis zu niedrig oder gar keiner)
- Stufen bleiben erhalten ("Uncut Skill Gem (Level 19)" -> Stufe 19, nicht 9)
- Preisabgleich über Name UND poe.ninja-ID inkl. Kürzel (alch, annul, chance, mirror ...)
- Nicht handelbare/zufällige Belohnungen bekommen einen klaren Hinweis statt "Kein Preis"
- Unbekannte Namen landen in hub_unpriced.txt (für spätere Aliase)
"""

import difflib
import os
import re
import threading
import time

import ocr
from prices import fmt
from settings import ROOT_DIR

UNPRICED_FILE = os.path.join(ROOT_DIR, "hub_unpriced.txt")
TITLE_PNG = os.path.join(ROOT_DIR, "hub_runeshape_template.png")   # gelernter Fenstertitel
TITLE_JSON = os.path.join(ROOT_DIR, "hub_runeshape_template.json")
TITLE_SCORE = 0.7

QTY_PRE = re.compile(r"^\s*([\dIil|]{1,3})\s*[xX×]\s*(?=[A-Z(])(.+)$")   # auch "3xExalted Orb"
QTY_SUF = re.compile(r"^(.+?)\s*[xX×]\s*([\dIil|]{1,3})\s*$")
LEVEL = re.compile(r"\(\s*(?:level|lvl|lv)\s*(\d{1,2})\s*\)", re.I)
SKILL_PREFIX = re.compile(r"^\s*(?:skill|spirit|support)?\s*(?:gem)?\s*level\s*(\d{1,2})\s*:\s*", re.I)
REQ_LEVEL = re.compile(r"\b(?:lv|lvl)\s*\d{2}\s*\+?", re.I)

# Belohnungen ohne Marktpreis
NOT_TRADEABLE = [(re.compile(r"\bboon\b", re.I), "Buff · nicht handelbar")]
RANDOM = re.compile(r"(random|unique\s*item|rare\s*unique|unique\s*(ring|belt|amulet|jewel))", re.I)


def _num(s):
    s = re.sub(r"[Iil|]", "1", s)
    return int(s) if s.isdigit() else 1


def parse_reward(text):
    """OCR-Zeile -> dict(qty, name, level) oder None"""
    t = text.strip()
    low = t.lower()
    if len(t) < 4 or "runeshape" in low or "combination" in low:
        return None
    if not re.search(r"[A-Za-z]{3,}", t) or "|" in t or "preis" in low:
        return None
    if re.search(r"\d[\d.,]*\s*(ex|div|c)\b", low):      # eigene Labels nie lesen
        return None
    level = None
    m = SKILL_PREFIX.match(t)
    if m:
        level, t = int(m.group(1)), t[m.end():]
    m = LEVEL.search(t)
    if m:
        level = int(m.group(1))
        t = (t[:m.start()] + t[m.end():]).strip()
    t = REQ_LEVEL.sub("", t).strip()
    qty = 1
    m = QTY_PRE.match(t)
    if m:
        qty, t = _num(m.group(1)), m.group(2)
    else:
        m = QTY_SUF.match(t)
        if m:
            t, qty = m.group(1), _num(m.group(2))
    t = t.strip(" .:-")
    if len(t) < 3:
        return None
    return {"qty": qty, "name": t, "level": level}


def price_reward(prices, rw):
    """-> dict(text, vals, total_div, tier, note)"""
    for rx, note in NOT_TRADEABLE:
        if rx.search(rw["name"]):
            return {"note": note, "vals": [], "total": None}
    if RANDOM.search(rw["name"]):
        return {"note": "zufällige Belohnung", "vals": [], "total": None}
    real, val = prices.lookup(rw["name"], level=rw["level"])
    if val is None:
        return {"note": "nicht gelistet", "vals": [], "total": None, "unpriced": True}
    total = val * rw["qty"]
    return {"note": None, "real": real, "total": total, "per": val if rw["qty"] > 1 else None}


# Ritual-Favours bewusst nicht dabei: dort kein Auto-Hover (nur Strg+R)
PANEL_WORDS = {"inventory": "Inventar", "stash": "Truhe",
               "exchange": "Exchange", "purchase": "Händler", "reward": "Belohnung"}


def panel_names(text):
    t = re.sub(r"[^a-z]", "", text.lower())
    return [name for key, name in PANEL_WORDS.items() if key in t and len(t) <= len(key) + 12]


def is_title(text):
    """Nur die echte Überschrift "Runeshape Combinations" (nicht jeder Text mit "Runeshape")."""
    t = re.sub(r"[^a-z]", "", text.lower())
    if ("runesha" in t or "uneshape" in t) and ("comb" in t or "binat" in t):
        return True
    return difflib.SequenceMatcher(None, t, "runeshapecombinations").ratio() > 0.8


class RuneshapeScanner(threading.Thread):
    def __init__(self, prices, out_q, state, find_window, log=print):
        super().__init__(daemon=True)
        self.prices, self.q, self.state, self.find_window, self.log = \
            prices, out_q, state, find_window, log
        self.last_sig = None
        self.label_x = None
        self.info = None
        self._unpriced = set()
        self.mem = {}          # Zeilen-Gedächtnis: y-Bucket -> (zeit, label) gegen Flackern
        self.title_tpl = None  # gelernte Bildvorlage "Runeshape Combinations" (tplmatch.Template)
        self.list_cache = []   # [{key, y0, rows}] – gleiche Liste -> keine neue OCR
        self.shown_entry = None
        self._px_ts = None

    def status(self, info):
        self.state["rs_status"] = info
        if info != self.info:
            self.log(f"[runeshape] {info}")
            self.info = info

    def hide(self):
        self.q.put(("rs_hide",))
        self.label_x = None
        self.shown_entry = None

    def run(self):
        while True:
            try:
                self._loop()
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.log(f"[runeshape] Fehler, Neustart in 3 s: {e}")
                time.sleep(3)

    def _loop(self):
        import mss
        import numpy as np
        import cv2
        import tplmatch
        if self.title_tpl is None:
            self.title_tpl = tplmatch.Template(TITLE_PNG, TITLE_JSON, "runeshape", self.log)
        last_top, tpl_miss = 0.0, 0
        with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
            while True:
                # schneller Takt, solange das Runeshape-Fenster offen ist bzw. die Vorlage bekannt ist
                time.sleep(0.15 if (self.state.get("rs_enabled") and self.title_tpl.ready()) else 0.7)
                rs_on = bool(self.state.get("rs_enabled"))
                auto_on = bool(self.state.get("auto_hover"))
                win = self.find_window() if (rs_on or auto_on) else None
                if win is None:
                    self.status("aus" if not rs_on else "PoE nicht im Vordergrund")
                    self.hide()
                    self.state["panels"] = (time.time(), set())
                    self.last_sig = None
                    continue
                H = win["height"]
                region = {"left": win["left"], "top": win["top"], "width": win["width"], "height": H}
                full = np.ascontiguousarray(np.array(sct.grab(region))[..., :3][..., ::-1])
                # Eigene Labels übermalen (Fensterkoordinaten), damit die OCR sie nie liest.
                # So bleibt das Overlay in Discord/OBS sichtbar.
                pad = 6
                for key in ("rs_rects", "es_rects"):
                    for (lx, ly, lw, lh) in list(self.state.get(key) or []):
                        x0, y0_ = max(0, int(lx) - pad), max(0, int(ly) - pad)
                        full[y0_:int(ly + lh) + pad, x0:int(lx + lw) + pad] = 0
                rw = min(win["width"], int(0.62 * H))         # Runeshape-Panel sitzt links
                shot = full[:, :rw]
                if self.state.pop("rs_dump", False):
                    self.dump(shot)

                if time.time() < self.state.get("es_active_until", 0):
                    continue        # Essence-Tooltip sichtbar: OCR für die Essence-Preise freihalten
                sig = full[::32, ::32].astype(np.int16)
                if self.last_sig is not None and sig.shape == self.last_sig.shape \
                        and np.abs(sig - self.last_sig).mean() < 2.0:
                    continue
                self.last_sig = sig

                t0 = time.perf_counter()
                top = shot[: int(0.45 * H)]
                title_box = None        # (x0, y0, x1, y1) in voller Auflösung
                # 1a) schnell: gelernten Titel per Bildvergleich suchen (keine OCR)
                if rs_on and self.title_tpl.ready():
                    score, box = self.title_tpl.find(tplmatch.half(tplmatch.gray(top)), H)
                    if score >= TITLE_SCORE:
                        title_box, tpl_miss = box, 0
                    else:
                        tpl_miss += 1
                        if self.label_x is not None and tpl_miss >= 2:
                            self.mem.clear()
                            self.list_cache.clear()
                            self.status("warte auf Runeshape-Fenster")
                            self.hide()
                # 1b) sonst (höchstens alle 0,7 s): Überschriften per OCR – Panels + Runeshape-Titel
                if title_box is None:
                    if time.time() - last_top < 0.65:
                        continue
                    last_top = time.time()
                    f = min(1.0, 720 / H)
                    small = top if f >= 1 else cv2.resize(top, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
                    res_top = ocr.run(np.ascontiguousarray(small), native=True)
                    panels = {p for _b, t, _c in res_top for p in panel_names(t)}
                    self.state["panels"] = (time.time(), panels)
                    if panels:
                        self.state["panels_seen"] = time.time()
                    if not rs_on:
                        self.hide()
                        continue
                    k = top.shape[0] / small.shape[0]
                    title = next((b for b, t, _ in res_top
                                  if is_title(t) and max(p[0] for p in b) * k <= rw + 5), None)
                    if title is None:
                        self.mem.clear()
                        self.status("warte auf Runeshape-Fenster")
                        self.hide()
                        continue
                    title_box = (min(p[0] for p in title) * k, min(p[1] for p in title) * k,
                                 max(p[0] for p in title) * k, max(p[1] for p in title) * k)
                    if not self.title_tpl.ready():
                        self.title_tpl.learn(tplmatch.gray(top), title_box, H)
                t_find = (time.perf_counter() - t0) * 1000
                title_y = title_box[3]
                title_cx = (title_box[0] + title_box[2]) / 2
                col_max = title_cx + 0.30 * H

                if self._px_ts != self.prices.updated:       # neue Preise -> Labels neu berechnen
                    self._px_ts = self.prices.updated
                    self.shown_entry = None
                # 2) Liste in voller Auflösung – zuerst Listen-Cache (Panel unverändert -> keine OCR)
                y0, y1 = int(title_y), min(H, int(0.80 * H))
                x_lim = max(1, int(col_max))
                crop = shot[y0:y1, :x_lim]
                kx = max(1, min(x_lim, int(title_cx + 0.22 * H)))     # ohne Label-Spalte
                key_img = cv2.resize(tplmatch.gray(crop[:, :kx]), None, fx=0.25, fy=0.25,
                                     interpolation=cv2.INTER_AREA).astype(np.int16)
                hit = next((e for e in self.list_cache
                            if e["key"].shape == key_img.shape and e["y0"] == y0
                            and np.abs(e["key"] - key_img).mean() < 3.0), None)
                if hit is not None:
                    if hit is self.shown_entry:
                        continue                   # Anzeige stimmt schon
                    rows = hit["rows"]
                    t_ocr = None
                else:
                    t1 = time.perf_counter()
                    rows = []
                    for box, text, _c in ocr.run(np.ascontiguousarray(crop), native=True):
                        xr = max(p[0] for p in box)
                        if xr < 0.30 * H or xr > col_max:
                            continue
                        rw_ = parse_reward(text)
                        if rw_:
                            rows.append((rw_, xr, sum(p[1] for p in box) / 4 + y0, text))
                    t_ocr = (time.perf_counter() - t1) * 1000
                    hit = {"key": key_img, "y0": y0, "rows": rows}
                    if rows:
                        self.list_cache.insert(0, hit)
                        del self.list_cache[8:]
                if not rows:
                    self.status("Fenster erkannt, aber keine Einträge gelesen (F11 = Debug)")
                    self.hide()
                    self.shown_entry = None
                    continue
                self.shown_entry = hit
                xs = sorted(r[1] for r in rows)
                self.label_x = xs[len(xs) // 2] + 0.05 * H
                labels = []
                now = time.time()
                bucket = max(4, int(0.012 * H))
                for rw_, _xr, y, raw in rows:
                    p = price_reward(self.prices, rw_)
                    key = int(y // bucket)
                    lb = {"x": self.label_x, "y": y, "qty": rw_["qty"], **p}
                    if lb.get("total"):
                        self.mem[key] = (now, lb)
                    else:
                        # OCR hat diese Zeile gerade schlechter gelesen: letzten guten Preis
                        # derselben Zeile (gleiche Höhe, < 8 s alt) weiter anzeigen
                        prev = next((self.mem[k] for k in (key, key - 1, key + 1)
                                     if k in self.mem and now - self.mem[k][0] < 8), None)
                        if prev:
                            lb = {**prev[1], "y": y, "x": self.label_x}
                        elif p.get("unpriced"):
                            self.note_unpriced(raw)
                    labels.append(lb)
                priced = [l for l in labels if l.get("total")]
                best = max((l["total"] for l in priced), default=None)
                for l in labels:
                    l["best"] = best is not None and l.get("total") == best and len(priced) > 1
                    l["conv"] = self.prices.convert(l["total"]) if l.get("total") else {}
                    l["per_conv"] = self.prices.convert(l["per"]) if l.get("per") else {}
                self.status(f"Runeshape erkannt: {len(labels)} Einträge, {len(priced)} mit Preis")
                self.q.put(("rs_show", labels, win))
                if t_ocr is not None:
                    self.log(f"[runeshape] {len(labels)} Zeilen · Titel {t_find:.0f} ms, OCR {t_ocr:.0f} ms")

    def note_unpriced(self, raw):
        if raw in self._unpriced:
            return
        self._unpriced.add(raw)
        try:
            with open(UNPRICED_FILE, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M')}\t{raw}\n")
        except OSError:
            pass

    def dump(self, shot):
        try:
            from PIL import Image
            img = os.path.join(ROOT_DIR, "debug_runeshape.png")
            Image.fromarray(shot).save(img)
            with open(os.path.join(ROOT_DIR, "debug_runeshape_ocr.txt"), "w", encoding="utf-8") as fh:
                for b, t, c in ocr.run(shot):
                    p = parse_reward(t)
                    fh.write(f"{[int(v) for v in b[0]]}\t{t}\t({c:.2f})\t-> {p}\n")
            self.log(f"[runeshape] Debug gespeichert: {img}")
        except Exception as e:
            self.log(f"[runeshape] Debug-Fehler: {e}")


# ---------------------------------------------------------------------------
# Darstellung (PoE-Look, wie im alten Overlay)
# ---------------------------------------------------------------------------
C_BG_TOP, C_BG_BOT, C_INNER = (34, 26, 17), (12, 9, 6), (58, 44, 26)
C_TEXT, C_MUTED = (226, 206, 160), (140, 124, 96)
C_BORDER = {0: (88, 74, 52), 1: (125, 98, 54), 2: (182, 142, 70), 3: (236, 186, 82)}
C_VALUE = {0: C_MUTED, 1: C_TEXT, 2: (240, 212, 140), 3: (255, 214, 120)}
C_BEST = (120, 200, 110)
ICON_FILES = {"ex": "exalted.png", "c": "chaos.png", "div": "divine.png"}
HERE = os.path.dirname(os.path.abspath(__file__))


def _font(size, bold=False):
    from PIL import ImageFont
    names = (["palab.ttf", "georgiab.ttf", "DejaVuSerif-Bold.ttf"] if bold else
             ["pala.ttf", "georgia.ttf", "DejaVuSerif.ttf"])
    for n in names:
        for p in (n, os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", n),
                  "/usr/share/fonts/truetype/dejavu/" + n):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


class LabelRenderer:
    def __init__(self, show=("ex", "c", "div")):
        self.show = show
        self.scale = None

    def _setup(self, s):
        from PIL import Image
        if s == self.scale:
            return
        self.scale = s
        self.f_val = _font(max(11, round(21 * s)), True)
        self.f_small = _font(max(9, round(14 * s)))
        self.icon_px = max(18, round(34 * s))
        self.icons = {}
        for k, fn in ICON_FILES.items():
            try:
                im = Image.open(os.path.join(HERE, "icons", fn)).convert("RGBA")
                im.thumbnail((self.icon_px, self.icon_px), Image.LANCZOS)
                sq = Image.new("RGBA", (self.icon_px, self.icon_px), (0, 0, 0, 0))
                sq.paste(im, ((self.icon_px - im.width) // 2, (self.icon_px - im.height) // 2))
                self.icons[k] = sq
            except Exception:
                pass

    def render(self, lb, s):
        from PIL import Image, ImageDraw
        s = s * lb.get("scale", 1.0)
        self._setup(s)
        meas = ImageDraw.Draw(Image.new("RGB", (1, 1)))

        def tw(t, f):
            b = meas.textbbox((0, 0), t, font=f)
            return b[2] - b[0]

        conv = lb.get("conv") or {}
        div = conv.get("div") or 0
        tier = 0 if not lb.get("total") else 3 if div >= 1 else 2 if (conv.get("ex") or 0) >= 10 else 1
        # sinnvolle Einheiten: unter 1 div nur ex (+div klein), ab 1 div zuerst div
        keys = ["div", "ex", "c"] if div >= 1 else ["ex", "c", "div"]
        parts = [(k, fmt(conv[k])) for k in keys if k in self.show and conv.get(k)]
        pad, gap, sep = round(14 * s), round(3 * s), round(9 * s)
        if parts:
            widths = [tw(v, self.f_val) + gap + (self.icon_px if k in self.icons else tw(k, self.f_small))
                      for k, v in parts]
            row_h = self.icon_px
            content = sum(widths) + 2 * sep * (len(parts) - 1)
        else:
            note = lb.get("note") or "kein Preis"
            content, row_h = tw(note, self.f_small), round(20 * s)
        sub = None
        if lb.get("per_conv") and lb.get("qty", 1) > 1:
            pc = lb["per_conv"]
            k = "div" if (pc.get("div") or 0) >= 1 else "ex"
            sub = f"{lb['qty']}× · je {fmt(pc.get(k))} {k}"
        best_text = lb.get("best_text", "» bestes Rezept")
        if lb.get("best") and best_text:
            sub = (best_text + ("  ·  " + sub if sub else ""))
        if lb.get("caption"):
            sub = lb["caption"] + ("  ·  " + sub if sub else "")
        sub_h = round(19 * s) if sub else 0
        if sub:
            content = max(content, tw(sub, self.f_small))
        W, H = content + 2 * pad, row_h + round(8 * s) + sub_h
        b = max(2, round(2 * s))
        img = Image.new("RGB", (W, H), C_BG_BOT)
        d = ImageDraw.Draw(img)
        for yy in range(H):
            t = yy / max(1, H - 1)
            d.line([(0, yy), (W, yy)], fill=tuple(int(C_BG_TOP[i] * (1 - t) + C_BG_BOT[i] * t) for i in range(3)))
        bc = C_BEST if lb.get("best") else C_BORDER[tier]
        d.rectangle([0, 0, W - 1, H - 1], outline=bc, width=b)
        d.rectangle([b + 1, b + 1, W - b - 2, H - b - 2], outline=C_INNER, width=1)
        r, cy = max(3, round(4.5 * s)), H // 2
        for cx in (0, W - 1):
            d.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=bc)
        x, ym = pad, round(4 * s) + row_h // 2
        if parts:
            for i, (k, v) in enumerate(parts):
                if i:
                    d.line([(x + sep - 1, ym - row_h // 3), (x + sep - 1, ym + row_h // 3)], fill=C_INNER)
                    x += 2 * sep
                f = self.f_val if i == 0 else self.f_small
                d.text((x, ym), v, font=f, fill=C_VALUE[tier] if i == 0 else C_MUTED, anchor="lm")
                x += tw(v, f) + gap
                if k in self.icons:
                    ic = self.icons[k] if i == 0 else self.icons[k].resize(
                        (self.icon_px * 2 // 3, self.icon_px * 2 // 3))
                    img.paste(ic, (x, ym - ic.height // 2), ic)
                    x += ic.width
                else:
                    d.text((x, ym), k, font=self.f_small, fill=C_MUTED, anchor="lm")
                    x += tw(k, self.f_small)
        else:
            d.text((x, ym), lb.get("note") or "kein Preis", font=self.f_small, fill=C_MUTED, anchor="lm")
        if sub:
            d.text((pad, round(3 * s) + row_h + sub_h // 2), sub, font=self.f_small,
                   fill=C_BEST if lb.get("best") else C_MUTED, anchor="lm")
        return img


def exclude_from_capture(hwnd):
    """Eigene Overlays aus Screenshots ausblenden (WDA_EXCLUDEFROMCAPTURE, Windows 10 2004+),
    damit die OCR nie die eigenen Preis-Labels mitliest. Nebenwirkung: auch in
    OBS/Discord-Aufnahmen unsichtbar."""
    import ctypes
    try:
        ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, 0x11)
    except Exception:
        pass


class RuneshapeOverlay:
    """Transparentes, klick-durchlässiges Vollbild-Fenster über PoE (tk-Toplevel des Hubs)."""
    KEY = "#010101"

    def __init__(self, root, prices, state, stream_visible=True, rect_key="rs_rects", status_line=True):
        import ctypes
        import tkinter as tk
        self.prices, self.state = prices, state
        self.rect_key, self.status_line = rect_key, status_line
        self.renderer = LabelRenderer()
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        try:
            self.win.attributes("-transparentcolor", self.KEY)
        except Exception:
            pass
        self.win.configure(bg=self.KEY)
        self.canvas = tk.Canvas(self.win, bg=self.KEY, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.win.geometry("1x1+0+0")
        self.geom = None
        self.photos = []
        self.win.update_idletasks()
        try:
            u32 = ctypes.windll.user32
            hwnd = u32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            st = u32.GetWindowLongW(hwnd, -20)
            u32.SetWindowLongW(hwnd, -20, st | 0x80000 | 0x20 | 0x80 | 0x08000000)
            if not stream_visible:
                exclude_from_capture(hwnd)
        except Exception:
            pass

    def hide(self):
        self.canvas.delete("all")
        self.photos = []
        self.state[self.rect_key] = []

    def show(self, labels, win):
        from PIL import ImageTk
        g = f"{win['width']}x{win['height']}+{win['left']}+{win['top']}"
        if g != self.geom:
            self.win.geometry(g)
            self.geom = g
        self.canvas.delete("all")
        s = win["height"] / 1440
        self.photos = []
        rects = []
        for lb in labels:
            img = self.renderer.render(lb, s)
            ph = ImageTk.PhotoImage(img)
            self.photos.append(ph)
            self.canvas.create_image(int(lb["x"]), int(lb["y"]), image=ph, anchor="w")
            rects.append((int(lb["x"]), int(lb["y"]) - img.height / 2, img.width, img.height))
        if labels and self.status_line:
            ly = max(l["y"] for l in labels) + int(40 * s)
            rects.append((int(labels[0]["x"]), ly - 20 * s, 700 * s, 40 * s))   # Statuszeile
        self.state[self.rect_key] = rects
        if labels and self.status_line:
            self.canvas.create_text(int(labels[0]["x"]) + int(6 * s), ly, text=self.prices.status,
                                    fill="#8c7c60", font=("Palatino Linotype", max(8, int(11 * s)), "italic"),
                                    anchor="w")
