import fcntl
import io
import json
import shlex
import subprocess
import sys
import time
import zipapp
from contextlib import contextmanager
from pathlib import Path

from .aletcloud import AletCloud
from .config import STATE_DIR, AletCloudConfig, RemoteConfig
from .measure import now_iso

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
SSH_WAIT_SECONDS = 180
SSH_POLL_SECONDS = 1
UNCONFIRMED_START_WATCH_SECONDS = 30 * 60
REMOTE_RUN_TIMEOUT_SECONDS = 300
MARKER = STATE_DIR / "remote-started-by-tele-status"
LOCK = STATE_DIR / "remote.lock"


def build_zipapp():
    """Packs this package into one runnable file, so the remote server needs nothing installed."""
    archive = io.BytesIO()
    zipapp.create_archive(
        PACKAGE_ROOT, archive, interpreter=None, main="tele_status.__main__:main",
        filter=lambda path: path.parts[0] == "tele_status" and "__pycache__" not in path.parts,
    )
    return archive.getvalue()


def ssh_command(remote):
    return ["ssh", "-i", str(remote.ssh_key), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
            "-o", "StrictHostKeyChecking=accept-new", remote.ssh_target]


def run_on_remote(remote, full):
    ssh = ssh_command(remote)
    deadline = time.monotonic() + SSH_WAIT_SECONDS
    while (attempt := subprocess.run(ssh + ["true"], capture_output=True)).returncode != 0:
        if time.monotonic() > deadline:
            raise TimeoutError(f"SSH to {remote.ssh_target} did not come up within {SSH_WAIT_SECONDS} s: "
                               f"{attempt.stderr.decode(errors='replace').strip()[-300:]}")
        time.sleep(SSH_POLL_SECONDS)
    probe_command = shlex.join(["run", "--print", "--no-post", "--probe", remote.probe.id] + (["--full"] if full else []))
    script = (f'app=$(mktemp --suffix=.pyz) && cat > "$app" && python3 "$app" {probe_command}; '
              'code=$?; rm -f "$app"; exit $code')
    result = subprocess.run(ssh + [shlex.join(["sh", "-c", script])], input=build_zipapp(), capture_output=True,
                            timeout=REMOTE_RUN_TIMEOUT_SECONDS)
    if result.returncode != 0:
        raise RuntimeError(f"probe on {remote.ssh_target} failed: {result.stderr.decode(errors='replace').strip()[-300:]}")
    return json.loads(result.stdout) | remote.probe.payload_fields()


@contextmanager
def remote_lock(wait=True):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def stop_server(cloud, start_confirmed=True):
    """A start that was never confirmed can still take effect after this stop, so its marker stays and
    cleanup_remote keeps checking the server."""
    cloud.stop()
    cloud.wait_for("STOPPED")
    if start_confirmed:
        MARKER.unlink(missing_ok=True)


def marker_age_seconds():
    return time.time() - MARKER.stat().st_mtime


def measure_remote(settings, full, keep):
    """Runs the probe on the remote server. Starts it first if it is stopped, and then stops it only if this run
    started it, even when the measurement fails. keep(payload) is called before the stop, so a failed stop
    cannot lose the run."""
    remote = RemoteConfig.from_settings(settings)
    power = AletCloudConfig.from_settings(settings)
    cloud = AletCloud(power) if power else None
    with remote_lock():
        started_here = False
        start_confirmed = False
        try:
            if (cloud and cloud.wait_for("RUNNING", "STOPPED") == "STOPPED"
                    and cloud.still_stopped_after_waiting_for_charge()):
                MARKER.write_text(now_iso())
                started_here = True
                cloud.start()
                cloud.wait_for("RUNNING")
                start_confirmed = True
            payload = run_on_remote(remote, full)
            keep(payload)
        finally:
            if started_here:
                stop_server(cloud, start_confirmed)
    return payload


def cleanup_remote(settings):
    """Stops the remote server if an earlier run started it and died before stopping it (crash, reboot, power cut),
    or if a start that was never confirmed took effect later."""
    if not MARKER.exists():
        return
    with remote_lock(wait=False) as locked:
        if not locked or not MARKER.exists():
            return
        power = AletCloudConfig.from_settings(settings)
        if power is None:
            MARKER.unlink(missing_ok=True)
            return
        cloud = AletCloud(power)
        if cloud.status() == "STOPPED":
            if marker_age_seconds() >= UNCONFIRMED_START_WATCH_SECONDS:
                MARKER.unlink(missing_ok=True)
            return
        print("tele-status: stopping the remote server an earlier run left running", file=sys.stderr)
        stop_server(cloud)
