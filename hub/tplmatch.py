"""Gelernte Bildvorlage (z.B. ein Fenstertitel) schnell wiederfinden – ohne OCR.

Lernen: einmal per OCR gefundene Textzeile als Graustufen-Vorlage (halbe Auflösung)
speichern. Suchen: cv2.matchTemplate (~5–30 ms). Bei anderer Fensterhöhe wird die
Vorlage passend skaliert.
"""

import json
import os

SCALE = 0.5


def gray(rgb):
    import cv2
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)


def half(g):
    import cv2
    return cv2.resize(g, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)


class Template:
    def __init__(self, png, js, name, log=print):
        self.png, self.js, self.name, self.log = png, js, name, log
        self.tpl, self.H = None, None
        self._scaled = (None, None)
        self.load()

    def ready(self):
        return self.tpl is not None

    def load(self):
        try:
            import cv2
            import numpy as np
            with open(self.js, encoding="utf-8") as f:
                self.H = json.load(f)["H"]
            with open(self.png, "rb") as f:
                t = cv2.imdecode(np.frombuffer(f.read(), np.uint8), cv2.IMREAD_GRAYSCALE)
            if t is not None and t.shape[0] >= 4 and t.shape[1] >= 16:
                self.tpl = t
        except (OSError, ValueError, KeyError):
            self.tpl = None

    def learn(self, gray_full, box, H):
        """box = (x0, y0, x1, y1) in Koordinaten von gray_full."""
        import cv2
        x0, y0, x1, y1 = (int(v) for v in box)
        p = max(2, int(0.002 * H))
        t = half(gray_full[max(0, y0 - p):y1 + p, max(0, x0 - p):x1 + p])
        if t.shape[0] < 4 or t.shape[1] < 16:
            return False
        try:
            ok, buf = cv2.imencode(".png", t)
            with open(self.png, "wb") as f:
                f.write(buf.tobytes())
            with open(self.js, "w", encoding="utf-8") as f:
                json.dump({"H": H}, f)
        except OSError as e:
            self.log(f"[{self.name}] Vorlage nicht gespeichert: {e}")
        self.tpl, self.H = t, H
        self._scaled = (None, None)
        self.log(f"[{self.name}] Vorlage gelernt ({t.shape[1]}x{t.shape[0]} px)")
        return True

    def _for(self, H):
        import cv2
        if self._scaled[0] != H:
            f = H / self.H
            t = self.tpl if abs(f - 1) < 0.01 else cv2.resize(
                self.tpl, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
            self._scaled = (H, t)
        return self._scaled[1]

    def find(self, gray_small, H):
        """gray_small: Suchbereich in halber Auflösung.
        -> (wert, (x0, y0, x1, y1) in voller Auflösung relativ zum Suchbereich)"""
        import cv2
        t = self._for(H)
        if gray_small.shape[0] < t.shape[0] or gray_small.shape[1] < t.shape[1]:
            return 0.0, None
        _mn, mx, _l, loc = cv2.minMaxLoc(cv2.matchTemplate(gray_small, t, cv2.TM_CCOEFF_NORMED))
        x, y = loc[0] / SCALE, loc[1] / SCALE
        return float(mx), (int(x), int(y), int(x + t.shape[1] / SCALE), int(y + t.shape[0] / SCALE))

    def forget(self):
        self.tpl = None
        for p in (self.png, self.js):
            try:
                os.remove(p)
            except OSError:
                pass
