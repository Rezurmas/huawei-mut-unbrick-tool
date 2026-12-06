"""Logowanie i uruchomienie GUI."""
import datetime
import logging
import sys
import time
from pathlib import Path

from .constants import APP_NAME, APP_VERSION, STATE_DIR
from .network import is_admin


def setup_logging(log_dir: Path = None, verbose: bool = False) -> logging.Logger:
    """Plik (DEBUG) + konsola. Gdy katalog roboczy jest tylko do odczytu - log trafia do %LOCALAPPDATA%."""
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    log = logging.getLogger("unbrick_tool")
    log.setLevel(logging.DEBUG)
    log.handlers.clear()
    file_handler = None
    for d in (log_dir or Path.cwd(), STATE_DIR):
        try:
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"_unbrick_log_{stamp}.txt"
            file_handler = logging.FileHandler(path, encoding="utf-8")
            break
        except OSError:
            continue
    if file_handler:
        file_handler.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)-7s %(message)s", "%H:%M:%S"))
        log.addHandler(file_handler)
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    console.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
    log.addHandler(console)
    log.info("=== %s v%s ===", APP_NAME, APP_VERSION)
    if file_handler:
        log.info("Log file: %s", file_handler.baseFilename)
    return log


def run_gui() -> int:
    import tkinter as tk
    from tkinter import messagebox
    from .gui import UnbrickGUI
    if not is_admin():
        print("UWAGA: brak uprawnien Administratora - zmiana IP/firewall i bind portu moga nie dzialac.")
        time.sleep(1)
    root = tk.Tk()
    UnbrickGUI(root)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    except Exception as e:                                  # noqa: BLE001
        logging.getLogger("unbrick_tool").exception("Fatal error")
        messagebox.showerror("Crash", f"Fatal error:\n{e}")
        return 1
    return 0
