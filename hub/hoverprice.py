"""Hover-Preischeck: Taste drücken, während die Maus über einem Item steht
(z.B. ein Ritual-Favour, ein Omen, ein Unique in einer Truhe).

Ablauf: Screenshot rund um den Mauszeiger -> OCR -> jede gelesene Zeile wird
gegen die poe.ninja-Preise abgeglichen -> Treffer nahe am Cursor werden als
Label angezeigt. Liest nur den Bildschirm, sendet keine Eingaben ans Spiel.
"""

import ctypes
import re
import threading

import ocr
from prices import fmt

QTY_RE = re.compile(r"^\s*(\d{1,3})\s*[xX×]\s*(.+)$")
SKIP_RE = re.compile(r"(requires|quality|item level|stack size|tribute|right click|"
                     r"place into|can be|corrupted|unidentified)", re.I)


def cursor_pos():
    from ctypes import wintypes
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def poe_window():
    """PoE im Vordergrund? -> dict(left, top, width, height) des Spielbereichs."""
    from ctypes import wintypes
    u32 = ctypes.windll.user32
    hwnd = u32.GetForegroundWindow()
    if not hwnd:
        return None
    n = u32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    u32.GetWindowTextW(hwnd, buf, n + 1)
    if not buf.value.strip().lower().startswith("path of exile"):
        return None
    rc = wintypes.RECT()
    u32.GetClientRect(hwnd, ctypes.byref(rc))
    pt = wintypes.POINT(0, 0)
    u32.ClientToScreen(hwnd, ctypes.byref(pt))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    if w < 200 or h < 200:
        return None
    return {"left": pt.x, "top": pt.y, "width": w, "height": h}


class HoverPrice:
    def __init__(self, prices, show_cb, log=print, hide_cb=None):
        self.prices, self.show_cb, self.log, self.hide_cb = prices, show_cb, log, hide_cb
        self._busy = threading.Lock()

    def _debug(self, shot, res, cx, cy):
        """Letzte Aufnahme speichern (debug_hover.png + debug_hover_ocr.txt) zur Fehlersuche."""
        try:
            import os
            from PIL import Image, ImageDraw
            from settings import ROOT_DIR
            img = Image.fromarray(shot)
            ImageDraw.Draw(img).ellipse([cx - 8, cy - 8, cx + 8, cy + 8], outline=(255, 0, 0), width=3)
            img.save(os.path.join(ROOT_DIR, "debug_hover.png"))
            with open(os.path.join(ROOT_DIR, "debug_hover_ocr.txt"), "w", encoding="utf-8") as f:
                f.write(f"cursor im Bild: {cx},{cy}\n")
                for box, text, conf in res:
                    name, val = self.prices.lookup(text.strip(), cutoff=0.9)
                    f.write(f"{[int(v) for v in box[0]]}\t{text}\t({conf:.2f})\t-> {name}\n")
        except Exception as e:
            self.log(f"[hover] Debug-Fehler: {e}")

    def trigger(self, auto=False):
        """-> True, wenn ein Preischeck gestartet wurde."""
        if not self._busy.acquire(blocking=False):
            return False
        threading.Thread(target=self._run, args=(auto,), daemon=True).start()
        return True

    def _run(self, auto=False):
        try:
            win = poe_window()
            if not win:
                if not auto:
                    self.log("[hover] Taste erkannt, aber PoE ist nicht im Vordergrund")
                return
            if not auto:
                self.log("[hover] Preischeck …")
            if self.hide_cb:            # altes Preis-Label weg, bevor fotografiert wird
                self.hide_cb()
                import time
                time.sleep(0.15)
            cx, cy = cursor_pos()
            H = win["height"]
            # Tooltips erscheinen meist rechts vom Cursor: Bereich etwas links bis weit rechts
            x0 = max(win["left"], int(cx - 0.35 * H))
            x1 = min(win["left"] + win["width"], int(cx + 1.1 * H))
            region = {"left": x0, "top": win["top"], "width": max(1, x1 - x0), "height": H}
            import mss
            import numpy as np
            with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
                shot = np.ascontiguousarray(np.array(sct.grab(region))[..., :3][..., ::-1])
            res = ocr.run(shot)
            if not auto:
                self._debug(shot, res, cx - x0, cy - win["top"])
            hits = []
            for box, text, conf in (res or []):
                t = text.strip()
                if len(t) < 4 or SKIP_RE.search(t):
                    continue
                qty = 1
                m = QTY_RE.match(t)
                if m:
                    qty, t = int(m.group(1)), m.group(2)
                lv = re.search(r"\(\s*level\s*(\d{1,2})\s*\)", t, re.I)
                if lv:
                    t = t[:lv.start()].strip()
                name, val = self.prices.lookup(t, cutoff=0.9, level=int(lv.group(1)) if lv else None)
                if val is None:
                    continue
                bx = sum(p[0] for p in box) / 4 + x0
                by = sum(p[1] for p in box) / 4 + win["top"]
                dist = ((bx - cx) ** 2 + (by - cy) ** 2) ** 0.5
                hits.append((dist, name, qty, val))
            if not hits:
                if auto:
                    if self.hide_cb:
                        self.hide_cb()
                    return
                self.log(f"[hover] kein Preis ({len(res)} Textzeilen gelesen)")
                self.show_cb(cx, cy, [("Kein Preis gefunden", "")], H)
                return
            self.log(f"[hover] Treffer: {', '.join(sorted({h[1] for h in hits}))}")
            hits.sort()
            seen, rows = set(), []
            for _d, name, qty, val in hits:
                if name in seen:
                    continue
                seen.add(name)
                c = self.prices.convert(val * qty)
                parts = [f"{fmt(c[k])} {k}" for k in ("div", "ex", "c") if c.get(k)]
                # sinnvollste Einheit zuerst: ab 1 div in div, sonst ex
                if (c.get("div") or 0) < 1:
                    parts = [p for p in parts if not p.endswith(" div")] + \
                            [p for p in parts if p.endswith(" div")]
                label = f"{qty}× {name}" if qty > 1 else name
                rows.append((label, "  ·  ".join(parts[:2])))
                if len(rows) >= 3:
                    break
            self.show_cb(cx, cy, rows, H)
        except Exception as e:
            self.log(f"[hover] Fehler: {e}")
        finally:
            self._busy.release()
