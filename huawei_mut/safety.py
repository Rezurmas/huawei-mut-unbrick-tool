"""Kontrole przed startem (pre-flight)."""
import ipaddress
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from .constants import INI_REQUIRED
from .models import MODELS, ModelPreset
from .network import adapter_for_ip, is_admin, relaunch_as_admin, router_is_alive
from .protocol import check_firmware_magic, crc32, parse_ini, parse_partitions, process_firmware_file


@dataclass
class SafetyCheck:
    name: str
    description: str
    status: str = "PENDING"             # PASS / WARN / FAIL
    message: str = ""
    blocking: bool = True
    fixable: bool = False
    fix_action: Optional[Callable] = None


class SafetyChecker:
    def __init__(self, firmware_path: str = "", ini_path: str = "", pc_ip: str = "",
                 model: ModelPreset = None, expert_mode: bool = False):
        self.firmware_path, self.ini_path, self.pc_ip = firmware_path, ini_path, pc_ip
        self.model = model or MODELS["Custom (manual config)"]
        self.expert_mode = expert_mode
        self.checks: List[SafetyCheck] = []

    def run_all(self) -> List[SafetyCheck]:
        self.checks = []
        fw = bool(self.firmware_path and os.path.isfile(self.firmware_path))
        if not self.ini_path and self.firmware_path:
            self.ini_path = str(Path(self.firmware_path).with_suffix(".ini"))
        ini = bool(self.ini_path and os.path.isfile(self.ini_path))
        adapter = adapter_for_ip(self.pc_ip) if self.pc_ip else None     # jedno zapytanie (cache) dla 3 kontroli
        self._admin()
        self._firmware(fw)
        self._ini(fw, ini)
        self._adapter(adapter)
        self._subnet()
        self._router_silent()
        self._signing()
        return self.checks

    def is_blocking_failure(self) -> bool:
        return not self.expert_mode and any(c.status == "FAIL" and c.blocking for c in self.checks)

    def _add(self, name, description, status, message="", blocking=True, fixable=False, fix_action=None):
        self.checks.append(SafetyCheck(name, description, status, message, blocking, fixable, fix_action))

    # ---- kontrole -----------------------------------------------------------
    def _admin(self):
        if is_admin():
            self._add("Admin uprawnienia", "Proces uruchomiony jako Admin", "PASS", "OK")
        else:
            self._add("Admin uprawnienia", "Wymagane do bind portu 13456 + zmiany IP karty", "FAIL",
                      "Restart jako Administrator", fixable=True, fix_action=relaunch_as_admin)
        if sys.version_info < (3, 8):
            self._add("Python version", "Wymagane >= 3.8", "FAIL", f"Masz {sys.version}")

    def _firmware(self, exists: bool):
        if not self.firmware_path:
            return self._add("Firmware file", "Plik .bin firmware", "FAIL", "Nie wybrano pliku")
        if not exists:
            return self._add("Firmware file", "", "FAIL", f"Plik nie istnieje: {self.firmware_path}")
        size = os.path.getsize(self.firmware_path)
        if size < 1024 * 1024:
            self._add("Firmware file", "", "WARN", f"Plik tylko {size} bytes - prawdopodobnie uszkodzony", blocking=False)
        else:
            self._add("Firmware file", f"{size:,} bytes", "PASS")
        ok, magic = check_firmware_magic(self.firmware_path)
        if ok:
            self._add("Firmware magic", "Huawei magic 0x1AF00F1A na offset 0x4", "PASS")
        else:
            self._add("Firmware magic", "Magic NIE pasuje - to NIE Huawei firmware?", "WARN",
                      f"Magic={magic.hex()} (oczekiwane: 1af00f1a)", blocking=False)

    def _ini(self, fw_exists: bool, ini_exists: bool):
        if not ini_exists:
            return self._add("INI file", "Brak INI - kliknij Generate INI", "FAIL", "INI nie istnieje", fixable=True)
        self._add("INI file", os.path.basename(self.ini_path), "PASS")
        try:
            fields = parse_ini(self.ini_path)
            raw = Path(self.ini_path).read_bytes()
        except OSError as e:
            return self._add("INI valid", f"INI read error: {e}", "FAIL")
        missing = [k for k in INI_REQUIRED if k not in fields]
        if missing:
            return self._add("INI valid", f"Brakujace pola: {', '.join(missing)}", "FAIL", "Regenerate INI", fixable=True)
        parts = parse_partitions(fields["PARTITIONS"])
        if not parts:
            return self._add("INI valid", "PARTITIONS jest puste lub zle sformatowane", "FAIL", "Regenerate INI", fixable=True)
        # INI_CRC_SUM: CRC32 tresci do 'INI_CRC_SUM=' wlacznie (CRLF psuje sume - git autocrlf!)
        body = raw[: raw.find(b"INI_CRC_SUM=") + len(b"INI_CRC_SUM=")]
        if b"\r" in body:
            self._add("INI CRC", "INI ma konce linii CRLF", "FAIL", "Zregeneruj INI (zapis z LF)", fixable=True)
        elif str(crc32(body)) != fields["INI_CRC_SUM"]:
            self._add("INI CRC", f"INI_CRC_SUM={fields['INI_CRC_SUM']} != {crc32(body)}", "FAIL", "Zregeneruj INI", fixable=True)
        else:
            self._add("INI CRC", "INI_CRC_SUM zgodny", "PASS")
        if not fw_exists:
            return
        real = os.path.basename(self.firmware_path)
        if fields.get("IMAGE_NAME") != real:
            self._add("INI valid", f"IMAGE_NAME='{fields.get('IMAGE_NAME')}' != '{real}'", "WARN",
                      "Router moze odrzucic - zregeneruj INI", blocking=False)
        else:
            self._add("INI valid", f"Wszystkie pola OK ({len(parts)} partycji)", "PASS")
        size, crc = process_firmware_file(self.firmware_path)
        if fields.get("IMAGE_SIZE") != str(size):
            self._add("Firmware size", f"INI={fields.get('IMAGE_SIZE')} != plik={size}", "FAIL", "Zregeneruj INI", fixable=True)
        if fields.get("FIRMWARE_CRC_SUM") == str(crc):
            self._add("Firmware CRC32", f"INI={crc} == plik", "PASS")
        else:
            self._add("Firmware CRC32", f"INI={fields.get('FIRMWARE_CRC_SUM')} != plik={crc} (regenerate INI!)", "FAIL", fixable=True)

    def _adapter(self, a):
        if not self.pc_ip:
            return self._add("Karta sieciowa", "Brak wybranej karty", "FAIL", "Wybierz adapter")
        if not a:
            return self._add("Karta sieciowa", f"IP {self.pc_ip} NIE istnieje na zadnej karcie!", "FAIL",
                             "Ustaw IP w Windows lub uzyj przycisku ustawienia IP")
        self._add("Karta sieciowa", f"{a.name} ({a.ip})", "PASS")
        if a.is_wifi:
            self._add("Typ karty (NIE WiFi)", f"WYBRANA WiFi: {a.name}", "FAIL",
                      "Multicast przez WiFi nie dojdzie do routera. Uzyj Ethernet!")
        elif a.is_virtual:
            self._add("Typ karty (NIE WiFi)", f"Karta WIRTUALNA: {a.name}", "WARN", "Upewnij sie, ze to dobra karta", blocking=False)
        else:
            self._add("Typ karty (NIE WiFi)", f"Wired Ethernet: {a.name}", "PASS")
        if a.status == "Up":
            self._add("Link UP", f"Status={a.status}, speed={a.link_speed}", "PASS")
        elif a.status == "Disconnected":
            self._add("Link UP", "Kabel odpiety", "FAIL", "Podlacz kabel Ethernet do routera")
        else:
            self._add("Link UP", f"Status={a.status}", "WARN", blocking=False)

    def _subnet(self):
        if not self.pc_ip:
            return
        try:
            net = ipaddress.ip_network(f"{self.model.post_flash_ip}/{self.model.subnet_prefix}", strict=False)
            if ipaddress.ip_address(self.pc_ip) in net:
                self._add("PC IP w subnet routera", f"{self.pc_ip} in {net}", "PASS")
            else:
                self._add("PC IP w subnet routera", f"{self.pc_ip} NIE jest w {net} (adres po flashu {self.model.post_flash_ip})",
                          "WARN", f"Zalecane: {self.model.pc_ip}", blocking=False, fixable=True)
        except ValueError as e:
            self._add("PC IP w subnet routera", f"Subnet check error: {e}", "WARN", blocking=False)

    def _router_silent(self):
        ip = self.model.router_ip
        if router_is_alive(ip, timeout_ms=300):
            self._add("Router NIE odpowiada (powinien byc cegla)", f"{ip} ODPOWIADA na ping!", "FAIL",
                      "Router dziala normalnie albo to inne urzadzenie pod tym adresem. "
                      "Cegla w trybie upgrade nie odpowiada na ping.")
        else:
            self._add("Router NIE odpowiada (powinien byc cegla)", f"{ip} nie odpowiada (OK)", "PASS")

    def _signing(self):
        m = self.model
        if m.signed_only:
            self._add("Podpis firmware", f"{m.name} przyjmuje tylko obrazy podpisane przez Huawei", "WARN",
                      "Uzyj oficjalnego/podpisanego obrazu (np. *_main_debug.bin z procedury w notes modelu). "
                      "Wlasne/zmodyfikowane obrazy zostana odrzucone.", blocking=False)
        else:
            self._add("Podpis firmware", f"{m.name}: brak informacji o wymuszaniu podpisu", "PASS")
