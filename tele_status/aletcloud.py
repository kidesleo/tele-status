import json
import time
import urllib.error
import urllib.request

from .limits import USER_AGENT, VERSION

STATUS_WAIT_SECONDS = 180
STATUS_POLL_SECONDS = 2
FASTEST_START_ANSWER_SECONDS = 11
SECONDS_PAST_CHARGE = 2


def seconds_until_start_request(second_of_minute, charge_second):
    """AletCloud charges a running server once a minute, always at the same second, and counts a server as running
    from the moment startVm answers, 11 to 17 s after it is sent. A start request sent this many seconds from now
    is answered just after the charge, so the server has almost a minute before its first one."""
    return (charge_second + SECONDS_PAST_CHARGE - FASTEST_START_ANSWER_SECONDS - second_of_minute) % 60


class AletCloud:
    """The AletCloud API is only offered as an MCP server: JSON-RPC over HTTPS, three requests per call."""

    def __init__(self, config):
        self.config = config
        self.session_id = None
        self.next_id = 1

    def _post(self, payload):
        try:
            return self._post_once(payload)
        except urllib.error.HTTPError as error:
            if error.code != 404 or not self.session_id or payload.get("method") == "initialize":
                raise
        self.session_id = None
        self._ensure_session()
        return self._post_once(payload)

    def _post_once(self, payload):
        headers = {
            "Authorization": f"Bearer {self.config.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": USER_AGENT,
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = urllib.request.Request(self.config.endpoint, data=json.dumps(payload).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=60) as response:
            self.session_id = response.headers.get("Mcp-Session-Id", self.session_id)
            if "id" not in payload:
                return None
            if response.headers.get_content_type() == "text/event-stream":
                return self._reply_from_stream(response, payload["id"])
            return json.loads(response.read())

    @staticmethod
    def _reply_from_stream(response, request_id):
        """AletCloud breaks the stream off after the reply, so read events only until the reply arrives."""
        for line in response:
            if line.startswith(b"data:"):
                message = json.loads(line[5:])
                if message.get("id") == request_id:
                    return message
        raise RuntimeError(f"AletCloud stream ended without a reply to request {request_id}")

    def _take_id(self):
        self.next_id += 1
        return self.next_id

    def _ensure_session(self):
        if self.session_id:
            return
        self._post({
            "jsonrpc": "2.0", "id": self._take_id(), "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "tele-status", "version": str(VERSION)}},
        })
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, tool, arguments=None):
        self._ensure_session()
        reply = self._post({
            "jsonrpc": "2.0", "id": self._take_id(), "method": "tools/call",
            "params": {"name": tool, "arguments": arguments or {}},
        })
        if "error" in reply:
            raise RuntimeError(f"AletCloud {tool}: {reply['error']}")
        result = reply["result"]
        text = result["content"][0]["text"]
        if result.get("isError"):
            raise RuntimeError(f"AletCloud {tool}: {text}")
        return json.loads(text)

    def status(self):
        return self.call("getVm", {"vmId": self.config.vm_id})["status"]

    def still_stopped_after_waiting_for_charge(self):
        """Someone else can start the server during the wait, so its status is read again after it."""
        if self.config.charge_second is None:
            return True
        time.sleep(seconds_until_start_request(time.time() % 60, self.config.charge_second))
        return self.status() == "STOPPED"

    def start(self):
        self.call("startVm", {"vmId": self.config.vm_id})

    def stop(self):
        self.call("stopVm", {"vmId": self.config.vm_id})

    def wait_for(self, *wanted):
        deadline = time.monotonic() + STATUS_WAIT_SECONDS
        while time.monotonic() < deadline:
            status = self.status()
            if status in wanted:
                return status
            time.sleep(STATUS_POLL_SECONDS)
        raise TimeoutError(f"VM {self.config.vm_id} did not reach {' or '.join(wanted)} within {STATUS_WAIT_SECONDS} s")
