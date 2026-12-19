"""
Poe2Tools Hub
========
Ein Steuerfenster für:
  - Exiled Exchange 2 (installieren, starten, aktuell halten)
  - NeverSink-Lootfilter (automatisch aktualisieren)
  - Runeshape Overlay (starten/stoppen)
  - Hover-Preischeck, z.B. für Ritual-Favours (Strg+R über einem Item)

Liest nur den Bildschirm bzw. lädt Dateien; sendet keine Eingaben ans Spiel.
"""

import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ee2           # noqa: E402
import lootfilter    # noqa: E402
import settings      # noqa: E402
from hoverprice import HoverPrice   # noqa: E402
from prices import Prices           # noqa: E402
import ocr          # noqa: E402
from hoverprice import poe_window   # noqa: E402
from runeshape_scan import RuneshapeOverlay, RuneshapeScanner   # noqa: E402

from version import VERSION   # noqa: E402

P_BG, P_BG2, P_GOLD, P_GOLD_HI = "#15100a", "#22190f", "#8a6a35", "#d9aa55"
P_TEXT, P_MUTED, P_OK, P_WARN, P_ERR = "#e2cea0", "#8c7c60", "#b9c98a", "#e0a050", "#e07a5a"
P_FONT = "Palatino Linotype"


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class PoeButton(tk.Label):
    def __init__(self, master, text, command, width=14):
        super().__init__(master, text=text, bg=P_BG2, fg=P_TEXT, font=(P_FONT, 10), width=width,
                         pady=3, cursor="hand2", highlightthickness=1,
                         highlightbackground=P_GOLD, highlightcolor=P_GOLD)
        self.command, self.enabled = command, True
        self.bind("<Enter>", lambda e: self.enabled and self.config(bg="#3a2b18",
                                                                     highlightbackground=P_GOLD_HI))
        self.bind("<Leave>", lambda e: self.config(bg=P_BG2, highlightbackground=P_GOLD))
        self.bind("<Button-1>", lambda e: self.enabled and self.command())

    def set_enabled(self, on):
        self.enabled = on
        self.config(fg=P_TEXT if on else P_MUTED)


class PriceLabel:
    """Kleines, klick-durchlässiges Fenster mit dem Ergebnis des Hover-Preischecks."""

    def __init__(self, root):
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=P_GOLD)
        self.frame = tk.Frame(self.win, bg=P_BG, padx=12, pady=8)
        self.frame.pack(padx=2, pady=2)
        self.win.withdraw()
        self.hide_job = None
        self.win.update_idletasks()
        try:
            u32 = ctypes.windll.user32
            hwnd = u32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            style = u32.GetWindowLongW(hwnd, -20)
            u32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x80 | 0x08000000)
            # WS_EX_LAYERED ohne Deckkraft = unsichtbar -> Deckkraft setzen (LWA_ALPHA)
            u32.SetLayeredWindowAttributes(hwnd, 0, 245, 0x2)
        except Exception:
            pass

    def show(self, x, y, rows, screen_h, seconds):
        for w in self.frame.winfo_children():
            w.destroy()
        s = max(0.7, screen_h / 1440)
        for name, value in rows:
            tk.Label(self.frame, text=name, bg=P_BG, fg=P_MUTED,
                     font=(P_FONT, int(11 * s))).pack(anchor="w")
            if value:
                tk.Label(self.frame, text=value, bg=P_BG, fg=P_GOLD_HI,
                         font=(P_FONT, int(15 * s), "bold")).pack(anchor="w", pady=(0, 4))
        self.win.update_idletasks()
        w, h = self.win.winfo_reqwidth(), self.win.winfo_reqheight()
        sw = self.win.winfo_screenwidth()
        # unter dem Mauszeiger, damit der Kasten nicht über dem Item-Tooltip liegt
        sh = self.win.winfo_screenheight()
        px = x + 28 if x + 28 + w < sw else x - 28 - w
        py = y + 36 if y + 36 + h < sh else max(0, y - h - 36)
        self.win.geometry(f"+{px}+{py}")
        self.win.deiconify()
        self.win.attributes("-topmost", True)
        self.win.lift()
        if self.hide_job:
            self.win.after_cancel(self.hide_job)
        self.hide_job = self.win.after(int(seconds * 1000), self.win.withdraw)


class Hub:
    def __init__(self):
        self.cfg = settings.load()
        self.q = queue.Queue()
        import taskbar
        taskbar.set_process_id()
        self.root = tk.Tk()
        self.root.title(f"Poe2Tools Hub {VERSION}")
        taskbar.setup_window(self.root, log)
        self.root.configure(bg=P_GOLD)
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.prices = Prices(self.cfg.get("league", ""))
        self.rs_state = {"rs_enabled": self.cfg["runeshape_enabled"] and self.cfg["runeshape_autostart"],
                         "auto_hover": self.cfg.get("hover_enabled") and self.cfg.get("hover_auto", True),
                         "essence_auto": self.cfg.get("essence_auto", True)}
        self.es_idx, self.es_idx_ts = None, None
        self._live_t = 0.0
        self.ee2_info = None
        self.filter_info = None
        self.price_label = PriceLabel(self.root)
        self.rs_overlay = RuneshapeOverlay(self.root, self.prices, self.rs_state,
                                           self.cfg.get("stream_visible", True))
        self.es_overlay = RuneshapeOverlay(self.root, self.prices, self.rs_state,
                                           self.cfg.get("stream_visible", True),
                                           rect_key="es_rects", status_line=False)
        self.hover = HoverPrice(self.prices, self._hover_result, log,
                                hide_cb=lambda: self.q.put(("call", self.price_label.win.withdraw)))
        self._build()
        self._start_background()
        self.root.after(200, self._pump)

    # ------------------------------------------------------------------ UI
    def _section(self, parent, title):
        f = tk.Frame(parent, bg=P_BG)
        f.pack(fill="x", pady=(8, 0))
        tk.Label(f, text=title, bg=P_BG, fg=P_GOLD_HI, font=(P_FONT, 12, "bold")).pack(anchor="w")
        status = tk.Label(f, text="…", bg=P_BG, fg=P_TEXT, font=(P_FONT, 10), anchor="w",
                          justify="left", wraplength=380)
        status.pack(anchor="w", fill="x")
        btns = tk.Frame(f, bg=P_BG)
        btns.pack(anchor="w", pady=(3, 0))
        tk.Frame(parent, bg=P_GOLD, height=1).pack(fill="x", pady=(8, 0))
        return status, btns

    def _build(self):
        inner = tk.Frame(self.root, bg=P_BG, padx=18, pady=12)
        inner.pack(padx=2, pady=2)
        tk.Label(inner, text="Poe2Tools Hub", bg=P_BG, fg=P_GOLD_HI, font=(P_FONT, 17, "bold")).pack()
        tk.Label(inner, text=f"Version {VERSION}", bg=P_BG, fg=P_MUTED,
                 font=(P_FONT, 9, "italic")).pack()
        tk.Frame(inner, bg=P_GOLD, height=1).pack(fill="x", pady=(8, 0))

        self.s_self, b = self._section(inner, "Hub-Update")
        self.b_self = PoeButton(b, "Jetzt prüfen", self.self_update, width=16)
        self.b_self.pack(side="left")
        self.self_info = None

        self.s_ee2, b = self._section(inner, "Exiled Exchange 2 – Preischeck")
        self.b_ee2_start = PoeButton(b, "Starten", self.ee2_start)
        self.b_ee2_start.pack(side="left", padx=(0, 6))
        self.b_ee2_update = PoeButton(b, "Installieren", self.ee2_install)
        self.b_ee2_update.pack(side="left")

        self.s_filter, b = self._section(inner, "Lootfilter (NeverSink)")
        st = ttk.Combobox(b, values=settings.FILTER_STRICTNESS, width=18, state="readonly")
        st.set(self.cfg["filter_strictness"])
        st.pack(side="left", padx=(0, 6))
        sy = ttk.Combobox(b, values=[s or "standard" for s in settings.FILTER_STYLES],
                          width=10, state="readonly")
        sy.set(self.cfg["filter_style"] or "standard")
        sy.pack(side="left", padx=(0, 6))

        def changed(_e=None):
            self.cfg["filter_strictness"] = st.get()
            self.cfg["filter_style"] = "" if sy.get() == "standard" else sy.get()
            settings.save(self.cfg)
            self.filter_update(force=True)
        st.bind("<<ComboboxSelected>>", changed)
        sy.bind("<<ComboboxSelected>>", changed)
        self.b_filter = PoeButton(b, "Jetzt prüfen", self.filter_update, width=11)
        self.b_filter.pack(side="left")

        self.s_vf, b = self._section(inner, "Wert-Filter (Basis-Filter + Items ab X Exalted hervorheben)")
        import valuefilter
        ns_label = "NeverSink (Hub)"
        ns_name = os.path.basename(lootfilter.target_file(self.cfg))[:-7]

        def base_values():
            return [ns_label] + [n for n in valuefilter.base_choices(self.cfg) if n != ns_name]

        vb = ttk.Combobox(b, values=base_values(), width=18, state="readonly",
                          postcommand=lambda: vb.configure(values=base_values()))
        vb.set(self.cfg.get("valuefilter_base") or ns_label)
        vb.pack(side="left", padx=(0, 8))

        def base_changed(_e=None):
            self.cfg["valuefilter_base"] = "" if vb.get() == ns_label else vb.get()
            settings.save(self.cfg)
            self.valuefilter_update(refresh=False)
        vb.bind("<<ComboboxSelected>>", base_changed)
        tk.Label(b, text="ab", bg=P_BG, fg=P_TEXT, font=(P_FONT, 10)).pack(side="left")
        self.vf_min = tk.StringVar(value=f"{float(self.cfg.get('valuefilter_min_ex', 3)):g}")
        tk.Entry(b, textvariable=self.vf_min, width=5, justify="right", bg=P_BG, fg=P_GOLD_HI,
                 insertbackground=P_GOLD_HI, font=(P_FONT, 10)).pack(side="left", padx=4)
        tk.Label(b, text="ex", bg=P_BG, fg=P_TEXT, font=(P_FONT, 10)).pack(side="left", padx=(0, 8))
        self.b_vf = PoeButton(b, "Schnell-Update", self.valuefilter_update, width=13)
        self.b_vf.pack(side="left")

        self.s_rune, b = self._section(inner, "Runeshape-Preise (Expedition)")
        self.b_rune = PoeButton(b, "Einschalten", self.rune_toggle)
        self.b_rune.pack(side="left", padx=(0, 6))
        PoeButton(b, "Debug (F11)", self.rune_debug, width=11).pack(side="left")

        self.s_hover, b = self._section(inner, "Hover-Preischeck (Strg+R über einem Item)")
        PoeButton(b, "Preise laden", self.reload_prices).pack(side="left")

        self.l_log = tk.Label(inner, text="", bg=P_BG, fg=P_MUTED, font=(P_FONT, 9),
                              wraplength=380, justify="left")
        self.l_log.pack(anchor="w", pady=(8, 0))
        PoeButton(inner, "Beenden", self.quit, width=20).pack(pady=(8, 0))

    def set_status(self, label, text, color=P_TEXT):
        self.q.put(("status", label, text, color))

    def _pump(self):
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "status":
                    _, label, text, color = item
                    label.config(text=text, fg=color)
                elif item[0] == "hover":
                    _, x, y, rows, h = item
                    self.price_label.show(x, y, rows, h, self.cfg["hover_seconds"])
                elif item[0] == "rs_show":
                    if self.rs_state.get("rs_enabled"):
                        self.rs_overlay.show(item[1], item[2])
                elif item[0] == "rs_hide":
                    self.rs_overlay.hide()
                elif item[0] == "es_show":
                    self.es_overlay.show(item[1], item[2])
                elif item[0] == "es_hide":
                    self.es_overlay.hide()
                elif item[0] == "call":
                    item[1]()
        except queue.Empty:
            pass
        # Queue oft leeren (Essence-Preise sollen sofort erscheinen), Statuszeilen seltener
        now = time.time()
        if now - self._live_t > 0.3:
            self._live_t = now
            self._refresh_live()
        self.root.after(40, self._pump)

    def _refresh_live(self):
        on = self.rs_state.get("rs_enabled")
        self.s_rune.config(text=(self.rs_state.get("rs_status", "startet …") if on else "aus")
                           + " · F8 an/aus · F11 Debug", fg=P_OK if on else P_TEXT)
        self.b_rune.config(text="Ausschalten" if on else "Einschalten")
        hk = "+".join(k.strip("<>").replace("ctrl", "Strg").upper() if len(k.strip("<>")) <= 2
                      else k.strip("<>").replace("ctrl", "Strg").capitalize()
                      for k in self.cfg["hover_hotkey"].split("+"))
        auto = "automatisch in Inventar/Truhe, sonst " if self.rs_state.get("auto_hover") else ""
        if self.rs_state.get("essence_auto"):
            auto = "Essence-Monster automatisch · " + auto
        panels = ", ".join(sorted((self.rs_state.get("panels") or (0, set()))[1]))
        self.s_hover.config(text=f"Maus über Item: {auto}{hk} · {self.prices.status}"
                                 + (f" · offen: {panels}" if panels else ""),
                            fg=P_ERR if "fehler" in self.prices.status.lower() else P_TEXT)

    # ------------------------------------------------------------- Aktionen
    def _bg(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def ee2_refresh(self, auto_install=False, autostart=False):
        def work():
            try:
                info = ee2.check(self.cfg)
                self.ee2_info = info
                running = ee2.is_running()
                if not info["installed"]:
                    self.set_status(self.s_ee2, f"Nicht installiert · neueste Version {info['remote']}",
                                    P_WARN)
                    if auto_install:
                        self.q.put(("call", self.ee2_install))
                    return
                lv = info["local"] or "?"
                if info["needs_update"]:
                    txt = f"Installiert {lv} · neu: {info['remote']}"
                    if running:
                        txt += " (EE2 aktualisiert sich selbst)"
                    self.set_status(self.s_ee2, txt, P_WARN)
                    if auto_install and not running:
                        self.q.put(("call", self.ee2_install))
                        return
                else:
                    self.set_status(self.s_ee2, f"Aktuell ({lv}) · {'läuft' if running else 'nicht gestartet'}",
                                    P_OK)
                if autostart and not running:
                    ee2.start(info["exe"])
                    self.set_status(self.s_ee2, f"Aktuell ({lv}) · gestartet", P_OK)
            except Exception as e:
                self.set_status(self.s_ee2, f"Fehler: {e}", P_ERR)
        self._bg(work)

    def ee2_start(self):
        exe, _ = ee2.find(self.cfg)
        if not exe:
            self.set_status(self.s_ee2, "Nicht installiert – erst „Installieren“", P_WARN)
            return
        if ee2.is_running():
            self.set_status(self.s_ee2, "Läuft bereits (Ctrl+D über einem Item)", P_OK)
            return
        ee2.start(exe)
        self.set_status(self.s_ee2, "Gestartet · Ctrl+D über einem Item", P_OK)

    def ee2_install(self):
        self.b_ee2_update.set_enabled(False)

        def work():
            try:
                info = self.ee2_info or ee2.check(self.cfg)
                if ee2.is_running():
                    raise RuntimeError("EE2 läuft – bitte erst beenden")
                self.set_status(self.s_ee2, f"Lade Version {info['remote']} …", P_MUTED)
                ver = ee2.install(info, progress=lambda p: self.set_status(
                    self.s_ee2, f"Lade Version {info['remote']} … {int(p * 100)} %", P_MUTED))
                self.set_status(self.s_ee2, f"Version {ver} installiert", P_OK)
                time.sleep(2)
                self.ee2_refresh(autostart=self.cfg["ee2_autostart"])
            except Exception as e:
                self.set_status(self.s_ee2, f"Installation fehlgeschlagen: {e}", P_ERR)
            finally:
                self.q.put(("call", lambda: self.b_ee2_update.set_enabled(True)))
        self._bg(work)

    def filter_update(self, force=False):
        if not self.cfg["filter_enabled"]:
            self.set_status(self.s_filter, "deaktiviert (hub_settings.json)", P_MUTED)
            return

        def work():
            try:
                self.set_status(self.s_filter, "prüfe …", P_MUTED)
                info = lootfilter.check(self.cfg)
                self.filter_info = info
                if info["needs_update"] or force:
                    ver, dest = lootfilter.install(self.cfg, info["tag"])
                    name = os.path.basename(dest)[:-7]
                    try:   # Wert-Filter baut auf NeverSink auf -> mit neuer Basis neu schreiben
                        import valuefilter
                        if os.path.exists(valuefilter.target_file(self.cfg)) and self.prices.entries:
                            valuefilter.write(self.cfg, self.prices)
                            log("[wertfilter] mit neuer NeverSink-Version neu geschrieben")
                    except Exception as e:
                        log(f"[wertfilter] Fehler nach NeverSink-Update: {e}")
                    self.set_status(
                        self.s_filter,
                        f"Version {ver} installiert ({info['reason']}) als „{name}“.\n"
                        f"Im Spiel: Optionen → Spiel → Item-Filter → Reload-Knopf, "
                        f"dann „{name}“ wählen.", P_WARN)
                else:
                    self.set_status(self.s_filter,
                                    f"Aktuell ({info['local']}) · {self.cfg['filter_strictness']}"
                                    f"{' · ' + self.cfg['filter_style'] if self.cfg['filter_style'] else ''}",
                                    P_OK)
            except Exception as e:
                self.set_status(self.s_filter, f"Fehler: {e}", P_ERR)
        self._bg(work)

    def self_update(self, check_only=False):
        """Hub-Update: prüfen; ist eins da und wurde der Knopf gedrückt -> installieren + neu starten."""
        import selfupdate
        if not selfupdate.repo():
            self.set_status(self.s_self, f"Version {VERSION} · keine Update-Quelle eingetragen", P_MUTED)
            return
        install = not check_only and self.self_info and self.self_info.get("needs_update")
        self.q.put(("call", lambda: self.b_self.set_enabled(False)))

        def work():
            try:
                if not install:
                    self.set_status(self.s_self, "prüfe …", P_MUTED)
                    info = selfupdate.check()
                    self.self_info = info
                    if info["needs_update"]:
                        self.set_status(self.s_self, f"Neue Version {info['remote']} verfügbar "
                                                     f"(installiert: {VERSION})", P_WARN)
                        self.q.put(("call", lambda: self.b_self.config(text="Update installieren")))
                        log(f"[update] neue Hub-Version {info['remote']} verfügbar")
                    else:
                        self.set_status(self.s_self, f"Aktuell (Version {VERSION})", P_OK)
                    return
                info = self.self_info
                self.set_status(self.s_self, f"lade Version {info['remote']} …", P_MUTED)
                selfupdate.install(info, log, progress=lambda p: self.set_status(
                    self.s_self, f"lade Version {info['remote']} … {p:.0%}", P_MUTED))
                self.set_status(self.s_self, f"Version {info['remote']} installiert – Hub startet neu …", P_OK)
                selfupdate.restart()
                self.q.put(("call", self.quit))
            except Exception as e:
                self.set_status(self.s_self, f"Update-Fehler: {e}", P_ERR)
                log(f"[update] Fehler: {e}")
            finally:
                self.q.put(("call", lambda: self.b_self.set_enabled(True)))
        self._bg(work)

    def valuefilter_update(self, refresh=True):
        """Preise frisch von poe.ninja holen und den Wert-Filter neu schreiben."""
        import valuefilter
        try:
            mn = float(self.vf_min.get().replace(",", "."))
            if mn <= 0:
                raise ValueError
        except ValueError:
            self.set_status(self.s_vf, "Bitte eine Zahl > 0 eingeben (Exalted)", P_ERR)
            return
        if mn != self.cfg.get("valuefilter_min_ex"):
            self.cfg["valuefilter_min_ex"] = mn
            settings.save(self.cfg)
        self.b_vf.set_enabled(False)

        def work():
            try:
                if refresh:
                    self.set_status(self.s_vf, "lade Preise von poe.ninja …", P_MUTED)
                    self.prices.refresh(log)
                dest, count, skipped = valuefilter.write(self.cfg, self.prices)
                name = os.path.basename(dest)[:-7]
                log(f"[wertfilter] {count} Items ab {mn:g} ex → {dest}")
                if skipped:
                    log("[wertfilter] ausgelassen (kein bekannter Basistyp): "
                        + ", ".join(f"{b} ({v:.0f} ex)" for v, b in skipped))
                self.set_status(self.s_vf, f"{self.cfg.get('valuefilter_base') or 'NeverSink'} + {count} Items ab {mn:g} ex aufgewertet · Stand {time.strftime('%H:%M')} · "
                                           f"„{name}“" + (f" · {len(skipped)} ausgelassen (siehe Log)"
                                                         if skipped else "")
                                + f"\nIm Spiel: Item-Filter „{name}“ wählen bzw. Reload-Knopf.", P_OK)
            except Exception as e:
                self.set_status(self.s_vf, f"Fehler: {e}", P_ERR)
            finally:
                self.q.put(("call", lambda: self.b_vf.set_enabled(True)))
        self._bg(work)

    def rune_toggle(self):
        self.rs_state["rs_enabled"] = not self.rs_state.get("rs_enabled")
        if not self.rs_state["rs_enabled"]:
            self.q.put(("rs_hide",))

    def rune_debug(self):
        self.rs_state["rs_dump"] = True
        log("[runeshape] nächster Scan wird gespeichert (PoE muss im Vordergrund sein)")

    def reload_prices(self):
        self._bg(lambda: self.prices.refresh(log))

    def _hover_result(self, x, y, rows, h):
        self.q.put(("hover", x, y, rows, h))

    # ---------------------------------------------------------- Hintergrund
    def _start_background(self):
        fresh = self.prices.load_cache()

        def price_loop():
            if not fresh:
                self.prices.refresh(log)
            while True:
                time.sleep(30 * 60)
                self.prices.refresh(log)
                # Wert-Filter mitziehen, wenn er schon einmal erzeugt wurde
                try:
                    import valuefilter
                    if os.path.exists(valuefilter.target_file(self.cfg)):
                        valuefilter.write(self.cfg, self.prices)
                        log("[wertfilter] automatisch mit neuen Preisen aktualisiert")
                except Exception as e:
                    log(f"[wertfilter] Auto-Update fehlgeschlagen: {e}")

        def update_loop():
            first = True
            while True:
                self.self_update(check_only=True)
                if self.cfg["ee2_enabled"]:
                    self.ee2_refresh(auto_install=self.cfg["ee2_auto_install"],
                                     autostart=first and self.cfg["ee2_autostart"])
                self.filter_update()
                first = False
                time.sleep(max(1, self.cfg["update_check_hours"]) * 3600)

        self._bg(price_loop)
        ocr.preload(log)
        keys = {"<f8>": lambda: self.q.put(("call", self.rune_toggle)),
                "<f11>": self.rune_debug}
        if self.cfg["hover_enabled"]:
            keys[self.cfg["hover_hotkey"]] = self.hover.trigger
        else:
            self.s_hover.config(text="deaktiviert")
        try:
            from hotkeys import Hotkeys
            self.hk = Hotkeys(keys, log)
            self.hk.start()
            log(f"[hub] Tasten aktiv: {', '.join(keys)}")
        except Exception as e:
            log(f"[hub] Hotkeys nicht verfügbar: {e}")
        if self.cfg["runeshape_enabled"] or self.rs_state["auto_hover"]:
            RuneshapeScanner(self.prices, self.q, self.rs_state, poe_window, log).start()
        import essences
        self.es_watch = essences.EssenceWatcher(
            self.prices, self.rs_state, poe_window,
            show=lambda rows, win: self.q.put(("es_show", self._es_labels(rows, win), win)),
            hide=lambda: self.q.put(("es_hide",)),
            active=lambda: not self._panel_open(), log=log)
        self.es_watch.start()
        if self.rs_state["auto_hover"] or self.rs_state["essence_auto"]:
            self._bg(self.auto_hover_loop)
        if not self.cfg["ee2_enabled"]:
            self.s_ee2.config(text="deaktiviert")
        self._bg(update_loop)

    def auto_hover_loop(self):
        """Automatische Preise beim Hovern (Maus kurz stillhalten):
        - Inventar/Truhe offen -> Item-Tooltip lesen (Hover-Preis)
        - sonst (in der Map) -> Essence-Monster-Tooltip lesen (Essence-Preise)"""
        from hoverprice import cursor_pos

        def dist(a, b):
            return abs(a[0] - b[0]) + abs(a[1] - b[1])

        last, still, checked, shown = None, 0.0, None, None
        es_checked, es_shown, es_last_t = None, None, 0.0
        hide = lambda: self.q.put(("call", self.price_label.win.withdraw))
        while True:
            time.sleep(0.1)
            try:
                win = poe_window()
                if not win:
                    if shown:
                        hide()
                    if es_shown:
                        self.q.put(("es_hide",))
                    last, checked, shown, es_checked, es_shown = None, None, None, None, None
                    continue
                pos = cursor_pos()
                if last is None or dist(pos, last) > 6:
                    last, still = pos, time.time()
                    if shown and dist(pos, shown) > 40:
                        hide()
                        shown = None
                    if es_shown and self.es_watch.det.ready():
                        es_shown = None     # gelernt: EssenceWatcher zeigt/versteckt jetzt selbst
                    elif es_shown and dist(pos, es_shown) > 60:
                        self.q.put(("es_hide",))
                        es_shown = None
                    continue
                rest = time.time() - still
                panel_open = self._panel_open()
                learned = self.es_watch.det.ready()   # dann übernimmt der EssenceWatcher
                if panel_open and self.rs_state.get("auto_hover"):
                    if rest >= 0.3 and (checked is None or dist(pos, checked) > 25):
                        if self.hover.trigger(auto=True):
                            checked = shown = pos
                elif not panel_open and not learned and self.rs_state.get("essence_auto"):
                    # Lernphase: langsamer OCR-Weg, bis die Tooltip-Kopfzeile bekannt ist
                    if rest >= 0.25 and (es_checked is None or dist(pos, es_checked) > 25) \
                            and time.time() - es_last_t > 0.5:
                        es_checked, es_last_t = pos, time.time()
                        if self.essence_check(win, pos):
                            es_shown = pos
            except Exception as e:
                log(f"[auto-hover] {e}")
                time.sleep(1)

    def _panel_open(self):
        return time.time() - self.rs_state.get("panels_seen", 0) < 4

    def essence_check(self, win, pos):
        """Lernphase: Essence-Tooltip rund um den Cursor per OCR lesen, Preise anzeigen und
        die Kopfzeile als Vorlage für den schnellen EssenceWatcher lernen."""
        import mss
        import numpy as np
        import essences
        if self.es_idx is None or self.es_idx_ts != self.prices.updated:
            self.es_idx, self.es_idx_ts = essences.build_index(self.prices), self.prices.updated
        H, W, L, T = win["height"], win["width"], win["left"], win["top"]
        cx, cy = pos[0] - L, pos[1] - T
        x0, x1 = max(0, int(cx - 0.6 * H)), min(W, int(cx + 0.6 * H))
        y0, y1 = max(0, int(cy - 0.75 * H)), min(H, int(cy + 0.25 * H))
        if x1 - x0 < 50 or y1 - y0 < 50:
            return False
        with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
            full = np.ascontiguousarray(np.array(sct.grab(
                {"left": L, "top": T, "width": W, "height": H}))[..., :3][..., ::-1])
        # eigene Labels aus dem Bild nehmen (Fensterkoordinaten)
        for key in ("es_rects", "rs_rects"):
            for (lx, ly, lw, lh) in list(self.rs_state.get(key) or []):
                full[max(0, int(ly) - 6):int(ly + lh) + 6, max(0, int(lx) - 6):int(lx + lw) + 6] = 0
        t0 = time.perf_counter()
        rows, header = essences.scan(full[y0:y1, x0:x1], self.prices, self.es_idx, want_header=True)
        if not rows:
            self.q.put(("es_hide",))
            return False
        ms = (time.perf_counter() - t0) * 1000
        # in Fensterkoordinaten umrechnen
        for r in rows:
            for k in ("x0", "x1", "right"):
                r[k] += x0
            for k in ("y0", "y1", "y"):
                r[k] += y0
        if header:
            header = (header[0] + x0, header[1] + y0, header[2] + x0, header[3] + y0)
            self.es_watch.learn(full, rows, header, H)
        names = ", ".join(r["name"] or f"? ({r['text']})" for r in rows)
        log(f"[essence] {names} · Lernphase, OCR {ms:.0f} ms"
            + ("" if header else " · Kopfzeile nicht gelesen, noch keine Vorlage"))
        self.q.put(("es_show", self._es_labels(rows, win), win))
        return True

    def _es_labels(self, rows, win):
        """rows in Fensterkoordinaten -> Overlay-Labels (Preis je Zeile + Summe)."""
        H = win["height"]
        labels = []
        lx = rows[0]["right"] + 0.012 * H
        # Zeilenabstand im Tooltip -> Label-Größe so wählen, dass nichts überlappt
        ys = sorted(r["y"] for r in rows)
        gap = min((b - a for a, b in zip(ys, ys[1:])), default=0.04 * H)
        sc = max(0.55, min(1.0, (gap * 0.92) / (42 * H / 1440)))
        for r in rows:
            y = r["y"]
            base = {"x": lx, "y": y, "qty": 1, "per_conv": {}, "scale": sc, "best_text": ""}
            if r["value"]:
                labels.append({**base, "total": r["value"], "conv": self.prices.convert(r["value"])})
            else:
                labels.append({**base, "note": r["note"], "conv": {}})
        priced = [l for l in labels if l.get("total")]
        if len(priced) >= 2:
            best = max(l["total"] for l in priced)
            for l in priced:
                l["best"] = l["total"] == best
            total = sum(l["total"] for l in priced)
            labels.append({"x": lx, "y": max(l["y"] for l in labels) + gap * 0.5 + 0.035 * H, "qty": 1,
                           "total": total, "conv": self.prices.convert(total), "per_conv": {},
                           "caption": f"Summe ({len(priced)} Essences)", "scale": sc})
        return labels

    def quit(self):
        try:
            self.hk.stop()
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def setup_logging():
    """Ohne Konsole (pythonw): alle Ausgaben und Fehler in hub_log.txt schreiben."""
    path = os.path.join(settings.ROOT_DIR, "hub_log.txt")
    try:
        if os.path.exists(path):
            os.replace(path, os.path.join(settings.ROOT_DIR, "hub_log_vorher.txt"))
        f = open(path, "w", encoding="utf-8", buffering=1)
    except OSError:
        return
    console = sys.stdout

    class Tee:
        def write(self, s):
            f.write(s)
            if console:
                try:
                    console.write(s)
                except Exception:
                    pass

        def flush(self):
            f.flush()

    sys.stdout = sys.stderr = Tee()

    def thread_hook(args):
        import traceback
        traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback)
    threading.excepthook = thread_hook


def main():
    setup_logging()
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    log(f"Poe2Tools Hub {VERSION} startet …")
    Hub().run()


if __name__ == "__main__":
    main()
