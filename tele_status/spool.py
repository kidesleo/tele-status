import json
import os
import sys
import urllib.error
import urllib.request

from .config import STATE_DIR
from .limits import USER_AGENT
from .measure import describe_error

REJECTED_FOR_GOOD = {400, 413}


def post_run(api, payload):
    request = urllib.request.Request(
        api.url + "/api/runs",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {api.token}", "Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read() or b"{}")


class Spool:
    """Every run goes to disk before it is sent, so an outage, which is exactly when posting fails, loses nothing."""

    def __init__(self, directory=STATE_DIR / "spool"):
        self.directory = directory
        self.rejected = directory / "rejected"

    def add(self, payload):
        self.directory.mkdir(parents=True, exist_ok=True)
        spooled = self.directory / f"{payload['started_at'].replace(':', '')}-{payload['run_id']}.json"
        partial = spooled.with_suffix(".tmp")
        partial.write_text(json.dumps(payload))
        os.replace(partial, spooled)

    def waiting(self):
        return sorted(self.directory.glob("*.json")) if self.directory.exists() else []

    def set_aside(self, path, reason):
        self.rejected.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(path, self.rejected / path.name)
        except FileNotFoundError:
            return
        print(f"tele-status: {path.name} can never be sent ({reason}), moved to {self.rejected}", file=sys.stderr)

    def flush(self, api, post=post_run):
        for path in self.waiting():
            try:
                payload = json.loads(path.read_text())
            except FileNotFoundError:
                continue
            except json.JSONDecodeError as error:
                self.set_aside(path, f"not valid JSON: {error}")
                continue
            try:
                post(api, payload)
            except urllib.error.HTTPError as error:
                if error.code in REJECTED_FOR_GOOD:
                    self.set_aside(path, f"HTTP {error.code}: {error.read().decode(errors='replace')[:200]}")
                    continue
                print(f"tele-status: could not send {path.name}, kept for later: HTTP {error.code}", file=sys.stderr)
                return
            except Exception as error:
                print(f"tele-status: could not send {path.name}, kept for later: {describe_error(error)}",
                      file=sys.stderr)
                return
            path.unlink(missing_ok=True)
