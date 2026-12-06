"""Stale protokolu MUT i limity bezpieczenstwa."""
import os
from pathlib import Path

APP_VERSION = "1.2.0"
APP_NAME = "Huawei MUT Unbrick Tool"

# --- protokol ---------------------------------------------------------------
MULTICAST_IP = "224.0.0.119"
MULTICAST_PORT = 13456                 # 0x3490
PACKET_SIZE = 1086
HEADER_SIZE = 62
CHUNK_SIZE = 1024
# Oryginalny MUT: conf.dat INTERVAL_TIME=5ms; instrukcja z forum OpenWrt/4PDA: "wpisz 2 (lub 5)".
DEFAULT_INTERVAL_MS = 2
FALLBACK_INTERVAL_MS = 5
# TTL 1 = standardowy zasieg link-local dla multicastu. TTL 0 oznacza "tylko ten host" i na kabel
# nic nie wychodzi (nie zweryfikowane na sprzecie - dlatego --ttl nadal mozna zmienic).
DEFAULT_TTL = 1

OPCODE_DATA, OPCODE_LAST, OPCODE_INIT = 1, 2, 4
CTRL = {op: (op << 29) | 0x400 for op in (OPCODE_DATA, OPCODE_LAST, OPCODE_INIT)}
HUAWEI_MAGIC = b"\x1a\xf0\x0f\x1a"      # offset 0x4 w firmware Huawei

# --- INI --------------------------------------------------------------------
DEFAULT_PACKAGE_ID = DEFAULT_PRODUCT_ID = "fnt-HGW"
DEFAULT_FIRMWARE_VERSION = DEFAULT_PCB_VERSION = "0"
PARTITIONS_NORMAL = "CFE,0x00000000-0x0000FFFF,uncover|kernelfs,0x00010000-0x003FFFFF,cover"
PARTITIONS_FORCE_CFE = "CFE,0x00000000-0x0000FFFF,cover|kernelfs,0x00010000-0x003FFFFF,cover"
INI_REQUIRED = ("IMAGE_NAME", "IMAGE_SIZE", "FIRMWARE_CRC_SUM", "INI_CRC_SUM", "PARTITIONS")

# --- bezpieczenstwo ---------------------------------------------------------
MAX_PASSES_DEFAULT = 30                 # przy 5 ms jedno przejscie ~3 min
WATCHDOG_TIMEOUT_SEC = 60 * 60
LINK_CHECK_INTERVAL = 5
ROUTER_PING_CACHE_SEC = 3
ADAPTER_CACHE_SEC = 3
DEFAULT_ROUTER_IP_AFTER_FLASH = "192.168.1.1"
ADAPTERS_TO_DISABLE = ("Wi-Fi", "Tailscale", "Bluetooth Network Connection",
                       "WireGuard", "OpenVPN TAP-Windows6", "OpenVPN Wintun")

# stan (backupy sieci) poza katalogiem roboczym - nie zalezy od cwd ani UAC
STATE_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "huawei-mut-unbrick"
