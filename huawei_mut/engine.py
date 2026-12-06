"""Silnik wysylania MUT: watek, pakiety budowane raz, stala czestotliwosc, watchdog."""
import logging
import select
import socket
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

from .constants import (CHUNK_SIZE, DEFAULT_INTERVAL_MS, DEFAULT_PACKAGE_ID, DEFAULT_PRODUCT_ID, DEFAULT_TTL,
                        MAX_PASSES_DEFAULT, MULTICAST_IP, MULTICAST_PORT, OPCODE_DATA, OPCODE_INIT, OPCODE_LAST,
                        PACKET_SIZE, PARTITIONS_NORMAL, WATCHDOG_TIMEOUT_SEC)
from .protocol import build_init_payload, build_packet, parse_ini, parse_partitions, process_firmware_file

LOG = logging.getLogger("unbrick_tool")
MAX_PREBUILT_BYTES = 256 * 1024 * 1024      # powyzej tego pakiety buduje sie "w locie"
MAX_CONSECUTIVE_SEND_ERRORS = 20
# Python >= 3.11 ma na Windows zegar wysokiej rozdzielczosci (~1 ms); starszy spi w kwantach ~15 ms -> tylko spin.
_SLEEP_OK = sys.version_info >= (3, 11) or sys.platform != "win32"


@dataclass
class MutStats:
    passes_completed: int = 0
    packets_sent: int = 0
    bytes_sent: int = 0
    errors: int = 0
    start_time: float = 0
    last_packet_time: float = 0
    responses_received: List[Tuple[float, tuple, bytes]] = field(default_factory=list)


class MutEngine:
    def __init__(self, firmware_path: str, ini_path: str, pc_ip: str, dest_ip: str = MULTICAST_IP,
                 port: int = MULTICAST_PORT, interval_ms: float = DEFAULT_INTERVAL_MS, ttl: int = DEFAULT_TTL,
                 max_passes: int = MAX_PASSES_DEFAULT, use_multicast: bool = True, listen: bool = False,
                 progress_callback: Callable = None, log_callback: Callable = None,
                 watchdog_sec: float = WATCHDOG_TIMEOUT_SEC):
        self.firmware_path, self.ini_path, self.pc_ip = firmware_path, ini_path, pc_ip
        self.dest_ip, self.port, self.interval_ms, self.ttl = dest_ip, port, interval_ms, ttl
        self.max_passes, self.use_multicast, self.listen, self.watchdog_sec = max_passes, use_multicast, listen, watchdog_sec
        self.progress_callback = progress_callback or (lambda **kw: None)
        self.log_callback = log_callback or (lambda msg, level="INFO": None)

        ini = parse_ini(ini_path)
        self.package_id = ini.get("PACKAGE_ID", DEFAULT_PACKAGE_ID)
        self.product_id = ini.get("PRODUCT_ID", DEFAULT_PRODUCT_ID)
        self.partitions = parse_partitions(ini.get("PARTITIONS", PARTITIONS_NORMAL))
        self.file_size, self.firmware_crc = process_firmware_file(firmware_path)

        self.stats = MutStats()
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self._sock: Optional[socket.socket] = None
        self._packets: Optional[List[Tuple[bytes, str, int]]] = None   # (pakiet, etykieta, offset)

    # ---- pakiety ------------------------------------------------------------
    def _packet_stream(self):
        """INIT, potem DATA..., ostatni kawalek jako LAST. Kazdy: (pakiet, etykieta, offset)."""
        mk = lambda op, data, n: build_packet(op, data, n, self.file_size, self.firmware_crc,       # noqa: E731
                                              self.package_id, self.product_id)
        yield mk(OPCODE_INIT, build_init_payload(self.partitions), 0), "INIT", 0
        n, offset = 1, 0
        with open(self.firmware_path, "rb") as f:
            while offset < self.file_size:
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                last = offset + len(chunk) >= self.file_size
                yield mk(OPCODE_LAST if last else OPCODE_DATA, chunk, n), "LAST" if last else "DATA", offset
                n, offset = n + 1, offset + len(chunk)

    def prebuild(self) -> bool:
        """Zbuduj wszystkie pakiety raz (CRC liczone jedno przejscie, nie na kazdy pass). False = za duzy plik."""
        if self._packets is None and self.file_size * PACKET_SIZE // CHUNK_SIZE <= MAX_PREBUILT_BYTES:
            self._packets = list(self._packet_stream())
        return self._packets is not None

    # ---- gniazdo ------------------------------------------------------------
    def setup_socket(self) -> socket.socket:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            s.bind((self.pc_ip, self.port))
        except OSError as e:
            self.log_callback(f"Bind {self.pc_ip}:{self.port} failed: {e} - retry 0.0.0.0", "WARN")
            s.bind(("0.0.0.0", self.port))
        if self.use_multicast:
            iface = socket.inet_aton(self.pc_ip)
            for opt, val, what in ((socket.IP_ADD_MEMBERSHIP, socket.inet_aton(self.dest_ip) + iface, "IP_ADD_MEMBERSHIP"),
                                   (socket.IP_MULTICAST_LOOP, 1, "IP_MULTICAST_LOOP"),
                                   (socket.IP_MULTICAST_TTL, self.ttl, "IP_MULTICAST_TTL"),
                                   (socket.IP_MULTICAST_IF, iface, "IP_MULTICAST_IF")):
                try:
                    s.setsockopt(socket.IPPROTO_IP, opt, val)
                except OSError as e:
                    self.log_callback(f"{what} failed: {e}", "WARN")
        return s

    # ---- sterowanie ---------------------------------------------------------
    def start(self):
        if self.running:
            return
        self.running = True
        self.stats.start_time = time.time()
        self.thread = threading.Thread(target=self._send_loop, daemon=True)
        self.thread.start()

    def stop(self):
        self.running = False
        self._close()
        if self.thread and self.thread.is_alive() and self.thread is not threading.current_thread():
            self.thread.join(timeout=2.0)

    def _close(self):
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass

    def _sleep_until(self, deadline: float):
        """Czekaj do `deadline` (perf_counter): sleep do ~1.5 ms przed terminem, reszta aktywnie - stala czestotliwosc bez dryfu."""
        while True:
            left = deadline - time.perf_counter()
            if left <= 0 or not self.running:
                return
            if _SLEEP_OK and left > 0.0025:
                time.sleep(left - 0.0015)

    def _send_loop(self):
        try:
            self._sock = self.setup_socket()
            dest = (self.dest_ip, self.port)
            if self.listen:
                threading.Thread(target=self._listen_loop, args=(self._sock,), daemon=True).start()
            mode = "prebuilt" if self.prebuild() else "streaming"
            self.log_callback(f"Send loop start: {self.firmware_path} -> {dest}, interval={self.interval_ms}ms, "
                              f"TTL={self.ttl}, {mode}", "INFO")
            step = self.interval_ms / 1000.0
            nxt = time.perf_counter()
            while self.running:
                if self.max_passes and self.stats.passes_completed >= self.max_passes:
                    self.log_callback(f"Max passes ({self.max_passes}) reached, stopping", "INFO")
                    break
                if self.watchdog_sec and time.time() - self.stats.start_time > self.watchdog_sec:
                    self.log_callback(f"Watchdog: przekroczono {self.watchdog_sec / 60:.0f} min, zatrzymuje", "WARN")
                    break
                for packet, label, offset in (self._packets if self._packets is not None else self._packet_stream()):
                    if not self.running:
                        break
                    self._send_packet(self._sock, packet, dest, offset)
                    nxt += step
                    self._sleep_until(nxt)
                if not self.running:
                    break
                self.stats.passes_completed += 1
                self.progress_callback(pass_num=self.stats.passes_completed, packets=self.stats.packets_sent,
                                       bytes_sent=self.stats.bytes_sent)
                nxt += step * 2                                  # przerwa miedzy przejsciami
                self._sleep_until(nxt)
        except Exception as e:                                   # noqa: BLE001 - watek nie moze zniknac po cichu
            self.log_callback(f"Send loop exception: {e}", "ERROR")
            LOG.exception("Send loop crashed")
        finally:
            self.running = False
            self._close()

    def _send_packet(self, sock, packet: bytes, dest, offset: int):
        for attempt in range(MAX_CONSECUTIVE_SEND_ERRORS):
            try:
                sock.sendto(packet, dest)
                break
            except OSError as e:                                 # np. chwilowy brak linku - ponow zamiast przerywac flash
                self.stats.errors += 1
                if not self.running:
                    return
                if attempt == 0:
                    self.log_callback(f"sendto failed: {e} (ponawiam)", "WARN")
                time.sleep(0.25)
        else:
            self.log_callback("sendto: zbyt wiele bledow z rzedu, zatrzymuje", "ERROR")
            self.running = False
            return
        st = self.stats
        st.packets_sent += 1
        st.bytes_sent += len(packet)
        st.last_packet_time = time.time()
        if st.packets_sent % 100 == 0:
            self.progress_callback(pass_num=st.passes_completed, packets=st.packets_sent, bytes_sent=st.bytes_sent,
                                   offset=offset, total=self.file_size, pct=offset * 100.0 / max(self.file_size, 1))

    def _listen_loop(self, sock):
        """Odpowiedzi routera (select, zeby nie psuc sendto). Wlasne pakiety z loopbacku pomijane."""
        while self.running:
            try:
                if not select.select([sock], [], [], 0.5)[0]:
                    continue
                data, addr = sock.recvfrom(4096)
            except (OSError, ValueError):                        # gniazdo zamkniete w trakcie select
                break
            if addr[0] != self.pc_ip:
                self.stats.responses_received.append((time.time(), addr, data))
                self.log_callback(f"*** ROUTER RESPONSE *** {addr}: {len(data)}B {data[:32].hex()}", "INFO")
