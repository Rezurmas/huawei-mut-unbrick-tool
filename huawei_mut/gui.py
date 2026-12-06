"""GUI Tkinter - styl szwajcarski, wersja odwrocona: biale pismo na czerni, asymetryczny uklad na siatce, kontrast skali i wagi.

Operacje wolne (PowerShell, ping) dzialaja w tle; okno nie zamarza. Logi i wyniki wracaja przez kolejke.
"""
import logging
import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .constants import APP_NAME, APP_VERSION, MAX_PASSES_DEFAULT, MULTICAST_IP, MULTICAST_PORT
from .engine import MutEngine
from .models import DEFAULT_MODEL, MODELS
from .network import NetworkManager, auto_detect_pc_ip, is_admin, list_network_adapters, relaunch_as_admin
from .protocol import generate_ini_for_firmware, process_firmware_file
from .safety import SafetyChecker

LOG = logging.getLogger("unbrick_tool")

BG, FG, MUTED, DIM = "#000000", "#ffffff", "#8c8c8c", "#3a3a3a"
PAD, UNIT = 28, 8                      # siatka modulowa: wszystkie odstepy to wielokrotnosci UNIT
_FAMILIES = None


def pick(*names):
    """Pierwsza zainstalowana rodzina z listy (zapas: Arial/Courier New)."""
    global _FAMILIES
    if _FAMILIES is None:
        import tkinter.font as tkfont
        _FAMILIES = set(tkfont.families())
    return next((n for n in names if n in _FAMILIES), names[-1])


SANS = SANS_B = MONO = DISPLAY = NUM = LABEL = None


def init_fonts():
    """Dobor krojow po zalozeniu okna: grotesk (Segoe UI / Bahnschrift) + mono do danych."""
    global SANS, SANS_B, MONO, DISPLAY, NUM, LABEL
    text = pick("Segoe UI", "Arial")
    SANS, SANS_B = (text, 10), (text, 10, "bold")
    DISPLAY = (pick("Segoe UI Light", "Segoe UI", "Arial"), 38)
    NUM = (pick("Bahnschrift", "Segoe UI", "Arial"), 20)
    LABEL = (pick("Bahnschrift", "Segoe UI", "Arial"), 9, "bold")
    MONO = (pick("Cascadia Mono", "Consolas", "Courier New"), 9)


class Btn(tk.Frame):
    """Przycisk z obrysem 1 px; po najechaniu kolory sie odwracaja (primary: bialy, po najechaniu czarny)."""

    def __init__(self, parent, text, cmd, primary=False):
        super().__init__(parent, bg=FG, padx=1, pady=1, cursor="hand2")
        self.cmd, self.primary, self.enabled = cmd, primary, True
        self.lbl = tk.Label(self, text=text.upper(), font=LABEL, padx=UNIT * 2, pady=UNIT - 3)
        self.lbl.pack(fill="both", expand=True)
        for w in (self, self.lbl):
            w.bind("<Button-1>", self._click)
            w.bind("<Enter>", lambda e: self._paint(True))
            w.bind("<Leave>", lambda e: self._paint(False))
        self._paint(False)

    def _paint(self, hover):
        if not self.enabled:
            self.lbl.configure(bg=BG, fg=DIM)
            return
        inv = hover != self.primary
        self.lbl.configure(bg=FG if inv else BG, fg=BG if inv else FG)

    def _click(self, _=None):
        if self.enabled and self.cmd:
            self.cmd()

    def configure(self, cnf=None, **kw):                      # noqa: D401 - zgodne z tk.Button: state=...
        if "state" in kw:
            self.enabled = kw.pop("state") != "disabled"
            self.config(bg=FG if self.enabled else DIM)
            self._paint(False)
        if kw or cnf:
            super().configure(cnf, **kw)
    config = configure


class QueueHandler(logging.Handler):
    def __init__(self, q: "queue.Queue"):
        super().__init__(logging.INFO)
        self.q = q
        self.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-5s %(message)s", "%H:%M:%S"))

    def emit(self, record):
        self.q.put(("log", self.format(record)))


class UnbrickGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title(f"{APP_NAME}  {APP_VERSION}")
        init_fonts()
        root.geometry("1280x900")
        root.minsize(1160, 820)
        root.configure(bg=BG)

        self.q: "queue.Queue" = queue.Queue()
        self.engine = None
        self.checks = []
        self.adapters = []
        self.net = NetworkManager()
        self._checking = False
        self._pct = 0.0
        self._check_job = None

        v = tk.StringVar
        self.model, self.fw, self.ini, self.adapter = v(value=DEFAULT_MODEL), v(), v(), v()
        self.interval, self.passes, self.ttl = tk.DoubleVar(), tk.IntVar(value=MAX_PASSES_DEFAULT), tk.IntVar(value=1)
        self.unicast, self.unicast_ip = tk.BooleanVar(), v()
        self.listen, self.expert, self.force_cfe = tk.BooleanVar(value=True), tk.BooleanVar(), tk.BooleanVar()

        self._style()
        self._build()
        if LOG.level == logging.NOTSET:
            LOG.setLevel(logging.INFO)
        h = QueueHandler(self.q)
        LOG.addHandler(h)
        self._log_handler = h
        self._on_model()
        self._refresh_adapters()
        self._pump()
        root.protocol("WM_DELETE_WINDOW", self._close)

    # ---- styl ---------------------------------------------------------------
    def _style(self):
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, font=SANS)
        s.configure("TCombobox", fieldbackground=BG, background=BG, foreground=FG, bordercolor=FG, lightcolor=BG,
                    darkcolor=BG, arrowcolor=FG, arrowsize=14, padding=6)
        s.map("TCombobox", fieldbackground=[("readonly", BG)], background=[("active", BG)],
              selectbackground=[("readonly", BG)], selectforeground=[("readonly", FG)], foreground=[("readonly", FG)])
        s.configure("bw.Horizontal.TProgressbar", troughcolor=BG, background=FG, bordercolor=FG, lightcolor=FG,
                    darkcolor=FG, thickness=6)
        for k, v in (("background", BG), ("foreground", FG), ("selectBackground", FG), ("selectForeground", BG)):
            self.root.option_add(f"*TCombobox*Listbox.{k}", v)
        self.root.option_add("*TCombobox*Listbox.font", SANS)

    def _btn(self, parent, text, cmd, primary=False):
        return Btn(parent, text, cmd, primary)

    def _entry(self, parent, var, **kw):
        return tk.Entry(parent, textvariable=var, font=SANS, bg=BG, fg=FG, relief="flat", bd=0, insertbackground=FG,
                        highlightthickness=1, highlightbackground=DIM, highlightcolor=FG, **kw)

    def _check(self, parent, text, var, cmd=None):
        """Przelacznik: pelny kwadrat = wlaczony, pusty = wylaczony (bez natywnego widgetu)."""
        f = tk.Frame(parent, bg=BG, cursor="hand2")
        mark = tk.Label(f, font=(SANS[0], 13), bg=BG, fg=FG, width=2)
        mark.pack(side="left")
        lbl = tk.Label(f, text=text, font=SANS, bg=BG, fg=FG)
        lbl.pack(side="left")

        def draw(*_):
            mark.configure(text="\u25a0" if var.get() else "\u25a1")

        def toggle(_=None):
            var.set(not var.get())
            if cmd:
                cmd()
        for w in (f, mark, lbl):
            w.bind("<Button-1>", toggle)
        var.trace_add("write", draw)
        draw()
        return f

    def _section(self, parent, num, title):
        f = tk.Frame(parent, bg=BG)
        f.pack(fill="x", pady=(UNIT * 3, 0))
        tk.Frame(f, bg=FG, height=1).pack(fill="x")
        head = tk.Frame(f, bg=BG)
        head.pack(fill="x", pady=(UNIT, UNIT))
        tk.Label(head, text=num, font=NUM, bg=BG, fg=MUTED, anchor="w").pack(side="left")
        tk.Label(head, text=title.upper(), font=LABEL, bg=BG, fg=FG).pack(side="left", padx=(UNIT * 2, 0), pady=(UNIT - 2, 0))
        body = tk.Frame(f, bg=BG)
        body.pack(fill="x")
        return body

    # ---- uklad --------------------------------------------------------------
    def _build(self):
        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True, padx=PAD, pady=PAD)
        shell.columnconfigure(1, weight=1)
        shell.rowconfigure(0, weight=1)

        # szyna (wąska kolumna asymetrii): tytul, opis, stan
        rail = tk.Frame(shell, bg=BG, width=230)
        rail.grid(row=0, column=0, sticky="ns", padx=(0, PAD * 2))
        rail.pack_propagate(False)
        tk.Label(rail, text="Huawei\nMUT", font=DISPLAY, bg=BG, fg=FG, justify="left", anchor="w").pack(anchor="w")
        tk.Label(rail, text=f"Multicast Upgrade Tool\nv{APP_VERSION}", font=SANS, bg=BG, fg=MUTED, justify="left",
                 anchor="w").pack(anchor="w", pady=(UNIT, 0))
        tk.Frame(rail, bg=FG, height=1).pack(fill="x", pady=(UNIT * 3, UNIT))
        tk.Label(rail, text=f"UDP {MULTICAST_IP}\nport {MULTICAST_PORT}\n1086 B / packet", font=MONO, bg=BG, fg=MUTED,
                 justify="left", anchor="w").pack(anchor="w")
        self.admin_lbl = tk.Label(rail, text="" if is_admin() else "NOT ADMINISTRATOR\nclick to restart elevated",
                                  font=LABEL, bg=BG, fg=FG, justify="left", anchor="w", cursor="hand2")
        self.admin_lbl.pack(side="bottom", anchor="w")
        self.admin_lbl.bind("<Button-1>", lambda e: relaunch_as_admin() and self.root.destroy())

        main = tk.Frame(shell, bg=BG)
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=11, uniform="c")
        main.columnconfigure(1, weight=10, uniform="c")
        main.rowconfigure(0, weight=1)
        left, right = tk.Frame(main, bg=BG), tk.Frame(main, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, PAD))
        right.grid(row=0, column=1, sticky="nsew")

        self._build_model(self._section(left, "01", "Model"))
        self._build_files(self._section(left, "02", "Firmware"))
        self._build_network(self._section(left, "03", "Network"))
        self._build_settings(self._section(left, "04", "Settings"))
        self._build_status(right)
        self._build_log(right)

    def _build_model(self, p):
        r = tk.Frame(p, bg=BG)
        r.pack(fill="x")
        cb = ttk.Combobox(r, textvariable=self.model, values=list(MODELS), state="readonly", font=SANS)
        cb.pack(side="left", fill="x", expand=True)
        cb.bind("<<ComboboxSelected>>", lambda e: self._on_model())
        self._btn(r, "Notes", lambda: messagebox.showinfo(self.model.get(), self._model().notes or "No notes.")).pack(
            side="left", padx=(UNIT, 0))
        self.model_info = tk.Label(p, text="", font=SANS, bg=BG, fg=MUTED, justify="left", anchor="w", wraplength=470)
        self.model_info.pack(fill="x", pady=(UNIT, 0))

    def _build_files(self, p):
        for label, var, cmd in (("Image", self.fw, self._browse_fw), ("INI", self.ini, self._browse_ini)):
            r = tk.Frame(p, bg=BG)
            r.pack(fill="x", pady=(0, UNIT // 2))
            tk.Label(r, text=label, width=6, anchor="w", font=SANS, bg=BG, fg=MUTED).pack(side="left")
            e = self._entry(r, var)
            e.pack(side="left", fill="x", expand=True, ipady=4)
            e.bind("<FocusOut>", lambda ev: self._schedule_checks())
            self._btn(r, "Browse", cmd).pack(side="left", padx=(UNIT, 0))
        r = tk.Frame(p, bg=BG)
        r.pack(fill="x", pady=(UNIT, 0))
        self._btn(r, "Generate INI", self._gen_ini).pack(side="left")
        self._check(r, "Force CFE", self.force_cfe).pack(side="left", padx=UNIT * 2)
        self.fw_info = tk.Label(p, text="", font=MONO, bg=BG, fg=MUTED, anchor="w")
        self.fw_info.pack(fill="x", pady=(UNIT, 0))

    def _build_network(self, p):
        r = tk.Frame(p, bg=BG)
        r.pack(fill="x")
        self.adapter_cb = ttk.Combobox(r, textvariable=self.adapter, state="readonly", font=SANS)
        self.adapter_cb.pack(side="left", fill="x", expand=True)
        self.adapter_cb.bind("<<ComboboxSelected>>", lambda e: self._schedule_checks())
        self._btn(r, "Refresh", self._refresh_adapters).pack(side="left", padx=(UNIT, 0))
        self._btn(r, "Auto", self._auto_adapter).pack(side="left", padx=(UNIT, 0))
        grid = tk.Frame(p, bg=BG)
        grid.pack(fill="x", pady=(UNIT, 0))
        for i, (t, c) in enumerate((("Static IP", self._set_ip), ("Restore", self._restore_net),
                                    ("Wi-Fi / VPN off", self._disable_others), ("Adapters on", self._enable_others),
                                    ("100M full", self._set_100m), ("Firewall", self._firewall))):
            self._btn(grid, t, c).grid(row=i // 3, column=i % 3, sticky="ew", padx=(0, UNIT), pady=(0, UNIT))
            grid.columnconfigure(i % 3, weight=1, uniform="n")

    def _build_settings(self, p):
        r = tk.Frame(p, bg=BG)
        r.pack(fill="x")
        for label, var, w in (("Interval ms", self.interval, 5), ("Passes", self.passes, 5), ("TTL", self.ttl, 3)):
            tk.Label(r, text=label, font=SANS, bg=BG, fg=MUTED).pack(side="left")
            self._entry(r, var, width=w).pack(side="left", padx=(UNIT, UNIT * 3), ipady=4)
        r2 = tk.Frame(p, bg=BG)
        r2.pack(fill="x", pady=(UNIT, 0))
        self._check(r2, "Unicast", self.unicast).pack(side="left")
        self._entry(r2, self.unicast_ip, width=15).pack(side="left", padx=(UNIT, UNIT * 2), ipady=4)
        self._check(r2, "Listen", self.listen).pack(side="left", padx=(0, UNIT * 2))
        self._check(r2, "Expert", self.expert, self._schedule_checks).pack(side="left")

    def _build_status(self, p):
        sec = self._section(p, "05", "Pre-flight")
        self.checks_box = tk.Text(sec, height=15, font=MONO, bg=BG, fg=FG, relief="flat", bd=0, wrap="word",
                                  state="disabled", cursor="arrow", highlightthickness=0, spacing1=1)
        self.checks_box.pack(fill="x")
        self.checks_box.tag_configure("FAIL", background=FG, foreground=BG)
        self.checks_box.tag_configure("WARN", underline=True)
        self.checks_box.tag_configure("PASS", foreground=MUTED)
        self.checks_box.tag_configure("note", foreground=MUTED, lmargin1=56, lmargin2=56)
        self._btn(sec, "Re-run", self._run_checks).pack(anchor="w", pady=(UNIT, 0))

        sec = self._section(p, "06", "Transfer")
        self.bar = ttk.Progressbar(sec, style="bw.Horizontal.TProgressbar", maximum=100)
        self.bar.pack(fill="x")
        self.stat = tk.Label(sec, text="idle", font=MONO, bg=BG, fg=MUTED, anchor="w", justify="left")
        self.stat.pack(fill="x", pady=(UNIT, UNIT * 2))
        r = tk.Frame(sec, bg=BG)
        r.pack(fill="x")
        self.start_btn = self._btn(r, "Start", self._start, primary=True)
        self.start_btn.pack(side="left", ipadx=UNIT * 2)
        self.stop_btn = self._btn(r, "Stop", self._stop)
        self.stop_btn.pack(side="left", padx=UNIT)
        self.stop_btn.configure(state="disabled")
        self._btn(r, "Telnet", self._telnet).pack(side="right")

    def _build_log(self, p):
        sec = self._section(p, "07", "Log")
        self.log_box = tk.Text(sec, height=7, font=MONO, bg=BG, fg=MUTED, relief="flat", bd=0, wrap="none",
                               state="disabled", highlightthickness=0)
        self.log_box.pack(fill="x")

    # ---- tlo: wolne operacje --------------------------------------------------
    def _bg(self, work, done=None):
        def run():
            try:
                res = work()
            except Exception as e:                           # noqa: BLE001 - blad wraca do GUI
                LOG.exception("Background task failed")
                res = e
            self.q.put(("done", done, res))
        threading.Thread(target=run, daemon=True).start()

    def _pump(self):
        try:
            while True:
                kind, *rest = self.q.get_nowait()
                if kind == "log":
                    self._append_log(rest[0])
                elif kind == "done" and rest[0]:
                    rest[0](rest[1])
        except queue.Empty:
            pass
        if self.engine:
            self._update_transfer()
        self.root.after(150, self._pump)

    def _append_log(self, line):
        b = self.log_box
        b.configure(state="normal")
        b.insert("end", line + "\n")
        if int(b.index("end-1c").split(".")[0]) > 1000:
            b.delete("1.0", "200.0")
        b.see("end")
        b.configure(state="disabled")

    # ---- model --------------------------------------------------------------
    def _model(self):
        return MODELS[self.model.get()]

    def _on_model(self):
        m = self._model()
        self.interval.set(m.interval_ms)
        flags = ("Signed images only.  " if m.signed_only else "") + (
            "Procedure confirmed by a source." if m.verified else "Procedure NOT confirmed by any source.")
        self.model_info.configure(text=f"{m.soc}.  PC {m.pc_ip}/{m.subnet_prefix}, router after flash {m.post_flash_ip}.\n"
                                       f"Upgrade mode: {m.upgrade_trigger}\n{flags}")
        self._schedule_checks()

    # ---- pliki --------------------------------------------------------------
    def _browse_fw(self):
        p = filedialog.askopenfilename(title="Firmware image", filetypes=[("Firmware", "*.bin *.gz *.pkg"), ("All", "*.*")])
        if not p:
            return
        self.fw.set(p)
        ini = str(Path(p).with_suffix(".ini"))
        self.ini.set(ini)
        if not os.path.isfile(ini):
            self._gen_ini()
        else:
            self._fw_info()

    def _browse_ini(self):
        p = filedialog.askopenfilename(title="INI file", filetypes=[("INI", "*.ini"), ("All", "*.*")])
        if p:
            self.ini.set(p)
            self._schedule_checks()

    def _gen_ini(self):
        fw = self.fw.get()
        if not os.path.isfile(fw):
            return messagebox.showerror("INI", "Select a firmware image first.")
        m = self._model()
        ini = self.ini.get() or str(Path(fw).with_suffix(".ini"))
        try:
            self.ini.set(generate_ini_for_firmware(fw, force_cfe=self.force_cfe.get(), ini_path=ini,
                                                   package_id=m.package_id or "fnt-HGW", product_id=m.product_id or "fnt-HGW",
                                                   partitions=m.partitions or None))
        except OSError as e:
            return messagebox.showerror("INI", str(e))
        self._fw_info()

    def _fw_info(self):
        fw = self.fw.get()
        if os.path.isfile(fw):
            size, crc = process_firmware_file(fw)
            self.fw_info.configure(text=f"{size:,} bytes   CRC32 {crc:08X}")
        self._schedule_checks()

    # ---- siec ---------------------------------------------------------------
    def _refresh_adapters(self):
        def done(res):
            if isinstance(res, Exception):
                return
            self.adapters = res
            vals = [f"{a.ip}   {a.name}" + ("   [Wi-Fi]" if a.is_wifi else "   [virtual]" if a.is_virtual else "")
                    for a in res]
            self.adapter_cb.configure(values=vals)
            if vals and not self.adapter.get():
                self._auto_adapter()
            self._schedule_checks()
        self._bg(lambda: list_network_adapters(use_cache=False), done)

    def _auto_adapter(self):
        ip = auto_detect_pc_ip()
        for v in self.adapter_cb.cget("values"):
            if ip and v.startswith(ip + " "):
                self.adapter.set(v)
                break
        self._schedule_checks()

    def _pc_ip(self):
        return self.adapter.get().split()[0] if self.adapter.get() else ""

    def _adapter_name(self):
        a = next((a for a in self.adapters if a.ip == self._pc_ip()), None)
        return a.name if a else ""

    def _need_admin_adapter(self):
        if not is_admin():
            messagebox.showerror("Administrator", "This action needs Administrator rights.")
            return None
        name = self._adapter_name()
        if not name:
            messagebox.showerror("Adapter", "Select a network adapter first.")
        return name or None

    def _net_task(self, work, ok_msg):
        def done(res):
            if isinstance(res, Exception) or res is False:
                LOG.error("Network action failed")
            else:
                LOG.info(ok_msg)
            self._refresh_adapters()
        self._bg(work, done)

    def _set_ip(self):
        name = self._need_admin_adapter()
        m = self._model()
        if name and messagebox.askyesno("Static IP", f"Set {m.pc_ip}/{m.subnet_prefix} on '{name}'?\nCurrent settings are backed up first."):
            def work():
                self.net.backup_state()
                return self.net.set_static_ip(name, m.pc_ip, m.subnet_prefix)
            self._net_task(work, f"Static IP {m.pc_ip} set")

    def _restore_net(self):
        if name := self._need_admin_adapter():
            self._net_task(lambda: self.net.restore_from_backup(name) and (self.net.enable_disabled_adapters() or True),
                           "Network restored")

    def _disable_others(self):
        if name := self._need_admin_adapter():
            self._net_task(lambda: self.net.disable_other_adapters(name) or True, "Other adapters disabled")

    def _enable_others(self):
        if is_admin():
            self._net_task(lambda: self.net.enable_disabled_adapters() or True, "Adapters re-enabled")
        else:
            messagebox.showerror("Administrator", "This action needs Administrator rights.")

    def _set_100m(self):
        if name := self._need_admin_adapter():
            self._net_task(lambda: self.net.set_speed_duplex_100m_full(name), "Adapter set to 100 Mbps full duplex")

    def _firewall(self):
        if is_admin():
            self._net_task(self.net.add_firewall_rules, "Firewall rules for UDP 13456 added")
        else:
            messagebox.showerror("Administrator", "This action needs Administrator rights.")

    # ---- kontrole -----------------------------------------------------------
    def _schedule_checks(self):
        if self._check_job:
            self.root.after_cancel(self._check_job)
        self._check_job = self.root.after(400, self._run_checks)

    def _run_checks(self):
        self._check_job = None
        if self._checking:
            return self._schedule_checks()
        self._checking = True
        chk = SafetyChecker(self.fw.get(), self.ini.get(), self._pc_ip(), self._model(), self.expert.get())

        def done(res):
            self._checking = False
            if isinstance(res, Exception):
                return
            self.checks, self._checker = res, chk
            b = self.checks_box
            b.configure(state="normal")
            b.delete("1.0", "end")
            for c in res:
                b.insert("end", f" {c.status} ", c.status)
                b.insert("end", f"  {c.name}\n")
                note = " - ".join(x for x in (c.description, c.message) if x)
                if c.status != "PASS" and note:
                    b.insert("end", note + "\n", "note")
            b.configure(state="disabled")
        self._bg(chk.run_all, done)

    # ---- transfer -----------------------------------------------------------
    def _confirm_word(self, text, word="UNBRICK"):
        d = tk.Toplevel(self.root)
        d.title("Confirm")
        d.configure(bg=BG)
        d.transient(self.root)
        d.grab_set()
        tk.Label(d, text=text, font=MONO, bg=BG, fg=FG, justify="left", anchor="w").pack(padx=PAD, pady=(PAD, 10))
        var = tk.StringVar()
        e = self._entry(d, var)
        e.pack(fill="x", padx=PAD, ipady=4)
        e.focus_set()
        out = {"ok": False}
        tk.Label(d, text=f"Type {word} to continue.", font=SANS, bg=BG, fg=MUTED).pack(padx=PAD, pady=(6, 10), anchor="w")
        r = tk.Frame(d, bg=BG)
        r.pack(padx=PAD, pady=(0, PAD), anchor="e")

        def ok():
            out["ok"] = var.get().strip() == word
            d.destroy()
        self._btn(r, "Cancel", d.destroy).pack(side="left", padx=6)
        self._btn(r, "Start", ok, primary=True).pack(side="left")
        d.bind("<Return>", lambda ev: ok())
        self.root.wait_window(d)
        return out["ok"]

    def _start(self):
        if self.engine:
            return
        chk = SafetyChecker(self.fw.get(), self.ini.get(), self._pc_ip(), self._model(), self.expert.get())
        chk.run_all()
        if chk.is_blocking_failure():
            bad = "\n".join(f"- {c.name}: {c.description} {c.message}" for c in chk.checks if c.status == "FAIL" and c.blocking)
            return messagebox.showerror("Blocked", f"Fix these first (or enable Expert):\n\n{bad}")
        m, fw = self._model(), self.fw.get()
        dest = (self.unicast_ip.get() or "?") if self.unicast.get() else MULTICAST_IP
        text = (f"Model     {m.name}\nImage     {os.path.basename(fw)}\nAdapter   {self.adapter.get()}\n"
                f"Dest      {dest}:{MULTICAST_PORT}\nInterval  {self.interval.get()} ms   TTL {self.ttl.get()}\n"
                f"Passes    {self.passes.get()}\n"
                + ("\nSigned images only for this model.\n" if m.signed_only else "")
                + ("\nProcedure for this model is not confirmed.\n" if not m.verified else ""))
        if not self._confirm_word(text):
            return LOG.info("Cancelled")
        try:
            self.net.backup_state()
            self.engine = MutEngine(fw, self.ini.get() or str(Path(fw).with_suffix(".ini")), self._pc_ip(), dest_ip=dest,
                                    interval_ms=self.interval.get(), ttl=self.ttl.get(), max_passes=self.passes.get(),
                                    use_multicast=not self.unicast.get(), listen=self.listen.get(),
                                    progress_callback=lambda **kw: setattr(self, "_pct", kw.get("pct", self._pct)),
                                    log_callback=lambda msg, lvl="INFO": LOG.log(getattr(logging, {"WARN": "WARNING"}.get(lvl, lvl)), msg))
        except (OSError, ValueError) as e:
            return messagebox.showerror("Engine", str(e))
        self._pct = 0
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        LOG.info("TRANSFER STARTED")
        self.engine.start()

    def _stop(self):
        if self.engine:
            self.engine.stop()
            LOG.info("Stopped by user")

    def _update_transfer(self):
        e, s = self.engine, self.engine.stats
        el = int(time.time() - s.start_time) if s.start_time else 0
        self.bar["value"] = self._pct
        self.stat.configure(text=f"pass {s.passes_completed}/{e.max_passes}   packets {s.packets_sent:,}   "
                                 f"{s.bytes_sent / 1048576:.1f} MB\nelapsed {el // 60:02d}:{el % 60:02d}   errors {s.errors}   "
                                 f"router replies {len(s.responses_received)}")
        if not e.running:
            self.engine = None
            self.start_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled")
            LOG.info("TRANSFER FINISHED: %d passes", s.passes_completed)
            if s.passes_completed:
                self._post_flash()

    def _telnet(self):
        ip = self._model().post_flash_ip
        if self.net.open_telnet_window(ip):
            messagebox.showinfo("Telnet", f"Telnet window to {ip} opened.\nType:  diag restore default\nWait 5 s, then power cycle.")
        else:
            messagebox.showerror("Telnet", "Could not open telnet. Enable the Telnet Client in Windows Features.")

    def _post_flash(self):
        d = tk.Toplevel(self.root)
        d.title("Transfer finished")
        d.configure(bg=BG)
        d.transient(self.root)
        m = self._model()
        text = ("LED\n  solid green        done\n  slow red blinking  flash is being written, do NOT power off\n"
                "  solid red          packets are not arriving; retry upgrade mode\n\n"
                f"Next\n  1  Power cycle the router. Orange-red LED is expected.\n"
                f"  2  Set the PC to {m.pc_ip}/{m.subnet_prefix}.\n  3  Telnet to {m.post_flash_ip}.\n"
                "  4  Type: diag restore default\n  5  Power cycle again.")
        tk.Label(d, text=text, font=MONO, bg=BG, fg=FG, justify="left", anchor="w").pack(padx=PAD, pady=PAD)
        r = tk.Frame(d, bg=BG)
        r.pack(padx=PAD, pady=(0, PAD), anchor="e")
        self._btn(r, "Open telnet", self._telnet).pack(side="left", padx=6)
        self._btn(r, "Restore network", self._restore_net).pack(side="left", padx=6)
        self._btn(r, "Close", d.destroy, primary=True).pack(side="left")

    def _close(self):
        if self.engine and not messagebox.askyesno("Quit", "A transfer is running. Stop it and quit?"):
            return
        if self.engine:
            self.engine.stop()
        LOG.removeHandler(self._log_handler)
        if self.net.disabled_adapters and is_admin():
            self.net.enable_disabled_adapters()
        self.root.destroy()
