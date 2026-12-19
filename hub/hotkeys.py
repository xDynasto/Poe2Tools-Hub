"""Globale Tastenkürzel über Windows-Tastencodes (VK).

pynputs GlobalHotKeys erkennt Kombinationen wie Strg+R unter Windows nicht
zuverlässig: Mit gedrückter Strg-Taste kommt "R" als Steuerzeichen (\\x12)
an. Deshalb werten wir selbst die virtuellen Tastencodes aus.
Kürzel-Format wie bei pynput: "<ctrl>+r", "<f6>", "<ctrl>+<shift>+p".
"""

MODS = {"ctrl": "ctrl", "control": "ctrl", "strg": "ctrl", "shift": "shift",
        "alt": "alt", "win": "cmd", "cmd": "cmd"}


def parse(spec):
    """'<ctrl>+r' -> (frozenset({'ctrl'}), 0x52)"""
    mods, vk = set(), None
    for part in spec.lower().split("+"):
        p = part.strip().strip("<>")
        if p in MODS:
            mods.add(MODS[p])
        elif len(p) == 1 and p.isalnum():
            vk = ord(p.upper())
        elif p.startswith("f") and p[1:].isdigit():
            vk = 0x6F + int(p[1:])            # F1 = 0x70
        elif p in ("space",):
            vk = 0x20
        else:
            raise ValueError(f"Unbekannte Taste: {part}")
    if vk is None:
        raise ValueError(f"Kürzel ohne Haupttaste: {spec}")
    return frozenset(mods), vk


class Hotkeys:
    def __init__(self, bindings, log=print):
        """bindings: {"<ctrl>+r": callback, ...}"""
        self.log = log
        self.table = {}
        for spec, cb in bindings.items():
            try:
                self.table[parse(spec)] = cb
            except ValueError as e:
                log(f"[hotkeys] {e}")
        self.held = set()        # gedrückte Modifier
        self.last = {}           # Kürzel -> Zeitpunkt (gegen Auto-Repeat beim Gedrückthalten)
        self.listener = None

    def _mod_of(self, key):
        from pynput.keyboard import Key
        for name in ("ctrl", "shift", "alt", "cmd"):
            for k in (getattr(Key, name, None), getattr(Key, name + "_l", None),
                      getattr(Key, name + "_r", None), getattr(Key, name + "_gr", None)):
                if k is not None and key == k:
                    return name
        return None

    @staticmethod
    def _vk(key):
        vk = getattr(key, "vk", None)
        if vk is None and hasattr(key, "value"):
            vk = getattr(key.value, "vk", None)
        return vk

    def _press(self, key):
        try:
            m = self._mod_of(key)
            if m:
                self.held.add(m)
                return
            vk = self._vk(key)
            if vk is None:
                return
            combo = (frozenset(self.held), vk)
            cb = self.table.get(combo)
            if cb:
                import time
                now = time.monotonic()
                if now - self.last.get(combo, 0) < 0.6:
                    return
                self.last[combo] = now
                cb()
        except Exception as e:
            self.log(f"[hotkeys] Fehler: {e}")

    def _release(self, key):
        m = self._mod_of(key)
        if m:
            self.held.discard(m)
            return
        self.last.clear()       # Taste losgelassen -> nächster Druck zählt sofort

    def start(self):
        from pynput import keyboard
        self.listener = keyboard.Listener(on_press=self._press, on_release=self._release)
        self.listener.daemon = True
        self.listener.start()

    def stop(self):
        if self.listener:
            self.listener.stop()
