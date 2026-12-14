import os
import re
import socket
from dataclasses import dataclass
from pathlib import Path

CONFIG_FILE = Path(os.environ.get("TELE_STATUS_CONFIG", "~/.config/tele-status/env")).expanduser()
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", "~/.local/state")).expanduser() / "tele-status"
SETTING_PREFIXES = ("TELE_STATUS_", "REMOTE_", "ALETCLOUD_")
PROBE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
PLAN_KINDS = ("plan", "cap")


class ConfigError(Exception):
    pass


def read_settings(path=CONFIG_FILE):
    """The env file, overridden by environment variables with the same names."""
    settings = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                settings[key.strip()] = value.strip().strip('"').strip("'")
    settings |= {key: value for key, value in os.environ.items() if key.startswith(SETTING_PREFIXES)}
    return {key: value for key, value in settings.items() if value != ""}


def require(settings, *keys):
    missing = [key for key in keys if key not in settings]
    if missing:
        raise ConfigError(f"{', '.join(missing)} must be set in {CONFIG_FILE}")
    return [settings[key] for key in keys]


def number(settings, key, kind, default=None):
    if key not in settings:
        return default
    try:
        return kind(settings[key])
    except ValueError:
        raise ConfigError(f"{key} must be a number, not {settings[key]!r}") from None


@dataclass(frozen=True)
class ProbeIdentity:
    """The machine a run was measured from: its id and names on the page, its connection's advertised speed, and
    how often it runs. Every run carries these fields, so the Worker and the page never keep their own copy."""

    id: str
    label: str
    short_label: str
    plan_mbps: float | None
    plan_kind: str
    interval_minutes: int

    def __post_init__(self):
        if not PROBE_ID.match(self.id):
            raise ConfigError(f"probe id {self.id!r} must be lowercase letters, digits and dashes, at most 32")
        if self.plan_kind not in PLAN_KINDS:
            raise ConfigError(f"plan kind {self.plan_kind!r} must be one of {', '.join(PLAN_KINDS)}")
        if self.plan_mbps is not None and self.plan_mbps <= 0:
            raise ConfigError("plan speed must be above 0")
        if self.interval_minutes <= 0:
            raise ConfigError("interval must be above 0 minutes")

    def payload_fields(self):
        return {
            "probe": self.id,
            "probe_label": self.label,
            "probe_short_label": self.short_label,
            "plan_mbps": self.plan_mbps,
            "plan_kind": self.plan_kind,
            "interval_minutes": self.interval_minutes,
        }


@dataclass(frozen=True)
class ApiConfig:
    url: str
    token: str

    def __post_init__(self):
        if not self.url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
            raise ConfigError(f"TELE_STATUS_API must be an https:// address, not {self.url!r}")

    @classmethod
    def from_settings(cls, settings):
        url, token = require(settings, "TELE_STATUS_API", "TELE_STATUS_TOKEN")
        return cls(url.rstrip("/"), token)


@dataclass(frozen=True)
class RemoteConfig:
    """A second server the probe reaches over SSH and runs on, such as a data center VM."""

    ssh_target: str
    ssh_key: Path
    probe: ProbeIdentity

    def __post_init__(self):
        if not self.ssh_key.is_file():
            raise ConfigError(f"REMOTE_SSH_KEY {self.ssh_key} does not exist")

    @classmethod
    def from_settings(cls, settings):
        ssh_target, ssh_key, probe_id, label = require(
            settings, "REMOTE_SSH", "REMOTE_SSH_KEY", "REMOTE_PROBE", "REMOTE_PROBE_LABEL")
        probe = ProbeIdentity(
            id=probe_id,
            label=label,
            short_label=settings.get("REMOTE_PROBE_SHORT_LABEL", label),
            plan_mbps=number(settings, "REMOTE_PLAN_MBPS", float),
            plan_kind=settings.get("REMOTE_PLAN_KIND", "plan"),
            interval_minutes=number(settings, "REMOTE_INTERVAL_MINUTES", int, 180),
        )
        return cls(ssh_target, Path(ssh_key).expanduser(), probe)


@dataclass(frozen=True)
class AletCloudConfig:
    """Lets the probe start the remote server before a run and stop it after. Without it the server must stay on."""

    token: str
    vm_id: int
    endpoint: str = "https://mcp.aletcloud.com/mcp"
    charge_second: int | None = None

    def __post_init__(self):
        if self.charge_second is not None and not 0 <= self.charge_second <= 59:
            raise ConfigError(f"ALETCLOUD_CHARGE_SECOND must be from 0 to 59, not {self.charge_second}")

    @classmethod
    def from_settings(cls, settings):
        if not {"ALETCLOUD_TOKEN", "ALETCLOUD_VM_ID"} & settings.keys():
            return None
        token, _ = require(settings, "ALETCLOUD_TOKEN", "ALETCLOUD_VM_ID")
        return cls(token, number(settings, "ALETCLOUD_VM_ID", int), settings.get("ALETCLOUD_ENDPOINT", cls.endpoint),
                   number(settings, "ALETCLOUD_CHARGE_SECOND", int))


def local_probe(settings, overrides):
    probe_id = overrides.probe or settings.get("TELE_STATUS_PROBE") or socket.gethostname().split(".")[0].lower()
    label = overrides.label or settings.get("TELE_STATUS_PROBE_LABEL") or probe_id
    plan = overrides.plan_mbps or number(settings, "TELE_STATUS_PLAN_MBPS", float)
    return ProbeIdentity(
        id=probe_id,
        label=label,
        short_label=overrides.short_label or settings.get("TELE_STATUS_PROBE_SHORT_LABEL", label),
        plan_mbps=plan,
        plan_kind=overrides.plan_kind or settings.get("TELE_STATUS_PLAN_KIND", "plan"),
        interval_minutes=overrides.interval_minutes or number(settings, "TELE_STATUS_INTERVAL_MINUTES", int, 15),
    )
