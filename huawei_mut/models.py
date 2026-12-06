"""Model presets. `verified=True` only where the procedure comes from a source that was actually read (see `sources`)."""
from dataclasses import dataclass
from typing import Dict, Tuple

from .constants import (DEFAULT_INTERVAL_MS, DEFAULT_PACKAGE_ID, DEFAULT_PRODUCT_ID,
                        PARTITIONS_FORCE_CFE, PARTITIONS_NORMAL)

SRC_OPENWRT = "forum.openwrt.org/t/support-for-huawei-ax3-pro/66551 post #262 (rah66, 2023-06)"
SRC_BLACKTUBI = "blacktubi.com/guide/huawei-e5186-firmware-update (2017)"


@dataclass(frozen=True)
class ModelPreset:
    name: str
    soc: str
    router_ip: str                       # normal LAN address of the router (used to test whether it is alive)
    pc_ip: str                           # recommended PC address
    post_flash_ip: str = "192.168.1.1"   # address after flashing the debug firmware (telnet)
    upgrade_trigger: str = ""            # how to enter upgrade mode
    interval_ms: int = DEFAULT_INTERVAL_MS
    partitions: str = PARTITIONS_NORMAL
    package_id: str = DEFAULT_PACKAGE_ID
    product_id: str = DEFAULT_PRODUCT_ID
    subnet_prefix: int = 24
    signed_only: bool = False            # router accepts only Huawei-signed images
    verified: bool = False
    sources: Tuple[str, ...] = ()
    notes: str = ""

    # backward-compatible names
    @property
    def default_partitions(self) -> str:
        return self.partitions

    @property
    def secure_boot(self) -> bool:
        return self.signed_only


_WS = dict(soc="HiSilicon Hi5651T", router_ip="192.168.3.1", pc_ip="192.168.1.5",
           partitions=PARTITIONS_FORCE_CFE, signed_only=True, verified=True, sources=(SRC_OPENWRT,),
           upgrade_trigger="Power off and unplug WAN. Hold AI Life (H), connect power, keep holding for exactly 2 s.")
_LTE = dict(soc="HiSilicon Balong (LTE)", router_ip="192.168.8.1", pc_ip="192.168.8.100",
            package_id="mbb-CPE", product_id="mbb-CPE")
_DSL = dict(router_ip="192.168.1.1", pc_ip="192.168.1.5", package_id="dsl-IAD", product_id="dsl-IAD")
_NOSRC = "No source for this procedure was found; values are unverified."

MODELS: Dict[str, ModelPreset] = {m.name: m for m in (
    ModelPreset(name="WS7200 / AX3 Pro", **_WS,
                notes="WS7200-20 (global, HiSilicon) only. Use an image SIGNED by Huawei, e.g. "
                      "WS7200-20_10.0.5.26_main_debug.bin; unsigned images are rejected. After the green LED: power cycle "
                      "(orange-red LED is normal), set the PC to 192.168.1.5, telnet 192.168.1.1 and run 'diag restore default'. "
                      "WS7206 is the Qualcomm variant (different SoC) and is not supported. Solid red LED: packets are not arriving "
                      "(wrong adapter or upgrade mode missed). Slow red blinking: flash is being written, do not power off."),
    ModelPreset(name="WS7100 / AX3 (Global)", **{**_WS, "soc": "HiSilicon Hi5651 (variant unconfirmed)"},
                notes="The same forum post covers 'WS7[1,2]00-20' (image WS7x00-20_10.0.5.26_main_debug.bin); "
                      "WS7100 was not confirmed separately by the author."),
    ModelPreset(name="Honor Router 3 / XD-20", **{**_WS, "soc": "HiSilicon (unconfirmed)", "verified": False, "sources": ()},
                notes="No source for this procedure. WS7x00 settings are used; not verified."),
    ModelPreset(name="E5186 (LTE Cat.6)", **_LTE, verified=True, sources=(SRC_BLACKTUBI,), interval_ms=5,
                upgrade_trigger="Power off, cable in LAN1. Hold WiFi+WPS, power on, release WiFi when the WiFi LED blinks once "
                                "(window about 0.85-1.89 s), WPS about 1 s later.",
                notes="6-7 passes, then wait at least 5 min for the green MODE LED. If the basic method fails: flash firmware "
                      "21.281.99.80.00 first, then MUT with 'force upgrade' and the target image."),
    ModelPreset(name="B315 (LTE)", **_LTE, upgrade_trigger="Reset+WPS for about 10 s after power on (unverified)", notes=_NOSRC),
    ModelPreset(name="B525 (LTE)", **_LTE, upgrade_trigger="Reset+WPS for about 10 s after power on (unverified)", notes=_NOSRC),
    ModelPreset(name="B535 (LTE)", **_LTE, upgrade_trigger="Reset+WPS for about 10 s after power on",
                notes="Per a forum thread (unverified): PC 192.168.8.100/24; changing the C-version needs matching signed "
                      "firmware, a mismatch bricks the device."),
    ModelPreset(name="HG630V2 (DSL)", soc="Broadcom", **_DSL, upgrade_trigger="Reset 30 s + power on (unverified)",
                notes="Needs the package 'multicast_restore_default_pack.bin'."),
    ModelPreset(name="HG633 (DSL)", soc="Lantiq", **_DSL, upgrade_trigger="Reset + power on (unverified)",
                notes="UART recovery procedures are known."),
    ModelPreset(name="HG659 (DSL)", soc="HiSilicon", **_DSL, upgrade_trigger="Reset + power on (unverified)", notes=_NOSRC),
    ModelPreset(name="Custom (manual config)", soc="Unknown", router_ip="192.168.1.1", pc_ip="192.168.1.5",
                upgrade_trigger="manual", package_id="", product_id="", partitions="",
                notes="Enter everything by hand from the INI of your firmware."),
)}
DEFAULT_MODEL = "WS7200 / AX3 Pro"
