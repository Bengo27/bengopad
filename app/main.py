"""Bengo Pad - play PS5 with keyboard & mouse over Remote Play."""
import ctypes
import logging
import os
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, simpledialog, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
from mapper import Mapper  # noqa: E402

APP = "Bengo Pad"
VERSION = "1.3.1"

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # pylint: disable=broad-except
    pass
try:
    ctypes.windll.winmm.timeBeginPeriod(1)
except Exception:  # pylint: disable=broad-except
    pass

logging.basicConfig(
    filename=os.path.join(config.config_dir(), "log.txt"), filemode="w",
    level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

import rp  # noqa: E402  (after logging setup)
import updater  # noqa: E402
from hooks import InputHooks  # noqa: E402

# ---------- look ----------
THEMES = {
    "dark": dict(BG="#0e1016", SIDE="#14171f", CARD="#181b24", CARD2="#1f2330",
                 LINE="#2a2f3d", INK="#eef0f5", MUTED="#8b91a3", ACCENT="#ff6a2b",
                 ACCENT_HI="#ff8350", GREEN="#2fd67b", AMBER="#ffb020", RED="#ff4d5e",
                 PILL="#232837", PAD="#262b3a", BODY="#151821", GLOW="#ff6a2b",
                 CAVITY="#1a1e29", ON_ACCENT="#16100c", HOT="#3a2a12"),
    "light": dict(BG="#eef1f6", SIDE="#ffffff", CARD="#ffffff", CARD2="#f3f5f9",
                  LINE="#dde2ea", INK="#151821", MUTED="#6b7385", ACCENT="#f2561a",
                  ACCENT_HI="#ff6a2b", GREEN="#17a85a", AMBER="#d98a00", RED="#e0364a",
                  PILL="#ffffff", PAD="#e6eaf1", BODY="#fbfcfe", GLOW="#f2561a",
                  CAVITY="#f0f3f8", ON_ACCENT="#ffffff", HOT="#fff1d6"),
}


def set_theme(name):
    globals().update(THEMES.get(name, THEMES["dark"]))


set_theme("dark")
FONT = "Segoe UI"


def beep(on: bool):
    def _b():
        try:
            import winsound
            winsound.Beep(1200 if on else 500, 80)
        except Exception:  # pylint: disable=broad-except
            pass
    threading.Thread(target=_b, daemon=True).start()


def card(parent, **kw):
    return tk.Frame(parent, bg=CARD, highlightbackground=LINE, highlightthickness=1, **kw)


def flat_button(parent, text, command, primary=False, **kw):
    bg = ACCENT if primary else CARD2
    fg = ON_ACCENT if primary else INK
    b = tk.Button(parent, text=text, command=command, bg=bg, fg=fg, bd=0, relief="flat",
                  activebackground=ACCENT_HI if primary else PAD,
                  activeforeground=fg, font=(FONT, 11, "bold"),
                  padx=18, pady=7, cursor="hand2", highlightthickness=1,
                  highlightbackground=ACCENT if primary else LINE, **kw)
    hover = ACCENT_HI if primary else PAD
    b.bind("<Enter>", lambda _e: b.config(bg=hover) if str(b["state"]) != "disabled" else None)
    b.bind("<Leave>", lambda _e: b.config(bg=bg))
    return b


# Where each button's label sits on the controller drawing (canvas 880 x 620)
SPOTS = {
    "L2": (230, 52), "R2": (650, 52),
    "L1": (230, 108), "R1": (650, 108),
    "UP": (190, 186), "LEFT": (62, 270), "RIGHT": (316, 290), "DOWN": (190, 352),
    "SHARE": (300, 222), "TOUCHPAD": (440, 160), "OPTIONS": (582, 222),
    "TRIANGLE": (700, 166), "SQUARE": (578, 290), "CIRCLE": (826, 270), "CROSS": (700, 372),
    "LS_UP": (355, 322), "LS_LEFT": (250, 386), "LS_RIGHT": (450, 386), "LS_DOWN": (355, 452),
    "PS": (440, 500),
}
INSIDE = {"L3": (355, 386), "R3": (545, 386)}   # text drawn on the sticks


class App:
    def __init__(self):
        self.cfg = config.load()
        set_theme(self.cfg.get("theme", "dark"))
        self.mapper = Mapper(self.cfg)
        self.ui_q = queue.Queue()
        self.link = rp.Link(self.mapper, lambda s: self.ui_q.put(("status", s)))
        self.link.log_dir = config.config_dir()
        self.link.on_vehicle = self._auto_vehicle
        self.hooks = InputHooks(self.mapper, self.toggle_capture, self.toggle_vehicle,
                                self.cfg, self.toggle_minigame)
        self.hooks.on_air = self.toggle_air
        self.hooks.on_marker = lambda t: self.ui_q.put(("call", lambda: self._mark(t, True)))
        self.consoles = {}          # ip -> discovery info
        self.linked = None
        self.conn_state = "Not connected"
        self._listening = None
        self._update = None

        self.root = tk.Tk()
        self.root.title(f"{APP} {VERSION}")
        self.root.geometry("1220x900")
        self.root.minsize(1100, 780)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self._style()
        self._build()
        self._fix_clipboard_keys()
        self._start_tray()
        self.hooks.start()
        self.root.after(50, self._poll)
        self.root.after(300, self._scan)
        self._refresh_account()
        self._check_updates()

    def _check_updates(self):
        """Look for a new version now and every 2 minutes (always the newest one)."""
        self._bg(lambda: updater.check(VERSION), self._update_found, quiet=True)
        self.root.after(2 * 60 * 1000, self._check_updates)

    def check_updates_now(self):
        self.upd_status.config(text="Checking…", fg=MUTED)

        def done(res):
            if res:
                self._update_found(res)
                self.upd_status.config(text=f"Version {res[0]} is available — click the green "
                                       "Update button at the top.", fg=GREEN)
            else:
                self.upd_status.config(text=f"You have the newest version ({VERSION}).", fg=MUTED)

        def fail():
            try:
                return updater.check(VERSION)
            except Exception as exc:  # pylint: disable=broad-except
                self.ui_q.put(("call", lambda: self.upd_status.config(
                    text=f"Could not check: {exc}", fg=RED)))
                raise
        self._bg(fail, done, quiet=True)

    # ================= layout =================
    def _style(self):
        self.root.configure(bg=BG)
        for w in ("Checkbutton", "Radiobutton"):
            self.root.option_add(f"*{w}.foreground", INK)
            self.root.option_add(f"*{w}.activeForeground", INK)
            self.root.option_add(f"*{w}.selectColor", CARD2)
            self.root.option_add(f"*{w}.highlightThickness", 0)
            self.root.option_add(f"*{w}.activeBackground", CARD)
            self.root.option_add(f"*{w}.borderWidth", 0)
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("TCombobox", fieldbackground=CARD2, background=CARD2, foreground=INK,
                     padding=6, arrowsize=16, bordercolor=LINE, arrowcolor=INK,
                     lightcolor=CARD2, darkcolor=CARD2, selectbackground=CARD2,
                     selectforeground=INK, insertcolor=INK)
        st.map("TCombobox", fieldbackground=[("readonly", CARD2)],
               foreground=[("readonly", INK)])
        self.root.option_add("*TCombobox*Listbox.background", CARD2)
        self.root.option_add("*TCombobox*Listbox.foreground", INK)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        st.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=INK,
                     rowheight=32, font=(FONT, 11), bordercolor=LINE, borderwidth=0)
        st.map("Treeview", background=[("selected", PAD)], foreground=[("selected", ACCENT)])
        st.configure("Treeview.Heading", font=(FONT, 11, "bold"), background=CARD2,
                     foreground=MUTED, relief="flat", bordercolor=LINE)
        st.map("Treeview.Heading", background=[("active", PAD)])
        st.configure("Horizontal.TScale", background=CARD, troughcolor=PAD,
                     bordercolor=CARD, lightcolor=ACCENT, darkcolor=ACCENT)

    def _build(self):
        bar = tk.Frame(self.root, bg=SIDE)
        bar.pack(fill="x")
        logo = tk.Frame(bar, bg=SIDE)
        logo.pack(side="left", padx=(22, 30), pady=12)
        mark = tk.Canvas(logo, width=34, height=34, bg=SIDE, highlightthickness=0)
        mark.pack(side="left")
        mark.create_polygon(17, 2, 32, 10, 32, 24, 17, 32, 2, 24, 2, 10, fill=ACCENT, outline="")
        mark.create_text(17, 17, text="B", fill=ON_ACCENT, font=(FONT, 15, "bold"))
        tk.Label(logo, text=" BENGO", bg=SIDE, fg=INK, font=(FONT, 16, "bold")).pack(side="left")
        tk.Label(logo, text="PAD", bg=SIDE, fg=ACCENT, font=(FONT, 16, "bold")).pack(side="left")

        tabs = tk.Frame(bar, bg=SIDE)
        tabs.pack(side="left", fill="y")
        tk.Label(bar, text=f"v{VERSION}", bg=SIDE, fg=MUTED,
                 font=(FONT, 10)).pack(side="right", padx=(8, 22))
        dark = self.cfg.get("theme", "dark") == "dark"
        tgl = tk.Label(bar, text="☀  Light" if dark else "☾  Dark", bg=CARD2, fg=INK,
                       font=(FONT, 10, "bold"), padx=12, pady=5, cursor="hand2")
        tgl.pack(side="right")
        tgl.bind("<Button-1>", lambda _e: self.apply_theme("light" if dark else "dark"))
        tk.Frame(self.root, bg=LINE, height=1).pack(fill="x")

        self.pages = {}
        self.nav = {}
        main = tk.Frame(self.root, bg=BG)
        main.pack(fill="both", expand=True, padx=22, pady=16)
        self._build_top(main)
        self.page_host = tk.Frame(main, bg=BG)
        self.page_host.pack(fill="both", expand=True, pady=(12, 0))

        for name, builder in [("Controller", self._page_controller),
                              ("Keys", self._page_keys),
                              ("Combos", self._page_combos),
                              ("Mouse", self._page_mouse),
                              ("Games", self._page_games),
                              ("Settings", self._page_extras)]:
            t = tk.Frame(tabs, bg=SIDE, cursor="hand2")
            t.pack(side="left", fill="y", padx=2)
            lbl = tk.Label(t, text=name, bg=SIDE, fg=MUTED, font=(FONT, 12, "bold"),
                           padx=16, pady=14, cursor="hand2")
            lbl.pack()
            line = tk.Frame(t, bg=SIDE, height=3)
            line.pack(fill="x", side="bottom")
            for w in (t, lbl):
                w.bind("<Button-1>", lambda _e, n=name: self.show_page(n))
            self.nav[name] = (lbl, line)
            frame = tk.Frame(self.page_host, bg=BG)
            builder(frame)
            self.pages[name] = frame
        self.show_page("Controller")

    def apply_theme(self, name):
        """Switch dark / light: rebuild the window with the new colors."""
        self.cfg["theme"] = name
        config.save(self.cfg)
        set_theme(name)
        page = getattr(self, "_page", "Controller")
        for w in self.root.winfo_children():
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        self._lit = set()
        self._style()
        self._build()
        self.show_page(page)
        self._paint_top_status()
        self._paint_info()
        if self._update:
            self._update_found(self._update)

    def show_page(self, name):
        self._page = name
        for n, f in self.pages.items():
            f.pack_forget()
            lbl, line = self.nav[n]
            lbl.config(fg=MUTED)
            line.config(bg=SIDE)
        self.pages[name].pack(fill="both", expand=True)
        lbl, line = self.nav[name]
        lbl.config(fg=INK)
        line.config(bg=ACCENT)
        if name == "Keys":
            self._fill_keys()
        elif name == "Combos":
            self._fill_combos()

    def _build_top(self, parent):
        top = card(parent)
        top.pack(fill="x")
        row = tk.Frame(top, bg=CARD)
        row.pack(fill="x", padx=16, pady=12)
        tk.Label(row, text="PS5", bg=CARD, fg=MUTED, font=(FONT, 11)).pack(side="left", padx=(0, 10))
        self.host_var = tk.StringVar(value=self.cfg.get("host", ""))
        self.host_box = ttk.Combobox(row, textvariable=self.host_var, width=24, font=(FONT, 12))
        self.host_box.pack(side="left")
        self.host_box.bind("<<ComboboxSelected>>", lambda _e: self._host_changed())
        self.host_box.bind("<FocusOut>", lambda _e: self._host_changed())
        flat_button(row, "Pair…", self.link_wizard).pack(side="left", padx=(12, 6))
        self.connect_btn = flat_button(row, "Connect", self.connect_toggle, primary=True)
        self.connect_btn.pack(side="left", padx=6)
        self.update_btn = flat_button(row, "Update", self.do_update)
        self.top_status = tk.Label(row, text="scanning, no PS5 yet", bg=CARD, fg=MUTED,
                                   font=(FONT, 11))
        self.top_status.pack(side="right")

        tk.Frame(top, bg=LINE, height=1).pack(fill="x", padx=16)
        irow = tk.Frame(top, bg=CARD)
        irow.pack(fill="x", padx=16, pady=10)
        self.dot = tk.Canvas(irow, width=16, height=16, bg=CARD, highlightthickness=0)
        self.dot.pack(side="left", anchor="n", pady=4)
        self.dot_id = self.dot.create_oval(2, 2, 14, 14, fill=MUTED, outline="")
        texts = tk.Frame(irow, bg=CARD)
        texts.pack(side="left", fill="x", expand=True, padx=10)
        self.info_main = tk.Label(texts, text="", bg=CARD, fg=INK, font=(FONT, 12, "bold"),
                                  anchor="w", justify="left", wraplength=640)
        self.info_main.pack(fill="x")
        self.info_sub = tk.Label(texts, text="Double-click any button on the controller to change its key.",
                                 bg=CARD, fg=MUTED, font=(FONT, 11), anchor="w")
        self.info_sub.pack(fill="x", pady=(2, 0))
        self.play_chip = tk.Label(irow, text="", bg=PAD, fg=INK, font=(FONT, 12, "bold"),
                                  padx=14, pady=8)
        self.play_chip.pack(side="right")
        self._paint_info()

    # ---------- Controller page ----------
    def _page_controller(self, f):
        box = card(f)
        box.pack(fill="both", expand=True)
        self.cv = tk.Canvas(box, width=880, height=620, bg=CARD, highlightthickness=0)
        self.cv.pack(expand=True, pady=2)
        self._draw_pad()
        self._draw_labels()

    def _draw_pad(self):
        c = self.cv
        # triggers / bumpers
        for x0 in (150, 570):
            c.create_rectangle(x0, 26, x0 + 160, 82, fill=PAD, outline="")
            c.create_rectangle(x0 - 10, 88, x0 + 170, 126, fill=PAD, outline="")
        body = [190, 132, 330, 120, 550, 120, 690, 132, 760, 190, 800, 300, 825, 410,
                815, 490, 750, 515, 690, 480, 630, 440, 250, 440, 190, 480, 130, 515,
                65, 490, 55, 410, 80, 300, 120, 190]
        c.create_polygon(body, smooth=True, fill=BODY, outline=GLOW, width=2)
        c.create_rectangle(375, 135, 505, 280, fill=CARD2, outline=LINE, width=2)
        for x in (300, 580):  # create / options slots
            c.create_rectangle(x - 6, 160, x + 6, 195, fill=PAD, outline="")
        # d-pad
        cx, cy = 190, 270
        for dx, dy, ch in ((0, -42, "▲"), (0, 42, "▼"), (-42, 0, "◀"), (42, 0, "▶")):
            c.create_rectangle(cx + dx - 19, cy + dy - 19, cx + dx + 19, cy + dy + 19,
                               fill=PAD, outline="")
            c.create_text(cx + dx, cy + dy, text=ch, fill=MUTED, font=(FONT, 13))
        # face buttons
        fx, fy = 700, 270
        for dx, dy, ch in ((0, -50, "△"), (-50, 0, "□"), (50, 0, "○"), (0, 50, "✕")):
            c.create_oval(fx + dx - 24, fy + dy - 24, fx + dx + 24, fy + dy + 24,
                          fill=PAD, outline="")
            c.create_text(fx + dx, fy + dy, text=ch, fill=MUTED, font=(FONT, 20))
        # sticks
        c.create_oval(250, 310, 640, 470, fill=CAVITY, outline="")
        for sx in (355, 545):
            c.create_oval(sx - 50, 336, sx + 50, 436, fill=PAD, outline="")
            c.create_oval(sx - 34, 352, sx + 34, 420, fill=CARD2, outline=LINE, width=2)
        c.create_oval(428, 410, 452, 434, fill=PAD, outline="")
        c.create_text(440, 422, text="PS", fill=MUTED, font=(FONT, 7, "bold"))

    def _pill(self, x, y, text, tag, hot=False):
        c = self.cv
        c.delete(tag)
        t = c.create_text(x, y, text=text, font=(FONT, 11, "bold"), fill=INK, tags=(tag, "pill"))
        x0, y0, x1, y1 = c.bbox(t)
        r = 12
        pts = [x0 - r, y0 - 5, x1 + r, y0 - 5, x1 + r, y1 + 5, x0 - r, y1 + 5]
        bg = c.create_polygon(
            [pts[0] + r, pts[1], pts[2] - r, pts[1], pts[2], pts[1], pts[2], pts[1] + r,
             pts[2], pts[5] - r, pts[2], pts[5], pts[2] - r, pts[5], pts[0] + r, pts[5],
             pts[0], pts[5], pts[0], pts[5] - r, pts[0], pts[1] + r, pts[0], pts[1]],
            smooth=True, fill=HOT if hot else PILL, outline=AMBER if hot else LINE,
            width=2 if hot else 1, tags=(tag, "pill"))
        c.tag_raise(t)
        return bg

    def _draw_labels(self):
        b = self.cfg["buttons"]
        for btn, (x, y) in SPOTS.items():
            hot = self._listening == btn
            label = "press a key…" if hot else \
                f"{config.BUTTON_LABELS[btn]} → {config.key_label(b.get(btn, ''))}"
            tag = f"lbl_{btn}"
            self._pill(x, y, label, tag, hot)
            self.cv.tag_bind(tag, "<Double-Button-1>", lambda _e, k=btn: self.rebind(k))
            self.cv.tag_bind(tag, "<Button-3>", lambda _e, k=btn: self.clear_button(k))
            self.cv.tag_bind(tag, "<Enter>", lambda _e: self.cv.config(cursor="hand2"))
            self.cv.tag_bind(tag, "<Leave>", lambda _e: self.cv.config(cursor=""))
        for btn, (x, y) in INSIDE.items():
            tag = f"lbl_{btn}"
            self.cv.delete(tag)
            hot = self._listening == btn
            txt = "press…" if hot else f"{btn} →\n{config.key_label(b.get(btn, ''))}"
            self.cv.create_text(x, y, text=txt, font=(FONT, 10, "bold"), justify="center",
                                fill=AMBER if hot else INK, tags=(tag,))
            self.cv.create_oval(x - 34, y - 34, x + 34, y + 34, outline="", fill="",
                                tags=(tag,))
            self.cv.tag_bind(tag, "<Double-Button-1>", lambda _e, k=btn: self.rebind(k))
            self.cv.tag_bind(tag, "<Button-3>", lambda _e, k=btn: self.clear_button(k))
        # fixed + combos + start key
        self._pill(545, 452, "RS → Mouse", "lbl_RS")
        combos = "   ".join(f"{config.key_label(c['key'])} → {c['buttons'].replace('+', ' + ')}"
                            for c in self.cfg.get("combos", [])) or "no combos"
        self._pill(440, 550, combos, "lbl_combos")
        self.cv.tag_bind("lbl_combos", "<Double-Button-1>", lambda _e: self.show_page("Combos"))
        hot = self._listening == "__toggle__"
        self._pill(440, 600, "press a key…" if hot else
                   f"Start / stop playing → {config.key_label(self.cfg['toggle_key'])}",
                   "lbl_toggle", hot)
        self.cv.tag_bind("lbl_toggle", "<Double-Button-1>", lambda _e: self.rebind("__toggle__"))

    # ---------- Keys page ----------
    def _page_keys(self, f):
        box = card(f)
        box.pack(fill="both", expand=True)
        tk.Label(box, text="Every controller button and its key. Double-click a row to change it, "
                 "Delete to clear it.", bg=CARD, fg=MUTED, font=(FONT, 11)).pack(anchor="w", padx=16, pady=(14, 8))
        self.keys_tv = ttk.Treeview(box, columns=("btn", "key"), show="headings", height=18)
        self.keys_tv.heading("btn", text="Controller")
        self.keys_tv.heading("key", text="Key / mouse")
        self.keys_tv.column("btn", width=260)
        self.keys_tv.column("key", width=260)
        self.keys_tv.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.keys_tv.bind("<Double-Button-1>", lambda _e: self._keys_action(self.rebind))
        self.keys_tv.bind("<Delete>", lambda _e: self._keys_action(self.clear_button))

    def _keys_action(self, fn):
        sel = self.keys_tv.selection()
        if sel:
            fn(sel[0])

    def _fill_keys(self):
        tv = self.keys_tv
        tv.delete(*tv.get_children())
        for btn, label in config.BUTTON_LABELS.items():
            key = "press a key…" if self._listening == btn else \
                config.key_label(self.cfg["buttons"].get(btn, ""))
            tv.insert("", "end", iid=btn, values=(label, key))

    # ---------- Combos page ----------
    def _page_combos(self, f):
        box = card(f)
        box.pack(fill="both", expand=True)
        tk.Label(box, text="A combo is one key that presses several controller buttons at once "
                 "(e.g. Mouse 4 → L3 + R3 for the special ability).", bg=CARD, fg=MUTED,
                 font=(FONT, 11)).pack(anchor="w", padx=16, pady=(14, 8))
        self.combo_tv = ttk.Treeview(box, columns=("key", "btns"), show="headings", height=10)
        self.combo_tv.heading("key", text="Key")
        self.combo_tv.heading("btns", text="Presses")
        self.combo_tv.column("key", width=200)
        self.combo_tv.column("btns", width=360)
        self.combo_tv.pack(fill="x", padx=16)
        row = tk.Frame(box, bg=CARD)
        row.pack(fill="x", padx=16, pady=12)
        flat_button(row, "Add combo", self.add_combo, primary=True).pack(side="left")
        flat_button(row, "Remove", self.remove_combo).pack(side="left", padx=8)
        self.combo_hint = tk.Label(box, text="", bg=CARD, fg=AMBER, font=(FONT, 11, "bold"))
        self.combo_hint.pack(anchor="w", padx=16)

    def _fill_combos(self):
        tv = self.combo_tv
        tv.delete(*tv.get_children())
        for i, c in enumerate(self.cfg.get("combos", [])):
            tv.insert("", "end", iid=str(i),
                      values=(config.key_label(c["key"]), c["buttons"].replace("+", " + ")))

    def add_combo(self):
        dlg = tk.Toplevel(self.root, bg=CARD)
        dlg.title("New combo")
        dlg.transient(self.root)
        tk.Label(dlg, text="Which buttons should the key press together?", bg=CARD,
                 font=(FONT, 12, "bold")).pack(padx=16, pady=(14, 8), anchor="w")
        grid = tk.Frame(dlg, bg=CARD)
        grid.pack(padx=16)
        vars_ = {}
        for i, (btn, label) in enumerate(config.BUTTON_LABELS.items()):
            v = tk.BooleanVar()
            tk.Checkbutton(grid, text=label, variable=v, bg=CARD, font=(FONT, 11),
                           anchor="w").grid(row=i // 4, column=i % 4, sticky="w", padx=6, pady=2)
            vars_[btn] = v

        def ok():
            chosen = [b for b, v in vars_.items() if v.get()]
            dlg.destroy()
            if len(chosen) < 1:
                return
            self.combo_hint.config(text="Now press the key or mouse button for this combo…")
            self.hooks.listen(lambda name: self.ui_q.put(("call", lambda: self._combo_key(name, chosen))))
        flat_button(dlg, "Next: choose the key", ok, primary=True).pack(pady=14)

    def _combo_key(self, name, buttons):
        self.combo_hint.config(text="")
        if name == "BACKSPACE":
            return
        if name == self.cfg["toggle_key"]:
            messagebox.showinfo(APP, f"{config.key_label(name)} is the start/stop key.")
            return
        self._free_key(name)
        self.cfg["combos"].append({"key": name, "buttons": "+".join(buttons)})
        self._mapping_changed()

    def remove_combo(self):
        sel = self.combo_tv.selection()
        if sel:
            del self.cfg["combos"][int(sel[0])]
            self._mapping_changed()

    # ---------- Mouse page ----------
    def _page_mouse(self, f):
        box = card(f)
        box.pack(fill="x")
        tk.Label(box, text="Mouse → right stick", bg=CARD, fg=INK,
                 font=(FONT, 14, "bold")).pack(anchor="w", padx=18, pady=(16, 4))
        self.sliders = {}
        self._slider_lbls = {}
        for key, label, lo, hi, tip in [
                ("sensitivity", "Sensitivity", 0.1, 8.0, "Slow moves. Max speed = game's Look Sensitivity"),
                ("curve", "Curve", 0.4, 2.0, "1.0 = linear like a PC mouse, lower = snappier"),
                ("anti_deadzone", "Anti-deadzone", 0.0, 0.4, "Raise if tiny movements do nothing"),
                ("smoothing", "Smoothing", 0.0, 0.9, "0 = raw, higher = smoother")]:
            r = tk.Frame(box, bg=CARD)
            r.pack(fill="x", padx=18, pady=6)
            tk.Label(r, text=label, bg=CARD, fg=INK, font=(FONT, 12), width=14,
                     anchor="w").pack(side="left")
            var = tk.DoubleVar(value=float(self.cfg["mouse"][key]))
            val = tk.Label(r, text=f"{var.get():.2f}", bg=CARD, fg=INK, width=5, font=(FONT, 12, "bold"))
            ttk.Scale(r, from_=lo, to=hi, variable=var, length=320,
                      command=lambda _v, k=key, v=var, l=val: self._slide(k, v, l)).pack(side="left", padx=8)
            val.pack(side="left")
            tk.Label(r, text=tip, bg=CARD, fg=MUTED, font=(FONT, 10)).pack(side="left", padx=10)
            self.sliders[key] = var
            self._slider_lbls[key] = val
        r = tk.Frame(box, bg=CARD)
        r.pack(fill="x", padx=18, pady=(8, 18))
        self.inv_var = tk.BooleanVar(value=bool(self.cfg["mouse"].get("invert_y")))
        tk.Checkbutton(r, text="Invert Y", variable=self.inv_var, bg=CARD, font=(FONT, 12),
                       command=self._invert).pack(side="left")
        flat_button(r, "PC feel", lambda: self._preset("pc"), primary=True).pack(side="right")
        flat_button(r, "Default", lambda: self._preset("default")).pack(side="right", padx=8)
        tip = card(f)
        tip.pack(fill="x", pady=12)
        tk.Label(tip, justify="left", bg=CARD, fg=INK, font=(FONT, 11), text=(
            "For the most PC-like aim, in GTA VI go to Settings › Controller and set:\n"
            "   • Look / Aim Acceleration: lowest      • Aim Response Curve: Linear\n"
            "   • Right-stick Deadzone: lowest         • Look / Aim Sensitivity: 12–14\n"
            "Then tune Sensitivity here.")).pack(anchor="w", padx=18, pady=14)

    PRESETS = {
        "pc": {"curve": 1.0, "smoothing": 0.2, "anti_deadzone": 0.08},
        "default": {"sensitivity": 1.0, "curve": 0.85, "smoothing": 0.45, "anti_deadzone": 0.18},
    }

    def _slide(self, key, var, label):
        self.cfg["mouse"][key] = round(var.get(), 3)
        label.config(text=f"{var.get():.2f}")
        self._save_later()

    def _preset(self, name):
        for key, val in self.PRESETS[name].items():
            self.cfg["mouse"][key] = val
            self.sliders[key].set(val)
            self._slider_lbls[key].config(text=f"{val:.2f}")
        config.save(self.cfg)

    def _invert(self):
        self.cfg["mouse"]["invert_y"] = self.inv_var.get()
        config.save(self.cfg)

    # ---------- Games page ----------
    def _page_games(self, f):
        box = card(f)
        box.pack(fill="x")
        r = tk.Frame(box, bg=CARD)
        r.pack(fill="x", padx=18, pady=16)
        tk.Label(r, text="GTA VI", bg=CARD, fg=INK, font=(FONT, 16, "bold")).pack(anchor="w")
        tk.Label(r, text="Ready-made controls (GTA VI Default control scheme) and PC-like aim settings.",
                 bg=CARD, fg=MUTED, font=(FONT, 11)).pack(anchor="w", pady=(2, 10))
        flat_button(r, "Use GTA VI profile", self.apply_gta6, primary=True).pack(anchor="w")

        drv = card(f)
        drv.pack(fill="x", pady=12)
        d = tk.Frame(drv, bg=CARD)
        d.pack(fill="x", padx=18, pady=16)
        tk.Label(d, text="Driving", bg=CARD, fg=INK, font=(FONT, 14, "bold")).pack(anchor="w")
        self.drive_var = tk.StringVar(value=self.cfg.get("drive_mode", "auto"))
        for val, text in (("auto", "Automatic: W = gas, S = brake, LMB = shoot — switches by itself "
                                   "when you get in / out (recommended)"),
                          ("mouse", "No driving mode: LMB = gas, RMB = brake"),
                          ("manual", "W = gas, S = brake — I switch with a key")):
            tk.Radiobutton(d, text=text, variable=self.drive_var, value=val, bg=CARD,
                           font=(FONT, 11), command=self._drive_changed).pack(anchor="w", pady=2)
        kr = tk.Frame(d, bg=CARD)
        kr.pack(anchor="w", padx=26, pady=4)
        tk.Label(kr, text="Switch key:", bg=CARD, fg=MUTED, font=(FONT, 11)).pack(side="left")
        self.drive_key_btn = flat_button(kr, config.key_label(self.cfg.get("drive_key", "")),
                                         lambda: self.rebind("__drive__"))
        self.drive_key_btn.pack(side="left", padx=8)

        air = card(f)
        air.pack(fill="x", pady=(0, 12))
        ar = tk.Frame(air, bg=CARD)
        ar.pack(fill="x", padx=18, pady=16)
        tk.Label(ar, text="Flying", bg=CARD, fg=INK, font=(FONT, 14, "bold")).pack(anchor="w")
        tk.Label(ar, text="In a plane or helicopter press the flying key: W / S = throttle up / down, "
                 "A / D = yaw, mouse = pitch & roll, Shift = landing gear, LMB = shoot.\n"
                 "Press it again (or get out) to go back.", bg=CARD, fg=MUTED, font=(FONT, 11),
                 justify="left").pack(anchor="w", pady=(2, 6))
        akr = tk.Frame(ar, bg=CARD)
        akr.pack(anchor="w")
        tk.Label(akr, text="Flying key:", bg=CARD, fg=MUTED, font=(FONT, 11)).pack(side="left")
        self.air_key_btn = flat_button(akr, config.key_label(self.cfg.get("air_key", "")),
                                       lambda: self.rebind("__air__"))
        self.air_key_btn.pack(side="left", padx=8)
        self.air_inv_var = tk.BooleanVar(value=self.cfg.get("air_invert", False))
        tk.Checkbutton(akr, text="Mouse up = nose up", variable=self.air_inv_var, bg=CARD,
                       font=(FONT, 11), command=self._air_inv_changed).pack(side="left", padx=16)

        fist = card(f)
        fist.pack(fill="x")
        fr = tk.Frame(fist, bg=CARD)
        fr.pack(fill="x", padx=18, pady=16)
        tk.Label(fr, text="Fighting", bg=CARD, fg=INK, font=(FONT, 14, "bold")).pack(anchor="w")
        self.punch_var = tk.BooleanVar(value=self.cfg.get("lmb_punch", True))
        tk.Checkbutton(fr, text="LMB punches (□). Hold RMB to aim, then LMB shoots.",
                       variable=self.punch_var, bg=CARD, font=(FONT, 11),
                       command=self._punch_changed).pack(anchor="w", pady=2)
        self.radio_var = tk.BooleanVar(value=self.cfg.get("radio_hold", True))
        tk.Checkbutton(d, text="Radio: hold the wheel button to open the radio, scroll to pick a "
                       "station, let go to choose", variable=self.radio_var, bg=CARD,
                       font=(FONT, 11), command=self._radio_changed).pack(anchor="w", pady=(8, 2))

    def apply_gta6(self):
        config.apply_profile(self.cfg)
        self._preset("pc")
        self._mapping_changed()
        self.info_sub.config(text="GTA VI profile applied.")

    def _air_inv_changed(self):
        self.cfg["air_invert"] = self.air_inv_var.get()
        config.save(self.cfg)

    def _radio_changed(self):
        self.cfg["radio_hold"] = self.radio_var.get()
        self._mapping_changed()

    def _punch_changed(self):
        self.cfg["lmb_punch"] = self.punch_var.get()
        self._mapping_changed()

    def _auto_vehicle(self, on):
        """Called from the network thread when the PS5's trigger effects change."""
        if self.cfg.get("drive_mode", "auto") != "auto":
            return
        if self.mapper.air:
            return   # aircraft may not use trigger effects: flying stays until G / exit
        if on != self.mapper.vehicle:
            self.mapper.set_vehicle(on)
            self.ui_q.put(("capture", None))

    def _drive_changed(self):
        self.cfg["drive_mode"] = self.drive_var.get()
        if self.cfg["drive_mode"] == "manual" and not self.cfg.get("drive_key"):
            self.cfg["drive_key"] = "B"
            self.drive_key_btn.config(text="B")
        self.mapper.set_vehicle(False)
        self._mapping_changed()

    # ---------- Extras page ----------
    def _page_extras(self, f):
        box = card(f)
        box.pack(fill="x")
        g = tk.Frame(box, bg=CARD)
        g.pack(fill="x", padx=18, pady=14)
        self.extra_btns = {}
        for i, (what, label) in enumerate([("__toggle__", "Start / stop playing"),
                                           ("__grabR__", "Hold: mouse moves the RIGHT stick (hotwire, slim jim)"),
                                           ("__grabL__", "Hold: mouse moves the LEFT stick")]):
            tk.Label(g, text=label, bg=CARD, fg=INK, font=(FONT, 12),
                     anchor="w").grid(row=i, column=0, sticky="w", pady=5)
            b = flat_button(g, self._extra_key_text(what), lambda w=what: self.rebind(w))
            b.grid(row=i, column=1, sticky="w", padx=14)
            self.extra_btns[what] = b
        self.hide_var = tk.BooleanVar(value=self.cfg.get("hide_when_playing", False))
        self.beep_var = tk.BooleanVar(value=self.cfg.get("beeps", True))
        tk.Checkbutton(box, text="Hide this window to the tray while playing", variable=self.hide_var,
                       bg=CARD, font=(FONT, 11), command=self._extras_changed).pack(anchor="w", padx=14)
        tk.Checkbutton(box, text="Beep when playing starts / stops", variable=self.beep_var,
                       bg=CARD, font=(FONT, 11), command=self._extras_changed).pack(anchor="w", padx=14, pady=(0, 14))

        test = card(f)
        test.pack(fill="x", pady=12)
        t = tk.Frame(test, bg=CARD)
        t.pack(fill="x", padx=18, pady=14)
        tk.Label(t, text="Logs", bg=CARD, fg=INK,
                 font=(FONT, 14, "bold")).pack(anchor="w")
        tk.Label(t, text="Everything the PS5 sends is saved in packets.txt (log folder), "
                 "with a line each time a car is detected.", bg=CARD, fg=MUTED,
                 font=(FONT, 11)).pack(anchor="w", pady=(2, 8))
        tr = tk.Frame(t, bg=CARD)
        tr.pack(anchor="w")
        flat_button(tr, "Open log folder", self._open_logs).pack(side="left")
        flat_button(tr, "Check for updates", self.check_updates_now).pack(side="left", padx=8)
        self.upd_status = tk.Label(t, text=f"Version {VERSION}", bg=CARD, fg=MUTED, font=(FONT, 11))
        self.upd_status.pack(anchor="w", pady=(8, 0))
        self.live_lbl = tk.Label(t, text="Sending: -", bg=CARD, fg=MUTED, font=(FONT, 11))
        self.live_lbl.pack(anchor="w", pady=(10, 0))

    def _extra_key_text(self, what):
        if self._listening == what:
            return "press a key…"
        key = {"__toggle__": self.cfg.get("toggle_key"),
               "__grabR__": self.cfg.get("grab_right_key"),
               "__grabL__": self.cfg.get("grab_left_key")}[what]
        return config.key_label(key or "")

    def _extras_changed(self):
        self.cfg["hide_when_playing"] = self.hide_var.get()
        self.cfg["beeps"] = self.beep_var.get()
        config.save(self.cfg)

    # ================= rebinding =================
    def rebind(self, what):
        if self.hooks.capturing:
            self.info_sub.config(text="Stop playing first, then change keys.")
            return
        self._listening = what
        self._refresh_mapping_views()
        self.info_sub.config(text="Press a key or mouse button…  (Backspace = cancel)")
        self.hooks.listen(lambda name: self.ui_q.put(("call", lambda: self._assign(what, name))))

    def _assign(self, what, name):
        self._listening = None
        self.info_sub.config(text="Double-click any button on the controller to change its key.")
        if name != "BACKSPACE":
            if what == "__toggle__":
                if name.startswith(("MOUSE", "WHEEL")):
                    self.info_sub.config(text="Start / stop must be a keyboard key.")
                else:
                    self._free_key(name)
                    self.cfg["toggle_key"] = name
            elif what in ("__grabR__", "__grabL__", "__drive__", "__air__"):
                if name.startswith(("MOUSE", "WHEEL")):
                    self.info_sub.config(text="Use a keyboard key for this.")
                elif name == self.cfg["toggle_key"]:
                    self.info_sub.config(text="That is the start / stop key.")
                else:
                    self._free_key(name)
                    field = {"__grabR__": "grab_right_key", "__grabL__": "grab_left_key",
                             "__drive__": "drive_key", "__air__": "air_key"}[what]
                    self.cfg[field] = name
            else:
                if name == self.cfg["toggle_key"]:
                    self.info_sub.config(text=f"{config.key_label(name)} is the start / stop key.")
                else:
                    moved = self._free_key(name, keep=what)
                    self.cfg["buttons"][what] = name
                    if moved:
                        self.info_sub.config(text=f"{config.key_label(name)} moved from "
                                             f"{', '.join(moved)} to {config.BUTTON_LABELS[what]}.")
        self._mapping_changed()

    def _free_key(self, name, keep=None):
        """A key does one thing: remove it from wherever else it is used."""
        moved = []
        for btn, key in self.cfg["buttons"].items():
            if key == name and btn != keep:
                self.cfg["buttons"][btn] = ""
                moved.append(config.BUTTON_LABELS[btn])
        before = len(self.cfg["combos"])
        self.cfg["combos"] = [c for c in self.cfg["combos"] if c["key"] != name]
        if len(self.cfg["combos"]) != before:
            moved.append("a combo")
        for field in ("grab_right_key", "grab_left_key", "drive_key", "air_key"):
            if self.cfg.get(field) == name:
                self.cfg[field] = ""
                moved.append(field.replace("_", " "))
        return moved

    def clear_button(self, btn):
        self.cfg["buttons"][btn] = ""
        self._mapping_changed()

    def _mapping_changed(self):
        config.build_layout(self.cfg)
        self.mapper.release_all()
        config.save(self.cfg)
        self._refresh_mapping_views()

    def _refresh_mapping_views(self):
        self._lit = set()
        self._draw_labels()
        self._fill_keys()
        self._fill_combos()
        for what, b in self.extra_btns.items():
            b.config(text=self._extra_key_text(what))
        self.drive_key_btn.config(text="press a key…" if self._listening == "__drive__"
                                  else config.key_label(self.cfg.get("drive_key", "")))
        self.air_key_btn.config(text="press a key…" if self._listening == "__air__"
                                else config.key_label(self.cfg.get("air_key", "")))

    # ================= status =================
    def _paint_info(self):
        host = self.host_var.get().strip()
        name = self.consoles.get(host, {}).get("host-name", "PS5")
        if self.link.connected:
            self.dot.itemconfig(self.dot_id, fill=GREEN)
            self.info_main.config(text=f"Connected to {name}. Press "
                                  f"{config.key_label(self.cfg['toggle_key'])} to start / stop playing.")
        elif self.linked:
            self.dot.itemconfig(self.dot_id, fill=MUTED)
            self.info_main.config(text=f"Paired with {name}. Before you connect: PS5 on (not in rest "
                                  "mode), controller on, and you're signed in to your user.")
        else:
            self.dot.itemconfig(self.dot_id, fill=AMBER)
            self.info_main.config(text="Not paired yet. Pick your PS5 and click Pair… "
                                  "(one time only).")
        if self.hooks.capturing:
            mode = "  ·  FLYING" if self.mapper.air else ("  ·  DRIVING" if self.mapper.vehicle else "")
            self.play_chip.config(text=f"● PLAYING{mode}", bg=GREEN, fg="#0b1a10")
        else:
            self.play_chip.config(text=f"{config.key_label(self.cfg['toggle_key'])} = play",
                                  bg=PAD, fg=INK)
        self.connect_btn.config(text="Disconnect" if (self.link.connected or self.link.reconnecting)
                                else "Connect")

    def _scan(self):
        if not self.link.connected:
            def done(found):
                for d in found or []:
                    self.consoles[d["host-ip"]] = d
                found_ips = [d["host-ip"] for d in found or []]
                ips = list(self.consoles)
                self.host_box.config(values=ips)
                cur = self.host_var.get().strip()
                if cur and cur not in found_ips and len(found_ips) == 1 \
                        and not self.link.connected:
                    self.host_var.set(found_ips[0])   # the PS5 got a new IP
                    self.consoles.pop(cur, None)
                    self.host_box.config(values=list(self.consoles))
                    self._host_changed()
                elif not self.host_var.get() and ips:
                    self.host_var.set(ips[0])
                    self._host_changed()
                self._paint_top_status()
                self._paint_info()
            self._bg(rp.find_consoles, done, quiet=True)
        self.root.after(5000, self._scan)

    def _paint_top_status(self):
        if self.link.connected or self.link.reconnecting:
            self.top_status.config(text=self.conn_state, fg=GREEN if self.link.connected else AMBER)
            return
        d = self.consoles.get(self.host_var.get().strip())
        if d:
            on = d.get("status-code") == 200
            self.top_status.config(text=f"{d.get('host-name', 'PS5')} · {'ready' if on else 'rest mode'}",
                                   fg=GREEN if on else AMBER)
        elif self.consoles:
            self.top_status.config(text=f"found {len(self.consoles)} PS5 on the network", fg=MUTED)
        else:
            self.top_status.config(text=self.conn_state if self.conn_state.startswith(("Error", "Disc"))
                                   else "scanning, no PS5 yet", fg=MUTED)

    def _host_changed(self):
        host = self.host_var.get().strip()
        if host != self.cfg.get("host"):
            self.cfg["host"] = host
            config.save(self.cfg)
            self._refresh_account()
        self._paint_top_status()
        self._paint_info()

    def _refresh_account(self):
        user, host = self.cfg.get("user"), self.cfg.get("host")
        self.linked = None
        if not user or not host:
            self._paint_info()
            return

        def done(ok):
            if ok is None:          # PS5 did not answer: ask again in a moment
                self.root.after(4000, self._refresh_account)
                return
            self.linked = ok
            self._paint_info()
        self._bg(lambda: rp.is_linked(host, user), done, quiet=True)

    # ================= poll / hotkeys =================
    def _poll(self):
        try:
            while True:
                kind, val = self.ui_q.get_nowait()
                if kind == "status":
                    self.conn_state = val
                    if not self.link.connected and not self.link.reconnecting \
                            and self.hooks.capturing:
                        self._set_capture(False)
                    if val == "CONNECTED":
                        self.conn_state = "connected"
                    self._paint_top_status()
                    self._paint_info()
                elif kind == "capture":
                    self._paint_info()
                    self._tray_state(self.hooks.capturing)
                    if self.hooks.capturing and self.cfg.get("hide_when_playing", False):
                        self.hide()
                elif kind == "call":
                    val()
        except queue.Empty:
            pass
        self._show_live()
        self.root.after(50, self._poll)

    def _light_pills(self, btns):
        lit = set(btns)
        if lit == getattr(self, "_lit", set()):
            return
        self._lit = lit
        for btn in list(SPOTS) + list(INSIDE):
            on = btn in lit
            for item in self.cv.find_withtag(f"lbl_{btn}"):
                kind = self.cv.type(item)
                if kind == "polygon":
                    self.cv.itemconfig(item, fill=ACCENT if on else PILL,
                                       outline=ACCENT if on else LINE)
                elif kind == "text":
                    self.cv.itemconfig(item, fill=ON_ACCENT if on and btn in SPOTS else
                                       (ACCENT if on else INK))

    def _show_live(self):
        if self.root.state() == "withdrawn":
            return
        btns = sorted(self.mapper._refs)  # pylint: disable=protected-access
        if self._listening is None:
            lit = list(btns)
            lx, ly = self.mapper.left_stick()
            if ly < -0.3: lit.append("LS_UP")
            if ly > 0.3: lit.append("LS_DOWN")
            if lx < -0.3: lit.append("LS_LEFT")
            if lx > 0.3: lit.append("LS_RIGHT")
            self._light_pills(lit)
        lx, ly = self.mapper.left_stick()
        parts = btns[:]
        if abs(lx) > 0.05 or abs(ly) > 0.05:
            parts.append(f"L({lx:+.1f},{ly:+.1f})")
        if self.mapper.minigame:
            parts.append("stick-grab")
        self.live_lbl.config(text="Sending: " + (", ".join(parts) if parts else "nothing"))

    def toggle_capture(self):
        if not self.hooks.capturing and not (self.link.connected or self.link.reconnecting):
            if self.cfg.get("beeps", True):
                beep(False)
            self.ui_q.put(("status", "Connect to the PS5 first"))
            return
        self._set_capture(not self.hooks.capturing)

    def _set_capture(self, on: bool):
        self.hooks.set_capture(on)
        if self.cfg.get("beeps", True):
            beep(on)
        self.ui_q.put(("capture", None))

    def toggle_air(self):
        self.mapper.set_air(not self.mapper.air)
        if self.cfg.get("beeps", True):
            beep(self.mapper.air)
        self.ui_q.put(("capture", None))

    def toggle_minigame(self, on: bool):
        self.mapper.set_minigame(on)
        self.ui_q.put(("capture", None))

    def toggle_vehicle(self, auto=False):
        if auto:
            self.mapper.auto_vehicle()
        else:
            self.mapper.set_vehicle(not self.mapper.vehicle)
        self.ui_q.put(("capture", None))

    # ================= actions =================
    def _bg(self, work, done=None, fail_title="Error", quiet=False):
        def run():
            try:
                res = work()
                if done:
                    self.ui_q.put(("call", lambda: done(res)))
            except Exception as exc:  # pylint: disable=broad-except
                logging.exception("action")
                if quiet:
                    return
                msg = str(exc)
                self.ui_q.put(("call", lambda: messagebox.showerror(fail_title, msg)))
        threading.Thread(target=run, daemon=True).start()

    def connect_toggle(self):
        if self.link.connected or self.link.reconnecting:
            self.link.disconnect()
            return
        self._host_changed()
        if not self.cfg["host"]:
            messagebox.showinfo(APP, "Pick your PS5 first (or type its IP).")
            return
        if not self.cfg.get("user"):
            messagebox.showinfo(APP, "Pair with the PS5 first (Pair…).")
            return
        self.link.connect(self.cfg["host"], self.cfg["user"])

    def link_wizard(self):
        self._host_changed()
        if not self.cfg["host"]:
            messagebox.showinfo(APP, "Pick your PS5 first (or type its IP).")
            return
        messagebox.showinfo(APP, (
            "Step 1 of 2: a browser window will open.\n\n"
            "Sign in to your PlayStation account. You will end up on a page that "
            "looks empty or says 'redirect'.\n\nCopy the full address (URL) of that "
            "page and paste it in the next box."))
        webbrowser.open(rp.login_url())
        url = simpledialog.askstring(APP, "Paste the address of the 'redirect' page:", parent=self.root)
        if not url:
            return
        pin = simpledialog.askstring(APP, (
            "Step 2 of 2: on the PS5 go to\nSettings > System > Remote Play > Link Device\n\n"
            "Type the 8-digit number shown on the TV:"), parent=self.root)
        if not pin:
            return
        host = self.cfg["host"]

        def work():
            name = rp.add_psn_account(url)
            rp.link_console(host, name, pin)
            return name

        def done(name):
            self.cfg["user"] = name
            config.save(self.cfg)
            messagebox.showinfo(APP, f"Paired {name} with the PS5. Press Connect.")
            self._refresh_account()
        self._bg(work, done, "Pairing failed")

    def _mark(self, text, from_key=False):
        if self.link.plog:
            self.link.plog.note(text.upper())
            self.info_sub.config(text=f"Marked: {text}")
            if from_key:
                beep(True)
        else:
            self.info_sub.config(text="Connect first, then mark the steps.")

    def _open_logs(self):
        try:
            os.startfile(config.config_dir())  # pylint: disable=no-member
        except Exception:  # pylint: disable=broad-except
            messagebox.showinfo(APP, config.config_dir())

    def _save_later(self):
        if getattr(self, "_save_job", None):
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(400, lambda: config.save(self.cfg))

    # ---------- updates ----------
    def _update_found(self, result):
        if not result:
            return
        self._update = result
        self.update_btn.config(text=f"Update to {result[0]}", bg=GREEN, fg="#0b1a10",
                               state="normal")
        self.update_btn.bind("<Leave>", lambda _e: self.update_btn.config(bg=GREEN))
        self.update_btn.pack(side="left", padx=6, after=self.connect_btn)

    def do_update(self):
        ver, url = self._update
        if not updater.can_self_update():
            webbrowser.open(f"https://github.com/{updater.REPO}/releases/latest")
            return
        if not messagebox.askyesno(APP, f"Download version {ver} and restart Bengo Pad?"):
            return
        self.update_btn.config(text="Downloading...", state="disabled")

        def prog(frac):
            self.ui_q.put(("call", lambda: self.update_btn.config(text=f"Downloading... {int(frac * 100)}%")))
        self._bg(lambda: updater.download_and_restart(url, prog), lambda _r: self.quit(), "Update failed")

    # ---------- system tray ----------
    def _start_tray(self):
        self.tray = None
        try:
            import pystray
            from PIL import Image, ImageDraw
        except Exception:  # pylint: disable=broad-except
            logging.exception("tray unavailable")
            return

        def dot(color):
            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.ellipse((4, 4, 60, 60), fill=color)
            d.text((22, 20), "B", fill="white")
            return img
        self._icons = {True: dot("#1f9d55"), False: dot("#4b3fd8")}
        menu = pystray.Menu(
            pystray.MenuItem("Show Bengo Pad", lambda *_: self.ui_q.put(("call", self.show)), default=True),
            pystray.MenuItem("Quit", lambda *_: self.ui_q.put(("call", self.quit))))
        self.tray = pystray.Icon("BengoPad", self._icons[False], "Bengo Pad", menu)
        self.tray.run_detached()

    def _tray_state(self, on: bool):
        if self.tray:
            self.tray.icon = self._icons[on]
            self.tray.title = f"Bengo Pad - {'playing' if on else 'stopped'}"

    def hide(self):
        if self.tray:
            self.root.withdraw()

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    # ---------- clipboard (works with Hebrew keyboard layout too) ----------
    def _fix_clipboard_keys(self):
        actions = {86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>"}

        def on_ctrl(event):
            if event.keysym.lower() in ("v", "c", "x", "a"):
                return None
            if event.keycode in actions:
                event.widget.event_generate(actions[event.keycode])
                return "break"
            return None

        menu = tk.Menu(self.root, tearoff=0)

        def on_right(event):
            w = event.widget
            menu.delete(0, "end")
            for label, ev in (("Paste", "<<Paste>>"), ("Copy", "<<Copy>>"), ("Cut", "<<Cut>>")):
                menu.add_command(label=label, command=lambda e=ev: w.event_generate(e))
            menu.tk_popup(event.x_root, event.y_root)

        for cls in ("Entry", "TEntry", "TCombobox"):
            self.root.bind_class(cls, "<Control-KeyPress>", on_ctrl, add="+")
            self.root.bind_class(cls, "<Button-3>", on_right, add="+")

    def quit(self):
        if self.tray:
            self.tray.stop()
        self.hooks.set_capture(False)
        self.hooks.stop()
        self.link.disconnect()
        self.root.after(300, self.root.destroy)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    App().run()
