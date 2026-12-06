"""GUI Tkinter."""
import atexit
import logging
import os
import queue
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import List, Optional

from .constants import (APP_NAME, APP_VERSION, DEFAULT_INTERVAL_MS, DEFAULT_PACKAGE_ID, DEFAULT_PRODUCT_ID,
                        DEFAULT_ROUTER_IP_AFTER_FLASH, DEFAULT_TTL, MAX_PASSES_DEFAULT, MULTICAST_IP, MULTICAST_PORT)
from .engine import MutEngine
from .models import MODELS
from .network import NetworkManager, auto_detect_pc_ip, is_admin, list_network_adapters
from .protocol import check_firmware_magic, generate_ini_for_firmware
from .safety import SafetyCheck, SafetyChecker

LOG = logging.getLogger("unbrick_tool")

COLOR_BG       = "#1e1e2e"
COLOR_FG       = "#cdd6f4"
COLOR_PANEL    = "#313244"
COLOR_ACCENT   = "#89b4fa"
COLOR_OK       = "#a6e3a1"
COLOR_WARN     = "#f9e2af"
COLOR_ERROR    = "#f38ba8"
COLOR_DANGER   = "#eb6f92"
COLOR_DISABLED = "#6c7086"
FONT_BASE      = ("Consolas", 9)
FONT_BOLD      = ("Consolas", 9, "bold")
FONT_HEADER    = ("Consolas", 14, "bold")
FONT_BIG       = ("Consolas", 16, "bold")


class TkLogHandler(logging.Handler):
    """Logging handler ktory pisze do Tkinter Text widget (thread-safe via queue)."""

    def __init__(self, text_widget: tk.Text, max_lines: int = 1000):
        super().__init__()
        self.text_widget = text_widget
        self.max_lines = max_lines
        self.queue: queue.Queue = queue.Queue()
        self.text_widget.after(100, self._poll_queue)

    def emit(self, record: logging.LogRecord):
        try:
            msg = self.format(record)
            self.queue.put((record.levelname, msg))
        except Exception:
            pass

    def _poll_queue(self):
        try:
            while not self.queue.empty():
                level, msg = self.queue.get_nowait()
                tag = level.lower()
                self.text_widget.configure(state='normal')
                self.text_widget.insert('end', msg + '\n', tag)
                # Trim old lines
                line_count = int(self.text_widget.index('end-1c').split('.')[0])
                if line_count > self.max_lines:
                    self.text_widget.delete('1.0', f'{line_count - self.max_lines}.0')
                self.text_widget.configure(state='disabled')
                self.text_widget.see('end')
        except queue.Empty:
            pass
        finally:
            self.text_widget.after(100, self._poll_queue)


class UnbrickGUI:
    """Glowne okno GUI - Tkinter."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"{APP_NAME} v{APP_VERSION}")
        self.root.geometry("1100x800")
        self.root.configure(bg=COLOR_BG)
        self.root.minsize(900, 700)

        # State
        self.firmware_path = tk.StringVar()
        self.ini_path = tk.StringVar()
        self.selected_model = tk.StringVar(value="WS7200 / AX3 Pro")
        self.selected_adapter_ip = tk.StringVar()
        self.interval_ms = tk.IntVar(value=DEFAULT_INTERVAL_MS)
        self.max_passes = tk.IntVar(value=MAX_PASSES_DEFAULT)
        self.ttl = tk.IntVar(value=DEFAULT_TTL)
        self.use_unicast = tk.BooleanVar(value=False)
        self.unicast_ip = tk.StringVar()
        self.listen_mode = tk.BooleanVar(value=True)
        self.expert_mode = tk.BooleanVar(value=False)
        self.force_cfe = tk.BooleanVar(value=False)

        self.engine: Optional[MutEngine] = None
        self.network_mgr = NetworkManager()
        self.checks: List[SafetyCheck] = []
        self.is_flashing = False

        # Build UI
        self._setup_styles()
        self._build_ui()
        self._refresh_adapters()
        self._refresh_checks()

        # Atexit: restore network
        atexit.register(self._cleanup)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_styles(self):
        style = ttk.Style()
        style.theme_use('clam')
        style.configure(".", background=COLOR_BG, foreground=COLOR_FG,
                        fieldbackground=COLOR_PANEL, font=FONT_BASE)
        style.configure("TFrame", background=COLOR_BG)
        style.configure("TLabel", background=COLOR_BG, foreground=COLOR_FG)
        style.configure("Panel.TFrame", background=COLOR_PANEL, relief='flat')
        style.configure("Panel.TLabel", background=COLOR_PANEL, foreground=COLOR_FG)
        style.configure("Header.TLabel", background=COLOR_BG, foreground=COLOR_ACCENT,
                        font=FONT_HEADER)
        style.configure("OK.TLabel", foreground=COLOR_OK, background=COLOR_PANEL)
        style.configure("Warn.TLabel", foreground=COLOR_WARN, background=COLOR_PANEL)
        style.configure("Error.TLabel", foreground=COLOR_ERROR, background=COLOR_PANEL)
        style.configure("TButton", padding=6, background=COLOR_ACCENT,
                        foreground=COLOR_BG, font=FONT_BOLD)
        style.map("TButton",
                  background=[("active", "#74c7ec")],
                  foreground=[("active", COLOR_BG)])
        style.configure("Danger.TButton", background=COLOR_DANGER,
                        foreground=COLOR_BG, font=FONT_BIG)
        style.map("Danger.TButton",
                  background=[("active", "#e64553")])
        style.configure("Big.TButton", background=COLOR_OK,
                        foreground=COLOR_BG, font=FONT_BIG, padding=12)
        style.map("Big.TButton",
                  background=[("active", "#94e2d5"), ("disabled", COLOR_DISABLED)])
        style.configure("TCombobox", fieldbackground=COLOR_PANEL,
                        background=COLOR_PANEL, foreground=COLOR_FG)
        style.configure("TCheckbutton", background=COLOR_BG, foreground=COLOR_FG,
                        font=FONT_BASE)
        style.map("TCheckbutton",
                  background=[("active", COLOR_BG)])
        style.configure("TEntry", fieldbackground=COLOR_PANEL, foreground=COLOR_FG)
        style.configure("Horizontal.TProgressbar", background=COLOR_OK,
                        troughcolor=COLOR_PANEL)

    def _build_ui(self):
        # Top header
        header = ttk.Frame(self.root, style="TFrame")
        header.pack(fill='x', padx=10, pady=(10, 5))
        ttk.Label(header, text=f"⚡ {APP_NAME}", style="Header.TLabel").pack(side='left')
        ttk.Label(header, text=f"v{APP_VERSION}",
                  background=COLOR_BG, foreground=COLOR_DISABLED,
                  font=FONT_BASE).pack(side='left', padx=10)
        ttk.Checkbutton(header, text="Expert mode (override safety)",
                        variable=self.expert_mode,
                        command=self._refresh_checks).pack(side='right')

        # Main container - split left (config) / right (status+log)
        main = ttk.Frame(self.root, style="TFrame")
        main.pack(fill='both', expand=True, padx=10, pady=5)

        left = ttk.Frame(main, style="TFrame")
        left.pack(side='left', fill='both', expand=True, padx=(0, 5))
        right = ttk.Frame(main, style="TFrame")
        right.pack(side='right', fill='both', expand=True, padx=(5, 0))

        # === LEFT: configuration panels ===
        self._build_model_panel(left)
        self._build_firmware_panel(left)
        self._build_network_panel(left)
        self._build_settings_panel(left)
        self._build_buttons(left)

        # === RIGHT: status + progress + log ===
        self._build_status_panel(right)
        self._build_progress_panel(right)
        self._build_log_panel(right)

        # Setup log handler
        self.log_handler = TkLogHandler(self.log_text)
        self.log_handler.setFormatter(logging.Formatter(
            '[%(asctime)s] %(levelname)-5s %(message)s',
            datefmt='%H:%M:%S'
        ))
        LOG.addHandler(self.log_handler)
        self.log_text.tag_config('info', foreground=COLOR_FG)
        self.log_text.tag_config('warning', foreground=COLOR_WARN)
        self.log_text.tag_config('error', foreground=COLOR_ERROR)
        self.log_text.tag_config('debug', foreground=COLOR_DISABLED)

    def _make_panel(self, parent, title: str) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Panel.TFrame", padding=10)
        panel.pack(fill='x', pady=5)
        ttk.Label(panel, text=title, style="Panel.TLabel",
                  font=FONT_BOLD, foreground=COLOR_ACCENT).pack(anchor='w', pady=(0, 5))
        return panel

    def _build_model_panel(self, parent):
        panel = self._make_panel(parent, "1. Wybierz model routera")
        cb = ttk.Combobox(panel, textvariable=self.selected_model,
                          values=list(MODELS.keys()), state='readonly', width=40)
        cb.pack(fill='x')
        cb.bind('<<ComboboxSelected>>', self._on_model_changed)

        self.model_info = tk.Text(panel, height=4, bg=COLOR_PANEL, fg=COLOR_FG,
                                  font=FONT_BASE, relief='flat',
                                  wrap='word', state='disabled')
        self.model_info.pack(fill='x', pady=(5, 0))
        self._on_model_changed()

    def _on_model_changed(self, event=None):
        model = MODELS.get(self.selected_model.get())
        if not model:
            return
        info = (
            f"SoC: {model.soc}\n"
            f"Router IP: {model.router_ip}    (po flashu {model.post_flash_ip})  PC IP: {model.pc_ip}/{model.subnet_prefix}\n"
            f"Tryb upgrade: {model.upgrade_trigger}\n"
            f"Tylko podpisane obrazy: {'TAK' if model.signed_only else 'nie wiadomo'}  Procedura ze zrodla: {'TAK' if model.verified else 'NIE'}"
        )
        if model.notes:
            info += f"\nUwaga: {model.notes}"
        self.model_info.configure(state='normal')
        self.model_info.delete('1.0', 'end')
        self.model_info.insert('1.0', info)
        self.interval_ms.set(model.interval_ms)
        if model.signed_only or not model.verified:
            self.model_info.configure(fg=COLOR_WARN)
        else:
            self.model_info.configure(fg=COLOR_FG)
        self.model_info.configure(state='disabled')
        self._refresh_checks()

    def _build_firmware_panel(self, parent):
        panel = self._make_panel(parent, "2. Plik firmware (.bin) i INI")
        row1 = ttk.Frame(panel, style="Panel.TFrame")
        row1.pack(fill='x')
        ttk.Entry(row1, textvariable=self.firmware_path).pack(
            side='left', fill='x', expand=True, padx=(0, 5))
        ttk.Button(row1, text="Browse...",
                   command=self._browse_firmware).pack(side='right')

        row2 = ttk.Frame(panel, style="Panel.TFrame")
        row2.pack(fill='x', pady=(5, 0))
        ttk.Checkbutton(row2, text="Force CFE cover (recovery cegly)",
                        variable=self.force_cfe).pack(side='left')
        ttk.Button(row2, text="Generate INI",
                   command=self._generate_ini).pack(side='right')

        self.firmware_info = ttk.Label(panel, text="", style="Panel.TLabel",
                                       foreground=COLOR_DISABLED)
        self.firmware_info.pack(anchor='w', pady=(5, 0))

    def _browse_firmware(self):
        path = filedialog.askopenfilename(
            title="Wybierz firmware .bin",
            filetypes=[("Huawei firmware", "*.bin *.gz.bin"), ("All", "*.*")],
            initialdir=os.getcwd()
        )
        if path:
            self.firmware_path.set(path)
            ini = str(Path(path).with_suffix('.ini'))
            # Feature F9: auto-gen INI jezeli nie istnieje
            if not os.path.isfile(ini):
                if messagebox.askyesno(
                        "Brak INI",
                        f"Plik INI '{os.path.basename(ini)}' nie istnieje.\n\n"
                        f"Wygenerowac automatycznie? (zalecane)"):
                    try:
                        model = MODELS.get(self.selected_model.get())
                        ini = generate_ini_for_firmware(
                            path, force_cfe=self.force_cfe.get(),
                            package_id=model.package_id if model else DEFAULT_PACKAGE_ID,
                            product_id=model.product_id if model else DEFAULT_PRODUCT_ID,
                            partitions=model.default_partitions if model and model.default_partitions else None
                        )
                    except Exception as e:
                        messagebox.showerror("INI gen failed", str(e))
            self.ini_path.set(ini)
            self._update_firmware_info()
            self._refresh_checks()

    def _update_firmware_info(self):
        path = self.firmware_path.get()
        if not path or not os.path.isfile(path):
            self.firmware_info.configure(text="")
            return
        size = os.path.getsize(path)
        ok_magic, magic = check_firmware_magic(path)
        text = f"Size: {size:,} bytes ({size/1024/1024:.2f} MB)"
        if ok_magic:
            text += "  |  Magic: OK"
            self.firmware_info.configure(foreground=COLOR_OK)
        else:
            text += f"  |  Magic: WRONG ({magic.hex()})"
            self.firmware_info.configure(foreground=COLOR_WARN)
        self.firmware_info.configure(text=text)

    def _generate_ini(self):
        path = self.firmware_path.get()
        if not path or not os.path.isfile(path):
            messagebox.showerror("Brak firmware", "Najpierw wybierz plik .bin")
            return
        model = MODELS.get(self.selected_model.get())
        try:
            ini = generate_ini_for_firmware(
                path, force_cfe=self.force_cfe.get(),
                package_id=model.package_id if model else DEFAULT_PACKAGE_ID,
                product_id=model.product_id if model else DEFAULT_PRODUCT_ID,
                partitions=model.default_partitions if model and model.default_partitions else None
            )
            self.ini_path.set(ini)
            messagebox.showinfo("INI", f"Wygenerowano: {os.path.basename(ini)}")
            self._refresh_checks()
        except Exception as e:
            messagebox.showerror("INI Error", str(e))

    def _build_network_panel(self, parent):
        panel = self._make_panel(parent, "3. Karta sieciowa")
        row1 = ttk.Frame(panel, style="Panel.TFrame")
        row1.pack(fill='x')
        self.adapter_combo = ttk.Combobox(row1, textvariable=self.selected_adapter_ip,
                                          state='readonly', width=40)
        self.adapter_combo.pack(side='left', fill='x', expand=True, padx=(0, 5))
        self.adapter_combo.bind('<<ComboboxSelected>>', lambda e: self._refresh_checks())
        ttk.Button(row1, text="Refresh",
                   command=self._refresh_adapters).pack(side='right')

        row2 = ttk.Frame(panel, style="Panel.TFrame")
        row2.pack(fill='x', pady=(5, 0))
        ttk.Button(row2, text="Auto-detect",
                   command=self._auto_detect_adapter).pack(side='left', padx=(0, 5))
        ttk.Button(row2, text="Set static IP",
                   command=self._set_static_ip).pack(side='left', padx=(0, 5))
        ttk.Button(row2, text="Restore network",
                   command=self._restore_dhcp).pack(side='left', padx=(0, 5))

        row3 = ttk.Frame(panel, style="Panel.TFrame")
        row3.pack(fill='x', pady=(5, 0))
        ttk.Button(row3, text="Disable WiFi/VPN",
                   command=self._disable_other_adapters).pack(side='left', padx=(0, 5))
        ttk.Button(row3, text="Re-enable adapters",
                   command=self._enable_disabled_adapters).pack(side='left', padx=(0, 5))
        ttk.Button(row3, text="Set 100Mbps Full",
                   command=self._set_100mbps).pack(side='left')

    def _refresh_adapters(self):
        adapters = list_network_adapters()
        items = []
        for a in adapters:
            tag = ""
            if a.is_wifi:
                tag = " [WiFi - DANGEROUS]"
            elif a.is_virtual:
                tag = " [virtual]"
            elif a.status != "Up":
                tag = f" [{a.status}]"
            items.append(f"{a.ip:18s} - {a.name}{tag}")
        self.adapter_combo['values'] = items
        if not self.selected_adapter_ip.get() and items:
            # Auto-detect
            auto = auto_detect_pc_ip()
            if auto:
                for itm in items:
                    if itm.startswith(auto):
                        self.selected_adapter_ip.set(itm)
                        break

    def _auto_detect_adapter(self):
        auto = auto_detect_pc_ip()
        if auto:
            for itm in self.adapter_combo['values']:
                if itm.startswith(auto):
                    self.selected_adapter_ip.set(itm)
                    self._refresh_checks()
                    return
        messagebox.showwarning("Auto-detect", "Nie znaleziono karty wired (Ethernet)")

    def _get_selected_pc_ip(self) -> str:
        sel = self.selected_adapter_ip.get()
        if not sel:
            return ""
        return sel.split(' - ')[0].strip()

    def _get_selected_adapter_name(self) -> str:
        sel = self.selected_adapter_ip.get()
        if not sel:
            return ""
        parts = sel.split(' - ', 1)
        if len(parts) < 2:
            return ""
        # Strip [WiFi - DANGEROUS] / [virtual] tags
        name = parts[1]
        for tag in [' [WiFi - DANGEROUS]', ' [virtual]', ' [Up]', ' [Disconnected]']:
            name = name.replace(tag, '')
        return name.strip()

    def _set_static_ip(self):
        if not is_admin():
            messagebox.showerror("Admin needed",
                                  "Zmiana IP wymaga uprawnien Administrator")
            return
        model = MODELS.get(self.selected_model.get())
        if not model:
            return
        adapter_name = self._get_selected_adapter_name()
        if not adapter_name:
            messagebox.showerror("Adapter", "Najpierw wybierz karte")
            return
        if messagebox.askyesno(
                "Set static IP",
                f"Ustawic IP {model.pc_ip}/{model.subnet_prefix} na karcie '{adapter_name}'?\n\n"
                f"Stare ustawienia zostana zapisane do {self.network_mgr.BACKUP_FILE.name}"):
            self.network_mgr.backup_state()
            ok = self.network_mgr.set_static_ip(adapter_name, model.pc_ip,
                                                model.subnet_prefix)
            if ok:
                messagebox.showinfo("OK", f"IP {model.pc_ip} ustawiony")
                time.sleep(1)
                self._refresh_adapters()
                self._refresh_checks()
            else:
                messagebox.showerror("FAIL", "Nie udalo sie ustawic IP - sprawdz log")

    def _restore_dhcp(self):
        if not is_admin():
            messagebox.showerror("Admin needed",
                                  "Restore DHCP wymaga Administrator")
            return
        adapter_name = self._get_selected_adapter_name()
        if not adapter_name:
            return
        self.network_mgr.restore_from_backup(adapter_name)
        time.sleep(1)
        self._refresh_adapters()
        self._refresh_checks()

    def _disable_other_adapters(self):
        """Disable WiFi/Tailscale/VPN przed flashem (Feature F3, _flash_prepare.ps1)."""
        if not is_admin():
            messagebox.showerror("Admin needed", "Disable adapters wymaga Administrator")
            return
        keep = self._get_selected_adapter_name()
        if not keep:
            messagebox.showerror("Adapter", "Najpierw wybierz aktywna karte")
            return
        if messagebox.askyesno(
                "Disable other adapters",
                f"Wylaczyc wszystkie inne karty zeby multicast szedl tylko przez '{keep}'?\n\n"
                f"Wylaczone karty zostana zachowane do auto-restore po flashu."):
            disabled = self.network_mgr.disable_other_adapters(keep)
            messagebox.showinfo(
                "Done",
                f"Wylaczono {len(disabled)} kart: {', '.join(disabled) if disabled else '(nic do wylaczenia)'}"
            )
            self._refresh_adapters()
            self._refresh_checks()

    def _enable_disabled_adapters(self):
        """Re-enable adapters wylaczone wczesniej (Feature F3)."""
        if not is_admin():
            messagebox.showerror("Admin needed", "Enable adapters wymaga Administrator")
            return
        count = self.network_mgr.enable_disabled_adapters()
        messagebox.showinfo("Done", f"Re-enabled {count} adapter(s)")
        self._refresh_adapters()
        self._refresh_checks()

    def _set_100mbps(self):
        """Set 100Mbps Full Duplex (Feature F2, _flash_prepare.ps1)."""
        if not is_admin():
            messagebox.showerror("Admin needed", "Set speed wymaga Administrator")
            return
        adapter_name = self._get_selected_adapter_name()
        if not adapter_name:
            return
        if self.network_mgr.set_speed_duplex_100m_full(adapter_name):
            messagebox.showinfo("OK", "100Mbps Full Duplex ustawiony (zalecane dla multicast)")
        else:
            messagebox.showinfo(
                "Info",
                "Speed/Duplex juz ustawione lub karta nie obsluguje. "
                "Sprawdz ustawienia karty manualnie."
            )

    def _build_settings_panel(self, parent):
        panel = self._make_panel(parent, "4. Ustawienia zaawansowane")
        grid = ttk.Frame(panel, style="Panel.TFrame")
        grid.pack(fill='x')

        ttk.Label(grid, text="Interval (ms):",
                  style="Panel.TLabel").grid(row=0, column=0, sticky='w')
        ttk.Entry(grid, textvariable=self.interval_ms, width=10).grid(
            row=0, column=1, sticky='w', padx=5)

        ttk.Label(grid, text="Max passes:",
                  style="Panel.TLabel").grid(row=0, column=2, sticky='w', padx=(20, 0))
        ttk.Entry(grid, textvariable=self.max_passes, width=10).grid(
            row=0, column=3, sticky='w', padx=5)

        ttk.Label(grid, text="TTL multicast:",
                  style="Panel.TLabel").grid(row=1, column=0, sticky='w', pady=(5, 0))
        ttk.Entry(grid, textvariable=self.ttl, width=10).grid(
            row=1, column=1, sticky='w', padx=5, pady=(5, 0))

        row3 = ttk.Frame(panel, style="Panel.TFrame")
        row3.pack(fill='x', pady=(5, 0))
        ttk.Checkbutton(row3, text="Listen for router responses",
                        variable=self.listen_mode).pack(side='left')

        row4 = ttk.Frame(panel, style="Panel.TFrame")
        row4.pack(fill='x', pady=(5, 0))
        ttk.Checkbutton(row4, text="Unicast (zamiast multicast):",
                        variable=self.use_unicast).pack(side='left')
        ttk.Entry(row4, textvariable=self.unicast_ip, width=20).pack(
            side='left', padx=5)

    def _build_buttons(self, parent):
        panel = ttk.Frame(parent, style="TFrame")
        panel.pack(fill='x', pady=10)
        self.start_btn = ttk.Button(panel, text="▶ START FLASH", style="Big.TButton",
                                    command=self._on_start_flash)
        self.start_btn.pack(fill='x', padx=20, pady=5)

        self.stop_btn = ttk.Button(panel, text="■ STOP", style="Danger.TButton",
                                   command=self._on_stop_flash, state='disabled')
        self.stop_btn.pack(fill='x', padx=20, pady=5)

        # Post-flash + utility buttons (Feature F1)
        utils = ttk.Frame(parent, style="TFrame")
        utils.pack(fill='x', pady=(5, 0))
        ttk.Button(utils, text="📡 Open Telnet (post-flash)",
                   command=self._open_telnet).pack(side='left', padx=(20, 5))
        ttk.Button(utils, text="⚙️ LED states info",
                   command=self._show_led_info).pack(side='left', padx=5)
        ttk.Button(utils, text="ℹ️ About",
                   command=self._show_about).pack(side='right', padx=(5, 20))

    def _build_status_panel(self, parent):
        panel = ttk.Frame(parent, style="Panel.TFrame", padding=10)
        panel.pack(fill='x', pady=5)

        header = ttk.Frame(panel, style="Panel.TFrame")
        header.pack(fill='x')
        ttk.Label(header, text="Pre-flight checklist",
                  style="Panel.TLabel", font=FONT_BOLD,
                  foreground=COLOR_ACCENT).pack(side='left')
        ttk.Button(header, text="↻ Re-check",
                   command=self._refresh_checks).pack(side='right')

        self.checks_frame = ttk.Frame(panel, style="Panel.TFrame")
        self.checks_frame.pack(fill='x', pady=(5, 0))

        self.checks_summary = ttk.Label(panel, text="0 / 0 OK",
                                        style="Panel.TLabel",
                                        font=FONT_BOLD)
        self.checks_summary.pack(anchor='w', pady=(5, 0))

    def _refresh_checks(self):
        # Bug: _on_model_changed wywoluje to PRZED _build_status_panel - skip jak nie ma checks_frame
        if not hasattr(self, 'checks_frame'):
            return
        # Run safety checks
        firmware = self.firmware_path.get()
        ini = self.ini_path.get() if self.ini_path.get() else (
            str(Path(firmware).with_suffix('.ini')) if firmware else ""
        )
        pc_ip = self._get_selected_pc_ip()
        model = MODELS.get(self.selected_model.get())

        checker = SafetyChecker(
            firmware_path=firmware, ini_path=ini, pc_ip=pc_ip,
            model=model, expert_mode=self.expert_mode.get()
        )
        self.checks = checker.run_all()

        # Render
        for w in self.checks_frame.winfo_children():
            w.destroy()

        ok_count = 0
        for c in self.checks:
            row = ttk.Frame(self.checks_frame, style="Panel.TFrame")
            row.pack(fill='x', pady=1)
            if c.status == "PASS":
                icon = "✓"
                color = COLOR_OK
                ok_count += 1
            elif c.status == "WARN":
                icon = "!"
                color = COLOR_WARN
            elif c.status == "FAIL":
                icon = "✗"
                color = COLOR_ERROR
            else:
                icon = "?"
                color = COLOR_DISABLED
            ttk.Label(row, text=f"  {icon}", background=COLOR_PANEL,
                      foreground=color, font=FONT_BOLD).pack(side='left')
            text = f" {c.name}"
            if c.message:
                text += f" — {c.message}"
            ttk.Label(row, text=text, background=COLOR_PANEL,
                      foreground=color, font=FONT_BASE).pack(
                side='left', fill='x', expand=True)

        total = len(self.checks)
        self.checks_summary.configure(
            text=f"{ok_count} / {total} OK",
            foreground=COLOR_OK if ok_count == total else COLOR_WARN
        )

        # Enable START tylko jak no blocking failure
        blocking = any(c.status == "FAIL" and c.blocking and not self.expert_mode.get()
                       for c in self.checks)
        self.start_btn.configure(
            state='disabled' if blocking or self.is_flashing else 'normal'
        )

    def _build_progress_panel(self, parent):
        panel = ttk.Frame(parent, style="Panel.TFrame", padding=10)
        panel.pack(fill='x', pady=5)
        ttk.Label(panel, text="Progress", style="Panel.TLabel",
                  font=FONT_BOLD, foreground=COLOR_ACCENT).pack(anchor='w')

        self.progress_bar = ttk.Progressbar(panel, mode='determinate',
                                            style="Horizontal.TProgressbar")
        self.progress_bar.pack(fill='x', pady=(5, 5))

        self.progress_text = ttk.Label(panel, text="Pass: 0 / Packets: 0 / Bytes: 0",
                                       style="Panel.TLabel", font=FONT_BASE)
        self.progress_text.pack(anchor='w')

    def _build_log_panel(self, parent):
        panel = ttk.Frame(parent, style="Panel.TFrame", padding=10)
        panel.pack(fill='both', expand=True, pady=5)
        ttk.Label(panel, text="Log", style="Panel.TLabel",
                  font=FONT_BOLD, foreground=COLOR_ACCENT).pack(anchor='w')
        self.log_text = scrolledtext.ScrolledText(
            panel, height=20, bg=COLOR_PANEL, fg=COLOR_FG,
            insertbackground=COLOR_FG, font=FONT_BASE,
            relief='flat', state='disabled', wrap='word'
        )
        self.log_text.pack(fill='both', expand=True, pady=(5, 0))

    # --- Flash actions ---
    def _on_start_flash(self):
        if self.is_flashing:
            return
        # Final confirmation
        firmware = self.firmware_path.get()
        ini = self.ini_path.get() or str(Path(firmware).with_suffix('.ini'))
        pc_ip = self._get_selected_pc_ip()
        model = MODELS.get(self.selected_model.get())

        confirm_msg = (
            f"PRZED ROZPOCZECIEM FLASH'A:\n\n"
            f"Model:       {model.name}\n"
            f"Firmware:    {os.path.basename(firmware)}\n"
            f"INI:         {os.path.basename(ini)}\n"
            f"Karta:       {self._get_selected_adapter_name()} ({pc_ip})\n"
            f"Dest:        {self.unicast_ip.get() if self.use_unicast.get() else MULTICAST_IP}\n"
            f"Interval:    {self.interval_ms.get()}ms\n"
            f"Max passes:  {self.max_passes.get()}\n\n"
        )
        if model.signed_only:
            confirm_msg += (
                "*** UWAGA: ten model przyjmuje tylko obrazy PODPISANE przez Huawei\n"
                "    (np. oficjalny *_main_debug.bin). Wlasny obraz zostanie odrzucony.\n\n"
            )
        if not model.verified:
            confirm_msg += "*** Procedura dla tego modelu nie jest potwierdzona zrodlem.\n\n"
        confirm_msg += "Wpisz UNBRICK aby kontynuowac:"

        ans = self._ask_text("Confirm flash", confirm_msg)
        if ans != "UNBRICK":
            LOG.info("Flash anulowany przez user'a")
            return

        # Build engine
        try:
            self.network_mgr.backup_state()
            dest_ip = self.unicast_ip.get() if self.use_unicast.get() else MULTICAST_IP
            self.engine = MutEngine(
                firmware_path=firmware, ini_path=ini,
                pc_ip=pc_ip, dest_ip=dest_ip, port=MULTICAST_PORT,
                interval_ms=self.interval_ms.get(),
                ttl=self.ttl.get(),
                max_passes=self.max_passes.get(),
                use_multicast=not self.use_unicast.get(),
                listen=self.listen_mode.get(),
                progress_callback=self._on_progress,
                log_callback=lambda msg, lvl='INFO': LOG.log(
                    logging.WARNING if lvl == 'WARN' else
                    (logging.ERROR if lvl == 'ERROR' else logging.INFO), msg
                )
            )
        except Exception as e:
            messagebox.showerror("Engine error", str(e))
            LOG.exception("Engine init failed")
            return

        self.is_flashing = True
        self.engine.start()
        self.start_btn.configure(state='disabled')
        self.stop_btn.configure(state='normal')
        LOG.info(">>> FLASH STARTED <<<")
        self._poll_engine()

    def _ask_text(self, title: str, prompt: str) -> str:
        """Modal dialog z text input."""
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.geometry("500x400")
        dialog.configure(bg=COLOR_BG)
        dialog.transient(self.root)
        dialog.grab_set()

        ttk.Label(dialog, text=prompt, justify='left',
                  background=COLOR_BG, foreground=COLOR_FG,
                  font=FONT_BASE, wraplength=480).pack(padx=15, pady=15)
        var = tk.StringVar()
        entry = ttk.Entry(dialog, textvariable=var, font=FONT_BIG)
        entry.pack(fill='x', padx=15, pady=5)
        entry.focus()

        result = [""]

        def on_ok():
            result[0] = var.get()
            dialog.destroy()

        def on_cancel():
            result[0] = ""
            dialog.destroy()

        btn_frame = ttk.Frame(dialog, style="TFrame")
        btn_frame.pack(pady=10)
        ttk.Button(btn_frame, text="Cancel", command=on_cancel).pack(side='left', padx=5)
        ttk.Button(btn_frame, text="OK", command=on_ok,
                   style="Danger.TButton").pack(side='left', padx=5)
        entry.bind('<Return>', lambda e: on_ok())
        dialog.wait_window()
        return result[0]

    def _on_stop_flash(self):
        if self.engine:
            LOG.info(">>> STOP requested <<<")
            self.engine.stop()
        self.is_flashing = False
        self.start_btn.configure(state='normal')
        self.stop_btn.configure(state='disabled')
        self._refresh_checks()

    def _on_progress(self, **kw):
        # Called from engine thread - schedule to GUI thread (Bug B3: try/except)
        try:
            if self.root.winfo_exists():
                self.root.after(0, self._update_progress_ui, kw)
        except (tk.TclError, RuntimeError):
            pass  # window destroyed

    def _update_progress_ui(self, kw):
        """Update progress + ETA + speed (Feature F6)."""
        pct = kw.get('pct', 0)
        if 'pct' in kw:
            self.progress_bar['value'] = pct
        bytes_sent = kw.get('bytes_sent', 0)
        packets = kw.get('packets', 0)
        # ETA + speed
        if self.engine and self.engine.stats.start_time:
            elapsed = time.time() - self.engine.stats.start_time
            speed_kbps = (bytes_sent / 1024.0) / elapsed if elapsed > 0 else 0
            eta_str = ""
            if pct > 0 and elapsed > 5:
                total_time = elapsed * 100.0 / pct
                remaining = max(0, total_time - elapsed)
                eta_str = f" ETA: {int(remaining/60)}m{int(remaining%60)}s"
            speed_str = f" {speed_kbps:.1f} KB/s"
        else:
            eta_str = ""
            speed_str = ""
        text = (f"Pass: {kw.get('pass_num', 0)} / "
                f"Packets: {packets:,} / "
                f"Bytes: {bytes_sent:,}")
        if 'pct' in kw:
            text += f" ({pct:.1f}%)"
        text += speed_str + eta_str
        try:
            self.progress_text.configure(text=text)
        except tk.TclError:
            pass

    def _poll_engine(self):
        """Sprawdz czy engine jeszcze dziala (Bug B3: safe winfo_exists)."""
        try:
            if not self.root.winfo_exists():
                return
        except (tk.TclError, RuntimeError):
            return
        if self.engine and self.engine.running:
            try:
                self.root.after(500, self._poll_engine)
            except tk.TclError:
                return
        else:
            was_flashing = self.is_flashing
            self.is_flashing = False
            try:
                self.start_btn.configure(state='normal')
                self.stop_btn.configure(state='disabled')
            except tk.TclError:
                return
            self._refresh_checks()
            if was_flashing:
                LOG.info(">>> FLASH FINISHED <<<")
                # Pokaz post-flash dialog (Feature F1, F5)
                self._show_post_flash_dialog()

    def _cleanup(self):
        """Atexit cleanup - restore network."""
        if self.engine:
            try:
                self.engine.stop()
            except Exception:
                pass

    def _open_telnet(self):
        """Otworz interaktywne telnet do routera (Feature F1, Guide.txt krok 13)."""
        model = MODELS.get(self.selected_model.get())
        ip = model.post_flash_ip if model else DEFAULT_ROUTER_IP_AFTER_FLASH

        if self.network_mgr.open_telnet_window(ip):
            messagebox.showinfo(
                "Telnet otwarty",
                f"Otwarto okno cmd z telnet {ip}.\n\n"
                f"W otwartym oknie wpisz:\n"
                f"  diag restore default\n\n"
                f"Czekaj 5 sekund, potem zamknij okno i restart routera."
            )
        else:
            messagebox.showerror("Telnet failed",
                                  "Nie udalo sie otworzyc telnet'a. "
                                  "Sprawdz czy Telnet Client jest enabled w Windows Features.")

    def _show_led_info(self):
        """Pokaz tabele kolorow LED (Feature F5)."""
        info = (
            "=== Stany LED routera Huawei (WS7200/AX3) ===\n\n"
            "PRZED FLASH (router-cegla):\n"
            "  • Czerwona pulsujaca (bootloop)    -> firmware bad, wprowadz tryb upgrade\n"
            "  • Czerwona stala                    -> upgrade mode (OK, mozna flashowac)\n\n"
            "PODCZAS FLASH:\n"
            "  • Czerwona MIGA SZYBKO              -> transfer multicast trwa (OK!)\n"
            "  • Czerwona STALA (nie miga)         -> packetey NIE docieraja!\n"
            "      -> sprawdz: kabel, IP karty, interval (uzyj 5ms!)\n\n"
            "PO ZAKONCZENIU TRANSFERU:\n"
            "  • Czerwona MIGA WOLNO               -> NAND write w toku, NIE WYLACZAJ!\n"
            "  • Zielona STALA                     -> SUKCES! Restart routera.\n\n"
            "PO RESTARCIE:\n"
            "  • Pomaranczowo-czerwona             -> debug firmware boot (NORMAL!)\n"
            "      -> teraz: telnet 192.168.1.1 + 'diag restore default'\n"
            "  • Niebieska/zielona normalna        -> normal firmware boot OK\n"
            "  • Czerwona pulsujaca (bootloop)    -> flash failed, sprobuj ponownie\n\n"
            "E5186 (LTE):\n"
            "  • Niebieska stala  -> upgrade mode active\n"
            "  • WiFi LED blink   -> transferring\n"
            "  • WiFi LED slow blink -> done (sukces)\n"
        )
        dialog = tk.Toplevel(self.root)
        dialog.title("LED states info")
        dialog.geometry("600x500")
        dialog.configure(bg=COLOR_BG)
        text = scrolledtext.ScrolledText(
            dialog, bg=COLOR_PANEL, fg=COLOR_FG, font=FONT_BASE,
            wrap='word', state='normal', relief='flat'
        )
        text.pack(fill='both', expand=True, padx=10, pady=10)
        text.insert('1.0', info)
        text.configure(state='disabled')
        ttk.Button(dialog, text="Close", command=dialog.destroy).pack(pady=10)

    def _show_about(self):
        """About dialog (Feature F8)."""
        msg = (
            f"{APP_NAME} v{APP_VERSION}\n\n"
            f"Open-source Python clone of HuaweiMUT.exe\n"
            f"Reverse-engineered z 389KB MFC binary (2008-05-15).\n\n"
            f"Wspierane modele: WS7200, AX3, Honor R3, E5186, B315, B525,\n"
            f"B535, HG630V2, HG633, HG659.\n\n"
            f"License: MIT\n"
            f"GitHub: https://github.com/<your-repo>\n\n"
            f"Credits:\n"
            f"  Jari Turkia (blog.hqcodeshop.fi) - E5186 unbrick guide\n"
            f"  micha102 - oryginalny generate_ini_file.py\n"
            f"  4PDA + XDA + OpenWrt - hardware analysis & recovery procedures\n\n"
            f"Disclaimer: Uzywasz na wlasna odpowiedzialnosc.\n"
            f"WS7200/AX3: wgrywaj tylko obrazy podpisane przez Huawei (patrz opis modelu).\n"
            f"Patrz docs/research/FINAL_REPORT.md."
        )
        messagebox.showinfo(f"About {APP_NAME}", msg)

    def _show_post_flash_dialog(self):
        """Pokaz user'owi co zrobic po flashu (Feature F1, Guide.txt kroki 10-13)."""
        try:
            if not self.root.winfo_exists():
                return
        except (tk.TclError, RuntimeError):
            return
        model = MODELS.get(self.selected_model.get())
        secure_warning = ""
        if model and model.signed_only:
            secure_warning = (
                "\n*** UWAGA: ten model przyjmuje tylko obrazy podpisane przez Huawei.\n"
                "Czerwona stala dioda = obraz odrzucony albo pakiety nie dochodza.\n\n"
            )

        dialog = tk.Toplevel(self.root)
        dialog.title("Flash zakonczony - co dalej?")
        dialog.geometry("700x600")
        dialog.configure(bg=COLOR_BG)
        dialog.transient(self.root)

        info = scrolledtext.ScrolledText(
            dialog, bg=COLOR_PANEL, fg=COLOR_FG, font=FONT_BASE,
            wrap='word', state='normal', relief='flat', height=20
        )
        info.pack(fill='both', expand=True, padx=10, pady=10)
        info.insert('1.0',
            f"=== Flash zakonczony ({self.engine.stats.passes_completed if self.engine else 0} pass) ===\n\n"
            f"{secure_warning}"
            f"PRZED PIERWSZYM RESTARTEM SPRAWDZ DIODE:\n"
            f"  - Zielona stala = SUKCES, przejdz do kroku 1\n"
            f"  - Czerwona miga wolno = jeszcze NAND write, czekaj!\n"
            f"  - Czerwona stala = pakiety nie doszly, sprobuj jeszcze raz (przycisk H + power)\n"
            f"  - Pulsuje czerwono = bootloop, niestety flash failed\n\n"
            f"KROKI POST-FLASH (Guide.txt 10-13):\n"
            f"  1. Zielona LED -> wylacz zasilanie routera, wlacz znowu\n"
            f"  2. Po restart'cie LED bedzie POMARANCZOWO-CZERWONA = NORMAL\n"
            f"     (to debug firmware, jeszcze nie skonfigurowany)\n"
            f"  3. (Opcjonalnie) ustaw default gateway 192.168.1.1 na karcie\n"
            f"     (do tej pory bylo bez gateway, teraz potrzebne)\n"
            f"  4. Otworz Telnet do 192.168.1.1 (przycisk ponizej)\n"
            f"  5. Wpisz: diag restore default\n"
            f"  6. Czekaj 5 sekund\n"
            f"  7. Wylacz/wlacz router ostatni raz\n"
            f"  8. Router wstanie z fabryczna konfiguracja\n"
            f"  9. WiFi 'HUAWEI-...' bedzie dostepne, GUI: http://192.168.3.1\n\n"
            f"PRZYWROCENIE INTERNETU NA PC:\n"
            f"  - Kliknij 'Restore network' ponizej (DHCP + re-enable WiFi)\n"
        )
        info.configure(state='disabled')

        # Buttons
        btns = ttk.Frame(dialog, style="TFrame")
        btns.pack(fill='x', padx=10, pady=10)

        def do_telnet():
            self.network_mgr.open_telnet_window("192.168.1.1")

        def do_restore():
            adapter_name = self._get_selected_adapter_name()
            if adapter_name:
                self.network_mgr.restore_from_backup(adapter_name)
            self.network_mgr.enable_disabled_adapters()
            self.network_mgr.renew_dhcp()
            messagebox.showinfo("Restored", "Sieci przywrocono - DHCP + adapters re-enabled")

        ttk.Button(btns, text="📡 Open Telnet 192.168.1.1",
                   command=do_telnet).pack(side='left', padx=5)
        ttk.Button(btns, text="↻ Restore network",
                   command=do_restore).pack(side='left', padx=5)
        ttk.Button(btns, text="Close",
                   command=dialog.destroy).pack(side='right', padx=5)

    def _on_close(self):
        """Bug B5: Auto-restore network state przy close."""
        if self.is_flashing:
            if not messagebox.askyesno(
                    "Flash w toku!",
                    "Flash jeszcze trwa! Na pewno zamknac?\n"
                    "(Zatrzyma wysylanie i sproboje przywrocic siec)"):
                return

        # Sprawdz czy zostal static IP zostal ustawiony - oferuj restore
        if self.network_mgr.BACKUP_FILE.exists():
            if messagebox.askyesno(
                    "Przywrocic siec?",
                    "Wykryto ze siec byla zmieniana (static IP).\n\n"
                    "Przywrocic DHCP + re-enable disabled adapters?\n"
                    "(Zalecane jak skonczyles flash)"):
                adapter_name = self._get_selected_adapter_name()
                if adapter_name:
                    self.network_mgr.restore_from_backup(adapter_name)
                self.network_mgr.enable_disabled_adapters()
                self.network_mgr.renew_dhcp()
                LOG.info("Network state restored")

        self._cleanup()
        try:
            self.root.destroy()
        except tk.TclError:
            pass


# ============================================================================
