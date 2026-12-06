"""Presety modeli. `verified=True` tylko tam, gdzie procedura pochodzi z przeczytanego zrodla (patrz `sources`)."""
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
    router_ip: str                       # normalny adres LAN routera (do testu "czy zyje")
    pc_ip: str                           # zalecany IP PC
    post_flash_ip: str = "192.168.1.1"   # adres po flashu debug-fw (telnet)
    upgrade_trigger: str = ""            # jak wejsc w tryb upgrade
    interval_ms: int = DEFAULT_INTERVAL_MS
    partitions: str = PARTITIONS_NORMAL
    package_id: str = DEFAULT_PACKAGE_ID
    product_id: str = DEFAULT_PRODUCT_ID
    subnet_prefix: int = 24
    signed_only: bool = False            # router przyjmuje tylko obrazy podpisane przez Huawei
    verified: bool = False
    sources: Tuple[str, ...] = ()
    notes: str = ""

    # zgodnosc ze starym API
    @property
    def default_partitions(self) -> str:
        return self.partitions

    @property
    def secure_boot(self) -> bool:
        return self.signed_only


_WS = dict(soc="HiSilicon Hi5651T", router_ip="192.168.3.1", pc_ip="192.168.1.5",
           partitions=PARTITIONS_FORCE_CFE, signed_only=True, verified=True, sources=(SRC_OPENWRT,),
           upgrade_trigger="Wylacz zasilanie i WAN. Wcisnij AI Life (H), podlacz zasilanie i trzymaj H DOKLADNIE 2 s.")
_LTE = dict(soc="HiSilicon Balong (LTE)", router_ip="192.168.8.1", pc_ip="192.168.8.100",
            package_id="mbb-CPE", product_id="mbb-CPE")
_DSL = dict(router_ip="192.168.1.1", pc_ip="192.168.1.5", package_id="dsl-IAD", product_id="dsl-IAD")

MODELS: Dict[str, ModelPreset] = {m.name: m for m in (
    ModelPreset(name="WS7200 / AX3 Pro", **_WS,
                notes="Tylko WS7200-20 (global, HiSilicon). Wgrywaj obraz PODPISANY przez Huawei, np. "
                      "WS7200-20_10.0.5.26_main_debug.bin - niepodpisany router odrzuci. Po zielonej diodzie: "
                      "odlacz/podlacz zasilanie (dioda pomaranczowo-czerwona = OK), PC 192.168.1.5, "
                      "telnet 192.168.1.1 -> 'diag restore default'. WS7206 = wersja Qualcomm (inny SoC) - nie obslugiwana. "
                      "Czerwona CIAGLA dioda = pakiety ida w prozni (zly adapter/tryb). Wolne mruganie = zapis, nie odlaczac!"),
    ModelPreset(name="WS7100 / AX3 (Global)", **{**_WS, "soc": "HiSilicon Hi5651 (wariant niepotwierdzony)"},
                notes="Ten sam wpis forum obejmuje 'WS7[1,2]00-20' (obraz WS7x00-20_10.0.5.26_main_debug.bin); "
                      "zachowanie WS7100 nie zostalo osobno potwierdzone przez autora."),
    ModelPreset(name="Honor Router 3 / XD-20", **{**_WS, "soc": "HiSilicon (niepotwierdzony)", "verified": False, "sources": ()},
                notes="Brak zrodla procedury - uzywane ustawienia jak dla WS7x00, nie sprawdzone."),
    ModelPreset(name="E5186 (LTE Cat.6)", **_LTE, verified=True, sources=(SRC_BLACKTUBI,), interval_ms=5,
                upgrade_trigger="Zasilanie OFF, kabel do LAN1. Trzymaj WiFi+WPS, wlacz zasilanie, pusc WiFi gdy dioda WiFi mrugnie "
                                "raz (okno ok. 0,85-1,89 s), WPS ok. 1 s pozniej.",
                notes="6-7 przejsc, potem czekaj >=5 min do zielonej diody MODE. Gdy podstawowa metoda nie dziala: najpierw "
                      "firmware 21.281.99.80.00, potem MUT z 'force upgrade' i docelowy obraz."),
    ModelPreset(name="B315 (LTE)", **_LTE, upgrade_trigger="Reset+WPS ok. 10 s od startu (niezweryfikowane)", notes="Brak zrodla procedury."),
    ModelPreset(name="B525 (LTE)", **_LTE, upgrade_trigger="Reset+WPS ok. 10 s od startu (niezweryfikowane)", notes="Brak zrodla procedury."),
    ModelPreset(name="B535 (LTE)", **_LTE, upgrade_trigger="Reset+WPS ok. 10 s od startu",
                notes="Wg watku forum (niezweryfikowane): PC 192.168.8.100/24; zmiana wersji C wymaga klucza - niezgodny firmware = brick."),
    ModelPreset(name="HG630V2 (DSL)", soc="Broadcom", **_DSL, upgrade_trigger="Reset 30 s + zasilanie (niezweryfikowane)",
                notes="Wymaga paczki 'multicast_restore_default_pack.bin'."),
    ModelPreset(name="HG633 (DSL)", soc="Lantiq", **_DSL, upgrade_trigger="Reset + zasilanie (niezweryfikowane)",
                notes="Znane procedury UART."),
    ModelPreset(name="HG659 (DSL)", soc="HiSilicon", **_DSL, upgrade_trigger="Reset + zasilanie (niezweryfikowane)"),
    ModelPreset(name="Custom (manual config)", soc="Unknown", router_ip="192.168.1.1", pc_ip="192.168.1.5",
                upgrade_trigger="manual", package_id="", product_id="", partitions="",
                notes="Wpisz wszystko recznie z INI swojego firmware."),
)}
DEFAULT_MODEL = "WS7200 / AX3 Pro"
