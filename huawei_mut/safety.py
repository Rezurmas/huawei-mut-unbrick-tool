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
            self._add("Administrator", "Running as Administrator", "PASS", "OK")
        else:
            self._add("Administrator", "Needed to bind port 13456 and change adapter IP", "FAIL",
                      "Restart as Administrator", fixable=True, fix_action=relaunch_as_admin)
        if sys.version_info < (3, 8):
            self._add("Python version", "Python 3.8 or newer required", "FAIL", f"Masz {sys.version}")

    def _firmware(self, exists: bool):
        if not self.firmware_path:
            return self._add("Firmware file", "Firmware image", "FAIL", "No file selected")
        if not exists:
            return self._add("Firmware file", "", "FAIL", f"File not found: {self.firmware_path}")
        size = os.path.getsize(self.firmware_path)
        if size < 1024 * 1024:
            self._add("Firmware file", "", "WARN", f"Only {size} bytes - probably damaged", blocking=False)
        else:
            self._add("Firmware file", f"{size:,} bytes", "PASS")
        ok, magic = check_firmware_magic(self.firmware_path)
        if ok:
            self._add("Firmware magic", "Huawei magic 0x1AF00F1A at offset 0x4", "PASS")
        else:
            self._add("Firmware magic", "Magic does not match - not a Huawei image?", "WARN",
                      f"Magic={magic.hex()} (expected 1af00f1a)", blocking=False)

    def _ini(self, fw_exists: bool, ini_exists: bool):
        if not ini_exists:
            return self._add("INI file", "Missing - click Generate INI", "FAIL", "INI does not exist", fixable=True)
        self._add("INI file", os.path.basename(self.ini_path), "PASS")
        try:
            fields = parse_ini(self.ini_path)
            raw = Path(self.ini_path).read_bytes()
        except OSError as e:
            return self._add("INI valid", f"INI read error: {e}", "FAIL")
        missing = [k for k in INI_REQUIRED if k not in fields]
        if missing:
            return self._add("INI valid", f"Missing fields: {', '.join(missing)}", "FAIL", "Regenerate INI", fixable=True)
        parts = parse_partitions(fields["PARTITIONS"])
        if not parts:
            return self._add("INI valid", "PARTITIONS is empty or malformed", "FAIL", "Regenerate INI", fixable=True)
        # INI_CRC_SUM: CRC32 tresci do 'INI_CRC_SUM=' wlacznie (CRLF psuje sume - git autocrlf!)
        body = raw[: raw.find(b"INI_CRC_SUM=") + len(b"INI_CRC_SUM=")]
        if b"\r" in body:
            self._add("INI CRC", "INI has CRLF line endings", "FAIL", "Regenerate the INI (LF endings)", fixable=True)
        elif str(crc32(body)) != fields["INI_CRC_SUM"]:
            self._add("INI CRC", f"INI_CRC_SUM={fields['INI_CRC_SUM']} != {crc32(body)}", "FAIL", "Regenerate the INI", fixable=True)
        else:
            self._add("INI CRC", "INI_CRC_SUM matches", "PASS")
        if not fw_exists:
            return
        real = os.path.basename(self.firmware_path)
        if fields.get("IMAGE_NAME") != real:
            self._add("INI valid", f"IMAGE_NAME='{fields.get('IMAGE_NAME')}' != '{real}'", "WARN",
                      "Router may reject it - regenerate the INI", blocking=False)
        else:
            self._add("INI valid", f"All fields OK ({len(parts)} partitions)", "PASS")
        size, crc = process_firmware_file(self.firmware_path)
        if fields.get("IMAGE_SIZE") != str(size):
            self._add("Firmware size", f"INI={fields.get('IMAGE_SIZE')} but file is {size}", "FAIL", "Regenerate the INI", fixable=True)
        if fields.get("FIRMWARE_CRC_SUM") == str(crc):
            self._add("Firmware CRC32", f"INI={crc} matches file", "PASS")
        else:
            self._add("Firmware CRC32", f"INI={fields.get('FIRMWARE_CRC_SUM')} but file is {crc} (regenerate INI)", "FAIL", fixable=True)

    def _adapter(self, a):
        if not self.pc_ip:
            return self._add("Network adapter", "No adapter selected", "FAIL", "Select an adapter")
        if not a:
            return self._add("Network adapter", f"IP {self.pc_ip} is not assigned to any adapter", "FAIL",
                             "Set the IP in Windows or use Set static IP")
        self._add("Network adapter", f"{a.name} ({a.ip})", "PASS")
        if a.is_wifi:
            self._add("Adapter type", f"Wi-Fi adapter selected: {a.name}", "FAIL",
                      "Multicast over Wi-Fi will not reach the router. Use Ethernet.")
        elif a.is_virtual:
            self._add("Adapter type", f"Virtual adapter: {a.name}", "WARN", "Make sure this is the right adapter", blocking=False)
        else:
            self._add("Adapter type", f"Wired: {a.name}", "PASS")
        if a.status == "Up":
            self._add("Link UP", f"Status={a.status}, speed={a.link_speed}", "PASS")
        elif a.status == "Disconnected":
            self._add("Link UP", "Cable unplugged", "FAIL", "Connect an Ethernet cable to the router")
        else:
            self._add("Link UP", f"Status={a.status}", "WARN", blocking=False)

    def _subnet(self):
        if not self.pc_ip:
            return
        try:
            net = ipaddress.ip_network(f"{self.model.post_flash_ip}/{self.model.subnet_prefix}", strict=False)
            if ipaddress.ip_address(self.pc_ip) in net:
                self._add("PC IP subnet", f"{self.pc_ip} in {net}", "PASS")
            else:
                self._add("PC IP subnet", f"{self.pc_ip} is not in {net} (router address after flash: {self.model.post_flash_ip})",
                          "WARN", f"Recommended: {self.model.pc_ip}", blocking=False, fixable=True)
        except ValueError as e:
            self._add("PC IP subnet", f"Subnet check error: {e}", "WARN", blocking=False)

    def _router_silent(self):
        ip = self.model.router_ip
        if router_is_alive(ip, timeout_ms=300):
            self._add("Router silent", f"{ip} answers ping", "FAIL",
                      "Router works normally, or another device owns this address. "
                      "A bricked router in upgrade mode does not answer ping.")
        else:
            self._add("Router silent", f"{ip} does not answer (expected)", "PASS")

    def _signing(self):
        m = self.model
        if m.signed_only:
            self._add("Image signature", f"{m.name} accepts only Huawei-signed images", "WARN",
                      "Use an official signed image (for example *_main_debug.bin, see model notes). "
                      "Modified images are rejected.", blocking=False)
        else:
            self._add("Image signature", f"{m.name}: no information about signature enforcement", "PASS")
