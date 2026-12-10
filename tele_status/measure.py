import concurrent.futures
import functools
import http.client
import os
import re
import socket
import ssl
import subprocess
import threading
import time
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import NamedTuple
from urllib.parse import urlsplit

from .limits import (BURST_WINDOW_SECONDS, LINE_SPEED_STREAMS, PAGE_MAX_BYTES, PAGE_TIMEOUT_SECONDS, PING_COUNT,
                     PING_HOSTS, SAMPLE_SECONDS, SITE_TURN_SECONDS, STREAM_TIMEOUT_SECONDS, TRANSFER_SECONDS,
                     UPLOAD_BLOCK_BYTES, UPLOAD_REQUEST_BYTES, UPLOAD_URL, USER_AGENT, VERSION, WARMUP_SECONDS)
from .targets import TARGETS


@dataclass
class Timings:
    dns_ms: float | None = None
    connect_ms: float | None = None
    tls_ms: float | None = None


@dataclass
class Transfer:
    bytes: int = 0
    seconds: float = 0
    mbps: float | None = None
    burst_mbps: float | None = None
    error: str | None = None


@dataclass
class Check:
    target: str
    ok: bool = False
    status: int | None = None
    error: str | None = None
    timings: Timings = field(default_factory=Timings)
    ttfb_ms: float | None = None
    response_ms: float | None = None
    total_ms: float | None = None
    download: Transfer | None = None

    def payload(self):
        fields = asdict(self)
        return fields.pop("timings") | fields


@dataclass
class Ping:
    host: str
    sent: int = 0
    received: int = 0
    avg_ms: float | None = None
    error: str | None = None


@dataclass
class Network:
    colo: str | None = None
    country: str | None = None


@dataclass
class TimedConnection:
    connection: http.client.HTTPSConnection
    path: str
    timings: Timings
    started: float


class HttpStatusError(Exception):
    pass


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def milliseconds_since(start):
    return round((time.monotonic() - start) * 1000, 1)


def describe_error(error):
    if isinstance(error, (socket.timeout, TimeoutError)):
        return "timed out"
    if isinstance(error, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(error, ConnectionRefusedError):
        return "connection refused"
    if isinstance(error, ConnectionResetError):
        return "connection reset"
    if isinstance(error, ssl.SSLError):
        return "TLS failed"
    if isinstance(error, HttpStatusError):
        return str(error)
    return f"{type(error).__name__}: {error}"[:120]


@functools.cache
def tls_context(verify_tls):
    context = ssl.create_default_context()
    if not verify_tls:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


def open_https(url, verify_tls, timeout):
    parts = urlsplit(url)
    host, port = parts.hostname, parts.port or 443
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    context = tls_context(verify_tls)
    connection = http.client.HTTPSConnection(host, port, timeout=timeout, context=context)
    timings = Timings()
    started = time.monotonic()
    address = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)[0][4]
    timings.dns_ms = milliseconds_since(started)
    phase_start = time.monotonic()
    raw_socket = socket.create_connection(address, timeout=timeout)
    timings.connect_ms = milliseconds_since(phase_start)
    raw_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    phase_start = time.monotonic()
    connection.sock = context.wrap_socket(raw_socket, server_hostname=host)
    timings.tls_ms = milliseconds_since(phase_start)
    return TimedConnection(connection, path, timings, started)


def check_page(target):
    check = Check(target.id)
    opened = None
    try:
        opened = open_https(target.page, target.verify_tls, PAGE_TIMEOUT_SECONDS)
        check.timings = opened.timings
        phase_start = time.monotonic()
        opened.connection.request("GET", opened.path, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
        response = opened.connection.getresponse()
        check.ttfb_ms = milliseconds_since(phase_start)
        timings = opened.timings
        check.response_ms = round(timings.dns_ms + timings.connect_ms + timings.tls_ms + check.ttfb_ms, 1)
        check.status = response.status
        received = 0
        while received < PAGE_MAX_BYTES:
            if time.monotonic() - opened.started > PAGE_TIMEOUT_SECONDS:
                raise TimeoutError(f"page did not finish within {PAGE_TIMEOUT_SECONDS} s")
            chunk = response.read1(16384)
            if not chunk:
                break
            received += len(chunk)
        check.total_ms = milliseconds_since(opened.started)
        check.ok = response.status < 500
    except Exception as error:
        check.error = describe_error(error)
    finally:
        if opened:
            opened.connection.close()
    return check


class Sample(NamedTuple):
    seconds: float
    bytes: int


class TransferProgress:
    def __init__(self):
        self.bytes = 0
        self.errors = []
        self.stopped = threading.Event()
        self.first_stream_settled = threading.Event()
        self._connections = []
        self._lock = threading.Lock()

    def connected(self, connection):
        with self._lock:
            self._connections.append(connection)
        self.first_stream_settled.set()

    def add(self, byte_count):
        with self._lock:
            self.bytes += byte_count

    def failed(self, error):
        with self._lock:
            self.errors.append(describe_error(error))
        self.first_stream_settled.set()

    def stop(self):
        """Ends every stream now, including one that is blocked waiting on the network."""
        self.stopped.set()
        with self._lock:
            for connection in self._connections:
                try:
                    connection.sock.shutdown(socket.SHUT_RDWR)
                except (OSError, AttributeError):
                    pass


def megabits_per_second(byte_count, seconds):
    return round(byte_count * 8 / seconds / 1_000_000, 3)


def steady_start_seconds(samples):
    return min(WARMUP_SECONDS, samples[-1].seconds / 2)


def steady_mbps(samples):
    end = samples[-1]
    if not end.bytes:
        return None
    steady_start = steady_start_seconds(samples)
    start = next(sample for sample in samples if sample.seconds >= steady_start)
    if start.seconds == end.seconds:
        start = samples[0]
    return megabits_per_second(end.bytes - start.bytes, end.seconds - start.seconds)


def burst_mbps(samples):
    """The fastest BURST_WINDOW_SECONDS of the warm-up, which is where a line that runs above its plan at first
    shows it."""
    if not samples[-1].bytes:
        return None
    steady_start = steady_start_seconds(samples)
    window_speeds = []
    for index, window_end in enumerate(samples):
        if window_end.seconds > steady_start:
            break
        window_start = next((sample for sample in reversed(samples[:index])
                             if window_end.seconds - sample.seconds >= BURST_WINDOW_SECONDS), None)
        if window_start:
            window_speeds.append(megabits_per_second(window_end.bytes - window_start.bytes,
                                                     window_end.seconds - window_start.seconds))
    return max(window_speeds, default=None)


def download_repeatedly(opened, progress):
    while not progress.stopped.is_set():
        opened.connection.request("GET", opened.path, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
        response = opened.connection.getresponse()
        if response.status != 200:
            raise HttpStatusError(f"HTTP {response.status}")
        received = 0
        while chunk := response.read1(65536):
            received += len(chunk)
            progress.add(len(chunk))
            if progress.stopped.is_set():
                return
        if not received:
            raise HttpStatusError("empty answer")


def upload_repeatedly(opened, progress):
    block = os.urandom(UPLOAD_BLOCK_BYTES)
    connection = opened.connection
    while not progress.stopped.is_set():
        connection.putrequest("POST", opened.path)
        connection.putheader("User-Agent", USER_AGENT)
        connection.putheader("Content-Type", "application/octet-stream")
        connection.putheader("Content-Length", str(UPLOAD_REQUEST_BYTES))
        connection.endheaders()
        for _ in range(UPLOAD_REQUEST_BYTES // UPLOAD_BLOCK_BYTES):
            if progress.stopped.is_set():
                return
            connection.send(block)
            progress.add(len(block))
        response = connection.getresponse()
        response.read()
        if response.status != 200:
            raise HttpStatusError(f"HTTP {response.status}")


def run_stream(move_bytes, url, progress):
    opened = None
    try:
        opened = open_https(url, True, STREAM_TIMEOUT_SECONDS)
        progress.connected(opened.connection)
        move_bytes(opened, progress)
    except Exception as error:
        if not progress.stopped.is_set():
            progress.failed(error)
    finally:
        if opened:
            opened.connection.close()


def measure_transfer(move_bytes, url, stream_count):
    """Moves bytes on stream_count connections at once for TRANSFER_SECONDS. The clock starts when the first
    connection is up, so setting connections up is not counted as transfer time."""
    progress = TransferProgress()
    streams = [threading.Thread(target=run_stream, args=(move_bytes, url, progress), daemon=True)
               for _ in range(stream_count)]
    for stream in streams:
        stream.start()
    progress.first_stream_settled.wait()
    clock_start = time.monotonic()
    samples = [Sample(0.0, 0)]
    while True:
        time.sleep(SAMPLE_SECONDS)
        samples.append(Sample(time.monotonic() - clock_start, progress.bytes))
        if samples[-1].seconds >= TRANSFER_SECONDS or not any(stream.is_alive() for stream in streams):
            break
    progress.stop()
    for stream in streams:
        stream.join(STREAM_TIMEOUT_SECONDS)
    end = samples[-1]
    return Transfer(end.bytes, round(end.seconds, 2), steady_mbps(samples), burst_mbps(samples),
                    progress.errors[0] if progress.errors else None)


def measure_ping(host):
    try:
        output = subprocess.run(
            ["ping", "-n", "-q", "-c", str(PING_COUNT), "-i", "0.2", "-W", "2", host],
            capture_output=True, text=True, timeout=30,
        ).stdout
    except Exception as error:
        return Ping(host, error=describe_error(error))
    counts = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", output)
    rtt = re.search(r"= [\d.]+/([\d.]+)/", output)
    return Ping(
        host,
        sent=int(counts.group(1)) if counts else PING_COUNT,
        received=int(counts.group(2)) if counts else 0,
        avg_ms=float(rtt.group(1)) if rtt else None,
    )


def fetch_network():
    """Asks Cloudflare which data center and country this machine reaches it through. The IP is not kept."""
    try:
        request = urllib.request.Request("https://1.1.1.1/cdn-cgi/trace", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=8) as response:
            fields = dict(line.split("=", 1) for line in response.read().decode().splitlines() if "=" in line)
        return Network(fields.get("colo"), fields.get("loc"))
    except Exception:
        return Network()


def check_pages():
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(TARGETS)) as pool:
        checks = []
        for target in TARGETS:
            checks.append(pool.submit(check_page, target))
            concurrent.futures.wait(checks[-1:], timeout=SITE_TURN_SECONDS)
        return [check.result() for check in checks]


def run_measurements(full, probe):
    """Returns the run as the JSON payload the API takes."""
    started_at = now_iso()
    start = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(PING_HOSTS) + 1) as pool:
        network_future = pool.submit(fetch_network)
        pings = list(pool.map(measure_ping, PING_HOSTS))
        network = network_future.result()
    checks = check_pages()
    upload = None
    if full:
        for target, check in zip(TARGETS, checks):
            if target.download:
                check.download = measure_transfer(download_repeatedly, target.download, target.download_streams)
        upload = measure_transfer(upload_repeatedly, UPLOAD_URL, LINE_SPEED_STREAMS)
    return {
        "version": VERSION,
        "run_id": str(uuid.uuid4()),
        **probe.payload_fields(),
        "kind": "full" if full else "light",
        "started_at": started_at,
        "duration_s": round(time.monotonic() - start, 1),
        "network": asdict(network),
        "targets": [target.payload(sort) for sort, target in enumerate(TARGETS)],
        "ping": [asdict(ping) for ping in pings],
        "checks": [check.payload() for check in checks],
        "upload": asdict(upload) if upload else None,
    }
