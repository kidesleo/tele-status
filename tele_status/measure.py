import concurrent.futures
import http.client
import os
import re
import socket
import ssl
import subprocess
import time
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .limits import (DOWNLOAD_MAX_BYTES, DOWNLOAD_MAX_SECONDS, PAGE_MAX_BYTES, PAGE_TIMEOUT_SECONDS, PING_COUNT,
                     PING_HOSTS, UPLOAD_BYTES, UPLOAD_URL, USER_AGENT, VERSION)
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
    return f"{type(error).__name__}: {error}"[:120]


def open_https(url, verify_tls, timeout):
    parts = urlsplit(url)
    host, port = parts.hostname, parts.port or 443
    timings = Timings()
    started = time.monotonic()
    address = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)[0][4]
    timings.dns_ms = milliseconds_since(started)
    phase_start = time.monotonic()
    raw_socket = socket.create_connection(address, timeout=timeout)
    timings.connect_ms = milliseconds_since(phase_start)
    context = ssl.create_default_context()
    if not verify_tls:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    phase_start = time.monotonic()
    tls_socket = context.wrap_socket(raw_socket, server_hostname=host)
    timings.tls_ms = milliseconds_since(phase_start)
    connection = http.client.HTTPSConnection(host, port, timeout=timeout)
    connection.sock = tls_socket
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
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
        check.response_ms = milliseconds_since(opened.started)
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


def measure_download(url):
    transfer = Transfer()
    opened = None
    body_start = None
    try:
        opened = open_https(url, True, DOWNLOAD_MAX_SECONDS + 5)
        opened.connection.request("GET", opened.path, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
        opened.connection.sock.settimeout(DOWNLOAD_MAX_SECONDS)
        response = opened.connection.getresponse()
        if response.status >= 400:
            transfer.error = f"HTTP {response.status}"
            return transfer
        body_start = time.monotonic()
        while transfer.bytes < DOWNLOAD_MAX_BYTES and time.monotonic() - body_start < DOWNLOAD_MAX_SECONDS:
            chunk = response.read1(65536)
            if not chunk:
                break
            transfer.bytes += len(chunk)
    except Exception as error:
        transfer.error = describe_error(error)
    finally:
        if opened:
            opened.connection.close()
    seconds = time.monotonic() - body_start if body_start else 0
    transfer.seconds = round(seconds, 2)
    transfer.mbps = round(transfer.bytes * 8 / seconds / 1_000_000, 3) if seconds > 0 and transfer.bytes else None
    return transfer


def measure_upload():
    body = os.urandom(UPLOAD_BYTES)
    opened = None
    try:
        opened = open_https(UPLOAD_URL, True, 30)
        start = time.monotonic()
        opened.connection.request("POST", opened.path, body=body,
                                  headers={"User-Agent": USER_AGENT, "Content-Type": "application/octet-stream"})
        opened.connection.getresponse().read()
        seconds = time.monotonic() - start
        return Transfer(UPLOAD_BYTES, round(seconds, 2), round(UPLOAD_BYTES * 8 / seconds / 1_000_000, 3))
    except Exception as error:
        return Transfer(error=describe_error(error))
    finally:
        if opened:
            opened.connection.close()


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


def run_measurements(full, probe):
    """Returns the run as the JSON payload the API takes."""
    started_at = now_iso()
    start = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(TARGETS) + len(PING_HOSTS) + 1) as pool:
        network_future = pool.submit(fetch_network)
        ping_futures = [pool.submit(measure_ping, host) for host in PING_HOSTS]
        check_futures = [pool.submit(check_page, target) for target in TARGETS]
        checks = [future.result() for future in check_futures]
        pings = [future.result() for future in ping_futures]
        network = network_future.result()
    upload = None
    if full:
        for target, check in zip(TARGETS, checks):
            if target.download:
                check.download = measure_download(target.download)
        upload = measure_upload()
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
