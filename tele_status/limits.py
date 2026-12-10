VERSION = 1
USER_AGENT = "tele-status/1 (+https://github.com/kidesleo/tele-status)"

PAGE_TIMEOUT_SECONDS = 15
PAGE_MAX_BYTES = 32 * 1024
SITE_TURN_SECONDS = 2
UPLOAD_URL = "https://speed.cloudflare.com/__up"
UPLOAD_REQUEST_BYTES = 25_000_000
UPLOAD_BLOCK_BYTES = 50_000
# Cloudflare answers a request for 100 MB with 403.
CLOUDFLARE_DOWNLOAD_BYTES = 50_000_000
STREAM_TIMEOUT_SECONDS = 10
TRANSFER_SECONDS = 8
# Left out of the speed: a connection takes time to reach full speed, and a line can run above its plan for its
# first seconds.
WARMUP_SECONDS = 4
LINE_SPEED_STREAMS = 4
SAMPLE_SECONDS = 0.1
BURST_WINDOW_SECONDS = 1
PING_HOSTS = ("1.1.1.1", "8.8.8.8")
PING_COUNT = 10
