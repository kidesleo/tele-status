import re
from dataclasses import dataclass

from .limits import CLOUDFLARE_DOWNLOAD_BYTES, LINE_SPEED_STREAMS

TARGET_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
SCOPE = re.compile(r"^[a-z][a-z-]{0,31}$")
GROUP = SCOPE


@dataclass(frozen=True)
class Target:
    id: str
    name: str
    place: str
    scope: str
    group: str
    page: str
    download: str | None = None
    download_streams: int = 1
    lon: float | None = None
    lat: float | None = None
    verify_tls: bool = True

    def __post_init__(self):
        if not TARGET_ID.match(self.id):
            raise ValueError(f"target id {self.id!r} must be lowercase letters, digits and dashes")
        if not SCOPE.match(self.scope):
            raise ValueError(f"target {self.id}: scope {self.scope!r} must be lowercase letters and dashes")
        if not GROUP.match(self.group):
            raise ValueError(f"target {self.id}: group {self.group!r} must be lowercase letters and dashes")
        for url in (self.page, self.download):
            if url is not None and not url.startswith("https://"):
                raise ValueError(f"target {self.id}: {url} must be an https:// address")
        if (self.lon is None) != (self.lat is None):
            raise ValueError(f"target {self.id}: give both lon and lat, or neither")

    def payload(self, sort):
        fields = {"id": self.id, "name": self.name, "place": self.place, "scope": self.scope, "group": self.group, "sort": sort}
        if self.lon is not None:
            fields |= {"lon": self.lon, "lat": self.lat}
        return fields


VULTR_TEST_FILE = "vultr.com.100MB.bin"
NPM_TEST_FILE = "https://registry.npmjs.org/typescript/-/typescript-5.6.3.tgz"
PYPI_TEST_FILE = ("https://files.pythonhosted.org/packages/9e/3e/3757f304c704f2f0294a6b8340fcf2be244038be07da4cccf390fa678a9f/"
                  "numpy-2.1.3-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl")

TARGETS = (
    Target("cloudflare", "Cloudflare", "Addis Ababa", "ethiopia", "ethiopia", lon=38.74, lat=9.03,
           page="https://speed.cloudflare.com/__down?bytes=0",
           download=f"https://speed.cloudflare.com/__down?bytes={CLOUDFLARE_DOWNLOAD_BYTES}",
           download_streams=LINE_SPEED_STREAMS),
    Target("ethiotelecom", "Ethio Telecom", "Addis Ababa", "ethiopia", "ethiopia", lon=38.76, lat=9.01,
           page="https://www.ethiotelecom.et/", verify_tls=False),
    Target("telebirr", "Telebirr", "Addis Ababa", "ethiopia", "ethiopia", lon=38.75, lat=9.02,
           page="https://telebirr.ethiotelecom.et/"),
    Target("google", "Google", "Nearest Google server", "cdn", "apps",
           page="https://www.google.com/generate_204"),
    Target("youtube", "YouTube", "Nearest Google server", "cdn", "apps",
           page="https://www.youtube.com/generate_204"),
    Target("whatsapp", "WhatsApp", "Nearest Meta server", "cdn", "apps",
           page="https://www.whatsapp.com/favicon.ico"),
    Target("telegram", "Telegram", "Amsterdam, Netherlands", "europe", "apps", lon=4.9, lat=52.37,
           page="https://web.telegram.org/"),
    Target("tiktok", "TikTok", "Nearest TikTok server", "cdn", "apps",
           page="https://www.tiktok.com/favicon.ico"),
    Target("wikipedia", "Wikipedia", "Marseille, France", "europe", "apps", lon=5.37, lat=43.3,
           page="https://en.wikipedia.org/static/favicon/wikipedia.ico"),
    Target("chatgpt", "ChatGPT", "OpenAI servers", "cdn", "ai",
           page="https://api.openai.com/v1/models"),
    Target("claude", "Claude", "Anthropic servers", "cdn", "ai",
           page="https://api.anthropic.com/v1/models"),
    Target("github", "GitHub", "Frankfurt, Germany", "europe", "work", lon=8.68, lat=50.11,
           page="https://github.com/", download="https://codeload.github.com/git/git/tar.gz/refs/tags/v2.40.0"),
    Target("npm", "npm", "npm servers", "cdn", "work",
           page="https://registry.npmjs.org/-/ping", download=NPM_TEST_FILE),
    Target("pypi", "PyPI", "Nearest PyPI server", "cdn", "work",
           page="https://pypi.org/robots.txt", download=PYPI_TEST_FILE),
    Target("microsoft365", "Microsoft 365", "Nearest Microsoft server", "cdn", "work",
           page="https://outlook.office365.com/owa/favicon.ico"),
    Target("teams", "Teams", "Nearest Microsoft server", "cdn", "work",
           page="https://teams.microsoft.com/favicon.ico"),
    Target("vultr-jnb", "Vultr", "Johannesburg, South Africa", "africa", "servers", lon=28.04, lat=-26.2,
           page="https://jnb-za-ping.vultr.com/", download=f"https://jnb-za-ping.vultr.com/{VULTR_TEST_FILE}"),
    Target("aws-uae", "Amazon Web Services", "United Arab Emirates", "middle-east", "servers", lon=54.37, lat=24.45,
           page="https://dynamodb.me-central-1.amazonaws.com/ping"),
    Target("hetzner-de", "Hetzner", "Falkenstein, Germany", "europe", "servers", lon=12.52, lat=50.47,
           page="https://fsn1-speed.hetzner.com/", download="https://fsn1-speed.hetzner.com/100MB.bin"),
    Target("ovh", "OVH", "Roubaix, France", "europe", "servers", lon=3.17, lat=50.69,
           page="https://proof.ovh.net/", download="https://proof.ovh.net/files/10Mb.dat"),
    Target("vultr-lon", "Vultr", "London, United Kingdom", "europe", "servers", lon=-0.13, lat=51.51,
           page="https://lon-gb-ping.vultr.com/", download=f"https://lon-gb-ping.vultr.com/{VULTR_TEST_FILE}"),
    Target("vultr-bom", "Vultr", "Mumbai, India", "asia", "servers", lon=72.88, lat=19.08,
           page="https://bom-in-ping.vultr.com/", download=f"https://bom-in-ping.vultr.com/{VULTR_TEST_FILE}"),
    Target("vultr-sgp", "Vultr", "Singapore", "asia", "servers", lon=103.82, lat=1.35,
           page="https://sgp-ping.vultr.com/", download=f"https://sgp-ping.vultr.com/{VULTR_TEST_FILE}"),
    Target("hetzner-us", "Hetzner", "Ashburn, Virginia", "north-america", "servers", lon=-77.49, lat=39.04,
           page="https://ash-speed.hetzner.com/", download="https://ash-speed.hetzner.com/100MB.bin"),
    Target("hetzner-hil", "Hetzner", "Hillsboro, Oregon", "north-america", "servers", lon=-122.99, lat=45.52,
           page="https://hil-speed.hetzner.com/", download="https://hil-speed.hetzner.com/100MB.bin"),
)
