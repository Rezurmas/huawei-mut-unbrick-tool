"""Windows: karty sieciowe, ping, uprawnienia admina, zarzadzanie IP/DHCP (PowerShell)."""
import ctypes
import datetime
import json
import logging
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from .constants import (ADAPTER_CACHE_SEC, ADAPTERS_TO_DISABLE, DEFAULT_ROUTER_IP_AFTER_FLASH,
                        ROUTER_PING_CACHE_SEC, STATE_DIR)

LOG = logging.getLogger("unbrick_tool")
_NOWINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_WIFI = ("wireless", "wi-fi", "wifi", "bezprzewod", "802.11", "wlan")
_VIRTUAL = ("vmware", "hyper-v", "virtualbox", "vethernet", "tap", "tailscale", "wireguard", "openvpn",
            "pseudo", "bluetooth", "loopback", "wan miniport", "vpn")


def ps(script: str, timeout: int = 15) -> subprocess.CompletedProcess:
    """Uruchom PowerShell bez okna konsoli, wyjscie w UTF-8."""
    script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, creationflags=_NOWINDOW)


def q(name: str) -> str:
    """Nazwa karty do pojedynczych apostrofow PowerShell (apostrof -> podwojony)."""
    return "'" + name.replace("'", "''") + "'"


@dataclass
class NetworkAdapter:
    name: str
    ip: str
    is_wifi: bool = False
    is_virtual: bool = False
    is_loopback: bool = False
    status: str = "Unknown"
    link_speed: str = ""
    mac: str = ""

    def __str__(self):
        return f"{self.ip:18s} {self.name}"


def _classify(name: str, ip: str, **kw) -> NetworkAdapter:
    n = name.lower()
    return NetworkAdapter(name=name, ip=ip, is_wifi=any(w in n for w in _WIFI),
                          is_virtual=any(w in n for w in _VIRTUAL), is_loopback=ip.startswith("127."), **kw)


_LIST_PS = (
    "$ad=@{}; Get-NetAdapter -IncludeHidden -EA SilentlyContinue | ForEach-Object { $ad[$_.Name]=$_ }; "
    "Get-NetIPAddress -AddressFamily IPv4 -EA SilentlyContinue | ForEach-Object { $a=$ad[$_.InterfaceAlias]; "
    "[PSCustomObject]@{Name=$_.InterfaceAlias; Ip=$_.IPAddress; Status=\"$($a.Status)\"; "
    "Speed=\"$($a.LinkSpeed)\"; Mac=\"$($a.MacAddress)\"; Desc=\"$($a.InterfaceDescription)\"} } | ConvertTo-Json"
)
_cache: Tuple[float, List[NetworkAdapter]] = (0.0, [])


def _list_via_powershell() -> List[NetworkAdapter]:
    r = ps(_LIST_PS)
    if r.returncode or not r.stdout.strip():
        return []
    data = json.loads(r.stdout)
    data = [data] if isinstance(data, dict) else data
    out = []
    for d in data:
        ip = d.get("Ip") or ""
        if ip and not ip.startswith("169.254."):
            a = _classify(d["Name"] + " " + d.get("Desc", ""), ip)   # opis pomaga wykryc wirtualne/WiFi
            a.name, a.status, a.link_speed, a.mac = d["Name"], d.get("Status") or "Unknown", d.get("Speed", ""), d.get("Mac", "")
            out.append(a)
    return out


def _list_via_ipconfig() -> List[NetworkAdapter]:
    r = subprocess.run(["ipconfig", "/all"], capture_output=True, text=True, encoding="oem", errors="replace",
                       timeout=10, creationflags=_NOWINDOW)
    out, name, mac = [], None, ""
    for line in r.stdout.splitlines():
        if line and not line[0].isspace() and line.rstrip().endswith(":"):
            name, mac = line.strip().rstrip(":"), ""
        elif ("Physical Address" in line or "Adres fizyczny" in line) and ":" in line:
            mac = line.split(":", 1)[1].strip().replace("-", ":").upper()
        elif "IPv4" in line and ":" in line and name:
            ip = line.split(":", 1)[1].replace("(Preferred)", "").replace("(Preferowane)", "").strip()
            if ip and not ip.startswith("169.254."):
                out.append(_classify(name, ip, mac=mac))
    return out


def list_network_adapters(use_cache: bool = True) -> List[NetworkAdapter]:
    """Karty z IPv4. Jedno wywolanie PowerShell (niezalezne od jezyka Windows), ipconfig jako zapas, wynik w cache."""
    global _cache
    if use_cache and time.time() - _cache[0] < ADAPTER_CACHE_SEC:
        return list(_cache[1])
    adapters: List[NetworkAdapter] = []
    for fn in (_list_via_powershell, _list_via_ipconfig):
        try:
            adapters = fn()
        except Exception as e:                       # noqa: BLE001 - kazdy blad = sprobuj nastepnej metody
            LOG.debug("%s failed: %s", fn.__name__, e)
        if adapters:
            break
    if not adapters:
        try:
            adapters = [NetworkAdapter("host", ip, status="Up") for ip in socket.gethostbyname_ex(socket.gethostname())[2]
                        if not ip.startswith(("127.", "169.254."))]
        except OSError:
            pass
    _cache = (time.time(), adapters)
    return list(adapters)


def invalidate_adapter_cache() -> None:
    global _cache
    _cache = (0.0, [])


def adapter_for_ip(ip: str) -> Optional[NetworkAdapter]:
    return next((a for a in list_network_adapters() if a.ip == ip), None)


def auto_detect_pc_ip(prefer_subnet: str = "192.168.1.") -> Optional[str]:
    """Najlepsza karta przewodowa: preferowana podsiec > 192.168.x.x > cokolwiek (nigdy WiFi/wirtualna)."""
    wired = [a for a in list_network_adapters() if not (a.is_wifi or a.is_virtual or a.is_loopback)]
    for ok in (lambda a: a.ip.startswith(prefer_subnet), lambda a: a.ip.startswith("192.168."), lambda a: True):
        for a in wired:
            if ok(a):
                return a.ip
    return None


_PING: Dict[str, Tuple[float, bool]] = {}


def router_is_alive(ip: str = "192.168.1.1", timeout_ms: int = 1000, use_cache: bool = True) -> bool:
    if use_cache and ip in _PING and time.time() - _PING[ip][0] < ROUTER_PING_CACHE_SEC:
        return _PING[ip][1]
    try:
        r = subprocess.run(["ping", "-n", "1", "-w", str(timeout_ms), ip], capture_output=True, text=True,
                           timeout=timeout_ms / 1000 + 2, creationflags=_NOWINDOW)
        alive = r.returncode == 0 and "ttl=" in r.stdout.lower()
    except (OSError, subprocess.SubprocessError):
        alive = False
    _PING[ip] = (time.time(), alive)
    return alive


def router_ping_async(ip: str, callback: Callable[[bool], None]) -> None:
    def work():
        try:
            callback(router_is_alive(ip, use_cache=False))
        except Exception:                            # noqa: BLE001 - callback GUI nie moze zabic watku
            pass
    threading.Thread(target=work, daemon=True).start()


def is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except (AttributeError, OSError):
        return False


def relaunch_as_admin() -> bool:
    """Uruchom ponownie z UAC (argumenty poprawnie cytowane). False = juz admin albo blad."""
    if is_admin():
        return False
    frozen = getattr(sys, "frozen", False)
    args = sys.argv[1:] if frozen else ["-m", "huawei_mut"] + sys.argv[1:]
    try:
        ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, subprocess.list2cmdline(args), None, 1)
        return True
    except (AttributeError, OSError) as e:
        LOG.error("UAC relaunch failed: %s", e)
        return False


class NetworkManager:
    """Kopia stanu sieci, stale IP, DHCP, wylaczanie innych kart, firewall. Stan w %LOCALAPPDATA%."""

    BACKUP_FILE = STATE_DIR / "network_backup.json"
    DISABLED_FILE = STATE_DIR / "disabled_adapters.json"

    def __init__(self):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self.backed_up = False
        self.disabled_adapters: List[str] = self._load(self.DISABLED_FILE, [])

    @staticmethod
    def _load(path, default):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def _run(self, script: str, timeout: int = 10) -> Optional[subprocess.CompletedProcess]:
        try:
            return ps(script, timeout)
        except (OSError, subprocess.SubprocessError) as e:
            LOG.error("PowerShell: %s", e)
            return None

    def backup_state(self, force: bool = False) -> dict:
        """Zapisz konfiguracje kart (IP, brama, DHCP, DNS). Istniejacej kopii nie nadpisuje (chroni oryginal)."""
        if self.BACKUP_FILE.exists() and not force:
            saved = self._load(self.BACKUP_FILE, None)
            if saved:
                LOG.info("Kopia sieci juz istnieje: %s", self.BACKUP_FILE)
                return saved
        state = {"timestamp": datetime.datetime.now().isoformat(), "adapters": []}
        r = self._run(
            "Get-NetAdapter | ForEach-Object { $n=$_.Name; $c=Get-NetIPConfiguration -InterfaceAlias $n -EA SilentlyContinue; "
            "$ip=$c.IPv4Address | Select -First 1; "
            "$d=(Get-NetIPInterface -InterfaceAlias $n -AddressFamily IPv4 -EA SilentlyContinue).Dhcp; "
            "$dns=(Get-DnsClientServerAddress -InterfaceAlias $n -AddressFamily IPv4 -EA SilentlyContinue).ServerAddresses; "
            "[PSCustomObject]@{Name=$n; Status=\"$($_.Status)\"; IPv4=$ip.IPAddress; Prefix=$ip.PrefixLength; "
            "Gateway=($c.IPv4DefaultGateway | Select -First 1).NextHop; Dhcp=\"$d\"; Dns=$dns} } | ConvertTo-Json -Depth 5", 20)
        if r and r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            state["adapters"] = [data] if isinstance(data, dict) else data
        self.BACKUP_FILE.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
        self.backed_up = True
        LOG.info("Kopia sieci: %s", self.BACKUP_FILE)
        return state

    def set_static_ip(self, interface: str, ip: str, prefix: int = 24) -> bool:
        a = q(interface)
        r = self._run(f"Set-NetIPInterface -InterfaceAlias {a} -Dhcp Disabled -EA Stop; "
                      f"Get-NetIPAddress -InterfaceAlias {a} -AddressFamily IPv4 -EA SilentlyContinue | "
                      f"Remove-NetIPAddress -Confirm:$false -EA SilentlyContinue; "
                      f"New-NetIPAddress -InterfaceAlias {a} -IPAddress '{ip}' -PrefixLength {int(prefix)} -EA Stop")
        ok = bool(r and r.returncode == 0)
        (LOG.info if ok else LOG.error)("Static IP %s/%s on %s %s", ip, prefix, interface, "ustawiony" if ok else (r.stderr if r else ""))
        invalidate_adapter_cache()
        return ok

    def restore_dhcp(self, interface: str) -> bool:
        a = q(interface)
        r = self._run(f"Get-NetIPAddress -InterfaceAlias {a} -AddressFamily IPv4 -EA SilentlyContinue | "
                      f"Remove-NetIPAddress -Confirm:$false -EA SilentlyContinue; "
                      f"Set-NetIPInterface -InterfaceAlias {a} -Dhcp Enabled -EA SilentlyContinue; "
                      f"Set-DnsClientServerAddress -InterfaceAlias {a} -ResetServerAddresses -EA SilentlyContinue")
        invalidate_adapter_cache()
        LOG.info("DHCP przywrocony na %s", interface)
        return r is not None

    def restore_from_backup(self, interface: str) -> bool:
        """Przywroc to, co bylo przed flashem: stale IP z kopii, a gdy karta miala DHCP - DHCP."""
        saved = next((a for a in self._load(self.BACKUP_FILE, {}).get("adapters", []) if a.get("Name") == interface), None)
        if saved and str(saved.get("Dhcp")).lower() in ("disabled", "0") and saved.get("IPv4"):
            ok = self.set_static_ip(interface, saved["IPv4"], int(saved.get("Prefix") or 24))
            if ok and saved.get("Gateway"):
                self._run(f"New-NetRoute -InterfaceAlias {q(interface)} -DestinationPrefix 0.0.0.0/0 "
                          f"-NextHop '{saved['Gateway']}' -EA SilentlyContinue | Out-Null")
            return ok
        return self.restore_dhcp(interface)

    def add_firewall_rules(self) -> bool:
        rule = ("if (-not (Get-NetFirewallRule -DisplayName 'HuaweiMUT-UDP13456-{d}' -EA SilentlyContinue)) {{ "
                "New-NetFirewallRule -DisplayName 'HuaweiMUT-UDP13456-{d}' -Direction {d}bound -Protocol UDP "
                "-LocalPort 13456 -Action Allow -Profile Any | Out-Null }}; ")
        r = self._run(rule.format(d="In") + rule.format(d="Out"))
        return bool(r and r.returncode == 0)

    def _toggle(self, names, enable: bool) -> List[str]:
        """Wlacz/wylacz karty o podanych nazwach; zwraca te, ktore faktycznie zmienily stan."""
        done, verb = [], ("Enable" if enable else "Disable")
        for name in names:
            a = q(name)
            cond = "-eq 'Disabled'" if enable else "-ne 'Disabled'"
            r = self._run(f"$a=Get-NetAdapter -Name {a} -EA SilentlyContinue; if ($a -and $a.Status {cond}) "
                          f"{{ {verb}-NetAdapter -Name {a} -Confirm:$false -EA Stop; 'changed' }}")
            if r and "changed" in r.stdout:
                done.append(name)
                LOG.info("%s adapter: %s", "Re-enabled" if enable else "Disabled", name)
        return done

    def disable_other_adapters(self, keep_alive: str) -> List[str]:
        """Wylacz Wi-Fi/VPN itp., by multicast szedl tylko przez Ethernet. Lista zapisana do przywrocenia."""
        disabled = self._toggle([n for n in ADAPTERS_TO_DISABLE if n != keep_alive], enable=False)
        self.disabled_adapters = sorted(set(self.disabled_adapters) | set(disabled))
        self.DISABLED_FILE.write_text(json.dumps(self.disabled_adapters), encoding="utf-8")
        return disabled

    def enable_disabled_adapters(self) -> int:
        n = len(self._toggle(self.disabled_adapters, enable=True))
        self.disabled_adapters = []
        self.DISABLED_FILE.unlink(missing_ok=True)
        return n

    def set_speed_duplex_100m_full(self, interface: str) -> bool:
        a = q(interface)
        r = self._run(f"$sp=Get-NetAdapterAdvancedProperty -Name {a} -EA SilentlyContinue | "
                      f"Where-Object {{ $_.DisplayName -match 'Speed.*Duplex|Predkosc' }} | Select -First 1; "
                      f"if ($sp) {{ $t=$sp.ValidDisplayValues | Where-Object {{ $_ -match '100\\s*Mbps.*Full|100.*Pelny' }} | Select -First 1; "
                      f"if ($t -and $sp.DisplayValue -ne $t) {{ Set-NetAdapterAdvancedProperty -Name {a} "
                      f"-DisplayName $sp.DisplayName -DisplayValue $t; 'set' }} }}")
        return bool(r and "set" in r.stdout)

    def open_telnet_window(self, router_ip: str = DEFAULT_ROUTER_IP_AFTER_FLASH) -> bool:
        """Okno cmd z telnetem; uzytkownik wpisuje 'diag restore default'."""
        try:
            subprocess.Popen(["cmd", "/k", f"title TELNET {router_ip} && telnet {router_ip}"],
                             creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            return True
        except OSError as e:
            LOG.error("Open telnet window: %s", e)
            return False

    def renew_dhcp(self) -> bool:
        try:
            subprocess.run(["ipconfig", "/renew"], capture_output=True, timeout=15, creationflags=_NOWINDOW)
            return True
        except (OSError, subprocess.SubprocessError):
            return False
