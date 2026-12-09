import re
from dataclasses import dataclass

from .limits import DOWNLOAD_MAX_BYTES

TARGET_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
SCOPE = re.compile(r"^[a-z][a-z-]{0,31}$")


@dataclass(frozen=True)
class Target:
    id: str
    name: str
    place: str
    scope: str
    page: str
    download: str | None = None
    lon: float | None = None
    lat: float | None = None
    verify_tls: bool = True

    def __post_init__(self):
        if not TARGET_ID.match(self.id):
            raise ValueError(f"target id {self.id!r} must be lowercase letters, digits and dashes")
        if not SCOPE.match(self.scope):
            raise ValueError(f"target {self.id}: scope {self.scope!r} must be lowercase letters and dashes")
        for url in (self.page, self.download):
            if url is not None and not url.startswith("https://"):
                raise ValueError(f"target {self.id}: {url} must be an https:// address")
        if (self.lon is None) != (self.lat is None):
            raise ValueError(f"target {self.id}: give both lon and lat, or neither")

    def payload(self, sort):
        fields = {"id": self.id, "name": self.name, "place": self.place, "scope": self.scope, "sort": sort}
        if self.lon is not None:
            fields |= {"lon": self.lon, "lat": self.lat}
        return fields


VULTR_TEST_FILE = "vultr.com.100MB.bin"

TARGETS = (
    Target("cloudflare", "Cloudflare", "Addis Ababa", "ethiopia", lon=38.74, lat=9.03,
           page="https://speed.cloudflare.com/__down?bytes=0",
           download=f"https://speed.cloudflare.com/__down?bytes={DOWNLOAD_MAX_BYTES}"),
    Target("ethiotelecom", "Ethio Telecom", "Addis Ababa", "ethiopia", lon=38.76, lat=9.01,
           page="https://www.ethiotelecom.et/", verify_tls=False),
    Target("google", "Google", "Nearest Google server", "google",
           page="https://www.google.com/generate_204"),
    Target("youtube", "YouTube", "Nearest Google server", "google",
           page="https://www.youtube.com/generate_204"),
    Target("vultr-jnb", "Vultr", "Johannesburg, South Africa", "africa", lon=28.04, lat=-26.2,
           page="https://jnb-za-ping.vultr.com/", download=f"https://jnb-za-ping.vultr.com/{VULTR_TEST_FILE}"),
    Target("aws-uae", "Amazon Web Services", "United Arab Emirates", "middle-east", lon=54.37, lat=24.45,
           page="https://dynamodb.me-central-1.amazonaws.com/ping"),
    Target("telegram", "Telegram", "Amsterdam, Netherlands", "europe", lon=4.9, lat=52.37,
           page="https://web.telegram.org/"),
    Target("github", "GitHub", "Frankfurt, Germany", "europe", lon=8.68, lat=50.11,
           page="https://github.com/", download="https://codeload.github.com/git/git/tar.gz/refs/tags/v2.40.0"),
    Target("hetzner-de", "Hetzner", "Falkenstein, Germany", "europe", lon=12.52, lat=50.47,
           page="https://fsn1-speed.hetzner.com/", download="https://fsn1-speed.hetzner.com/100MB.bin"),
    Target("ovh", "OVH", "Roubaix, France", "europe", lon=3.17, lat=50.69,
           page="https://proof.ovh.net/", download="https://proof.ovh.net/files/10Mb.dat"),
    Target("vultr-lon", "Vultr", "London, United Kingdom", "europe", lon=-0.13, lat=51.51,
           page="https://lon-gb-ping.vultr.com/", download=f"https://lon-gb-ping.vultr.com/{VULTR_TEST_FILE}"),
    Target("vultr-bom", "Vultr", "Mumbai, India", "asia", lon=72.88, lat=19.08,
           page="https://bom-in-ping.vultr.com/", download=f"https://bom-in-ping.vultr.com/{VULTR_TEST_FILE}"),
    Target("vultr-sgp", "Vultr", "Singapore", "asia", lon=103.82, lat=1.35,
           page="https://sgp-ping.vultr.com/", download=f"https://sgp-ping.vultr.com/{VULTR_TEST_FILE}"),
    Target("hetzner-us", "Hetzner", "Ashburn, Virginia", "north-america", lon=-77.49, lat=39.04,
           page="https://ash-speed.hetzner.com/", download="https://ash-speed.hetzner.com/100MB.bin"),
    Target("hetzner-hil", "Hetzner", "Hillsboro, Oregon", "north-america", lon=-122.99, lat=45.52,
           page="https://hil-speed.hetzner.com/", download="https://hil-speed.hetzner.com/100MB.bin"),
)
