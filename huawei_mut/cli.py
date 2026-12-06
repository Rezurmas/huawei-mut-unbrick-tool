"""Tryb wiersza polecen."""
import argparse
import logging
import time
from pathlib import Path

from . import constants as C
from .constants import (APP_NAME, APP_VERSION, DEFAULT_TTL, FALLBACK_INTERVAL_MS, MAX_PASSES_DEFAULT, MULTICAST_IP,
                        MULTICAST_PORT)
from .engine import MutEngine
from .models import DEFAULT_MODEL, MODELS
from .network import adapter_for_ip, auto_detect_pc_ip, list_network_adapters
from .protocol import generate_ini_for_firmware, validate_ini
from .safety import SafetyChecker

LOG = logging.getLogger("unbrick_tool")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=f"{APP_NAME} v{APP_VERSION} - GUI/CLI dla protokolu MUT",
        epilog="Przyklady:\n  python -m huawei_mut                                  # GUI\n"
               "  python -m huawei_mut --list-adapters\n"
               "  python -m huawei_mut fw.bin --gen-ini\n"
               "  python -m huawei_mut fw.bin --model \"WS7200 / AX3 Pro\" --pc-ip 192.168.1.5 -v\n"
               "  python -m huawei_mut --list-models",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("firmware", nargs="?", help="plik .bin (tryb CLI)")
    p.add_argument("--gui", action="store_true", help="wymus GUI")
    p.add_argument("--cli", action="store_true", help="wymus CLI")
    p.add_argument("--ini", help="plik .ini (domyslnie obok firmware)")
    p.add_argument("--model", default=DEFAULT_MODEL, choices=list(MODELS), help="preset: interwal, ID, partycje, uwagi")
    p.add_argument("--pc-ip", help="IP karty PC (domyslnie auto)")
    p.add_argument("--list-adapters", action="store_true")
    p.add_argument("--list-models", action="store_true", help="pokaz presety i zrodla procedur")
    p.add_argument("--gen-ini", action="store_true", help="wygeneruj INI i zakoncz")
    p.add_argument("--check-ini", action="store_true", help="sprawdz INI (pola, INI_CRC_SUM, rozmiar, CRC) i zakoncz")
    p.add_argument("--force-cfe", action="store_true", help="partycja CFE jako 'cover' (ryzykowne)")
    p.add_argument("--unicast", metavar="IP", help="wyslij na IP zamiast multicastu (eksperyment)")
    p.add_argument("--interval", type=float, help=f"ms miedzy pakietami (preset modelu; zapas: {FALLBACK_INTERVAL_MS})")
    p.add_argument("--ttl", type=int, default=DEFAULT_TTL, help="IP_MULTICAST_TTL (domyslnie 1; 0 = nic nie wychodzi na kabel)")
    p.add_argument("--passes", type=int, default=MAX_PASSES_DEFAULT)
    p.add_argument("--no-listen", action="store_true", help="nie nasluchuj odpowiedzi routera")
    p.add_argument("--allow-wifi", action="store_true")
    p.add_argument("--dry-run", action="store_true", help="zbuduj pakiety i pokaz plan wysylki, nic nie wysylaj")
    p.add_argument("--expert", action="store_true", help="ignoruj blokujace bledy kontroli (na wlasne ryzyko)")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def _list_models() -> int:
    for m in MODELS.values():
        print(f"{m.name:26s} {m.soc:24s} interwal={m.interval_ms}ms  podpis={'tak' if m.signed_only else '?'}  "
              f"zrodlo={'TAK' if m.verified else 'brak'}")
        print(f"    wejscie w tryb upgrade: {m.upgrade_trigger}")
        for s in m.sources:
            print(f"    zrodlo: {s}")
        if m.notes:
            print(f"    uwagi: {m.notes}")
    return 0


def _list_adapters() -> int:
    adapters = list_network_adapters()
    print(f"{APP_NAME} v{APP_VERSION} - adaptery")
    if not adapters:
        print("  Brak kart z IPv4")
        return 1
    for i, a in enumerate(adapters):
        tag = " [WiFi - NIEZALECANE]" if a.is_wifi else " [virtual]" if a.is_virtual else ""
        print(f"  [{i}] {a.ip:18s} {a.name}{tag} status={a.status}")
    if auto := auto_detect_pc_ip():
        print(f"\nAuto-detect wybralby: {auto}")
    return 0


def run(args) -> int:
    if args.list_models:
        return _list_models()
    if args.list_adapters:
        return _list_adapters()
    fw = args.firmware
    if not fw or not Path(fw).is_file():
        print(f"BLAD: {'brak pliku firmware' if not fw else 'plik nie istnieje: ' + fw}")
        return 1
    model = MODELS[args.model]
    ini = args.ini or str(Path(fw).with_suffix(".ini"))
    if args.gen_ini or args.force_cfe or not Path(ini).is_file():
        ini = generate_ini_for_firmware(fw, force_cfe=args.force_cfe, ini_path=ini, package_id=model.package_id or "fnt-HGW",
                                        product_id=model.product_id or "fnt-HGW", partitions=model.partitions or None)
        if args.gen_ini:
            print(f"[OK] INI gotowy: {ini}")
            return 0
    if args.check_ini:
        problems = validate_ini(ini, fw)
        print("\n".join(problems) if problems else "[OK] INI poprawny")
        return 1 if problems else 0
    pc_ip = args.pc_ip or auto_detect_pc_ip()
    if not pc_ip:
        print("BLAD: nie znaleziono karty - uzyj --list-adapters")
        return 1
    if (a := adapter_for_ip(pc_ip)) and a.is_wifi and not args.allow_wifi:
        print(f"BLAD: {pc_ip} to karta WiFi! (--allow-wifi na wlasne ryzyko)")
        return 2

    checker = SafetyChecker(fw, ini, pc_ip, model, expert_mode=args.expert)
    for c in checker.run_all():
        if c.status != "PASS":
            print(f"  [{c.status}] {c.name}: {c.description} {c.message}")
    if checker.is_blocking_failure():
        print("BLAD: blokujace problemy powyzej (--expert aby zignorowac)")
        return 3
    print(f"Model: {model.name} | {model.upgrade_trigger}")

    engine = MutEngine(fw, ini, pc_ip, dest_ip=args.unicast or MULTICAST_IP, port=MULTICAST_PORT,
                       interval_ms=args.interval if args.interval is not None else model.interval_ms, ttl=args.ttl,
                       max_passes=args.passes, use_multicast=args.unicast is None, listen=not args.no_listen,
                       log_callback=lambda msg, lvl="INFO": print(f"[{lvl}] {msg}"))
    if args.dry_run:
        n = sum(1 for _ in engine._packet_stream())
        per_pass = (n + 2) * engine.interval_ms / 1000
        print(f"[dry-run] {n} pakietow x {C.PACKET_SIZE} B na przejscie, ok. {per_pass:.1f} s/przejscie, "
              f"{args.passes} przejsc = ok. {per_pass * args.passes / 60:.1f} min; adres {engine.dest_ip}:{MULTICAST_PORT}, "
              f"TTL {engine.ttl}, interwal {engine.interval_ms} ms. Nic nie wyslano.")
        return 0
    print(f"Firmware: {fw} ({engine.file_size:,} B, CRC=0x{engine.firmware_crc:08X}); "
          f"{engine.dest_ip}:{MULTICAST_PORT}; interwal {engine.interval_ms} ms; max {args.passes} przejsc. Ctrl+C = stop.")
    engine.start()
    try:
        while engine.running:
            time.sleep(1)
            if args.verbose:
                s = engine.stats
                print(f"  passes={s.passes_completed} packets={s.packets_sent} bytes={s.bytes_sent:,} errors={s.errors}")
    except KeyboardInterrupt:
        print("\n[Ctrl+C] Stopping...")
    finally:
        engine.stop()
    s = engine.stats
    print(f"\nDONE. Passes: {s.passes_completed}, Packets: {s.packets_sent}, Bytes: {s.bytes_sent:,}, "
          f"odpowiedzi routera: {len(s.responses_received)}")
    return 0


def main(argv=None) -> int:
    from .app import setup_logging
    args = build_parser().parse_args(argv)
    setup_logging(Path.cwd(), verbose=args.verbose)
    try:
        import tkinter
        has_tk = bool(tkinter)
    except ImportError:
        has_tk = False
    cli = not args.gui and (args.cli or args.list_adapters or args.list_models or args.gen_ini or args.check_ini
                            or args.firmware is not None or not has_tk)
    if cli:
        if not has_tk:
            LOG.warning("tkinter niedostepny - tryb CLI")
        return run(args)
    from .app import run_gui
    return run_gui()
