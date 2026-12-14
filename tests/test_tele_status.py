import fcntl
import http.client
import io
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tele_status import __main__ as cli, config, measure, remote, spool  # noqa: E402
from tele_status.aletcloud import AletCloud, seconds_until_start_request  # noqa: E402
from tele_status.config import AletCloudConfig, ConfigError, ProbeIdentity  # noqa: E402
from tele_status.limits import PAGE_MAX_BYTES  # noqa: E402
from tele_status.targets import TARGETS, Target  # noqa: E402

REMOTE_SETTINGS = {
    "REMOTE_SSH": "user@server",
    "REMOTE_PROBE": "datacenter",
    "REMOTE_PROBE_LABEL": "Data center",
    "ALETCLOUD_TOKEN": "token",
    "ALETCLOUD_VM_ID": "1",
}
SAMPLE_RUN = {"run_id": "r1", "started_at": "2026-12-09T10:07:00Z", "probe": "datacenter"}


def scripted_cloud(*statuses, charge_second=None):
    """The real AletCloud class, so its polling runs, with the API replaced by a scripted status list."""

    class ScriptedCloud(AletCloud):
        def __init__(self):
            super().__init__(AletCloudConfig("token", 1, charge_second=charge_second))
            self.upcoming = list(statuses)
            self.current = statuses[0]
            self.calls = []
            self.fail_start = False
            self.fail_stop = False
            self.started_at_clock = None

        def status(self):
            if self.upcoming:
                self.current = self.upcoming.pop(0)
            return self.current

        def start(self):
            self.calls.append("start")
            self.started_at_clock = time.monotonic()
            if self.fail_start:
                raise TimeoutError("startVm did not answer")
            self.current = "RUNNING"

        def stop(self):
            self.calls.append("stop")
            if self.fail_stop:
                raise TimeoutError("stopVm did not answer")
            self.current = "STOPPED"

    return ScriptedCloud()


class StateTestCase(unittest.TestCase):
    def setUp(self):
        self.state = Path(tempfile.mkdtemp())
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(remote, "STATE_DIR", self.state).start()
        mock.patch.object(remote, "MARKER", self.state / "remote-started-by-tele-status").start()
        mock.patch.object(remote, "LOCK", self.state / "remote.lock").start()
        mock.patch.object(sys, "stderr", io.StringIO()).start()
        self.clock = [0.0]
        mock.patch("time.sleep", lambda seconds: self.clock.__setitem__(0, self.clock[0] + seconds)).start()
        mock.patch("time.monotonic", lambda: self.clock[0]).start()
        self.ssh_key = self.state / "key"
        self.ssh_key.write_text("")
        self.settings = REMOTE_SETTINGS | {"REMOTE_SSH_KEY": str(self.ssh_key)}


class RemoteServerRuleTest(StateTestCase):
    def measure(self, cloud, run_on_remote=None):
        self.kept = []
        mock.patch.object(remote, "AletCloud", return_value=cloud).start()
        mock.patch.object(remote, "run_on_remote", run_on_remote or mock.Mock(return_value=dict(SAMPLE_RUN))).start()
        return remote.measure_remote(self.settings, True, keep=self.kept.append)

    def test_leaves_a_running_server_alone(self):
        cloud = scripted_cloud("RUNNING")
        self.measure(cloud)
        self.assertEqual(cloud.calls, [])
        self.assertFalse(remote.MARKER.exists())

    def test_stops_a_server_it_started(self):
        cloud = scripted_cloud("STOPPED")
        self.measure(cloud)
        self.assertEqual(cloud.calls, ["start", "stop"])
        self.assertFalse(remote.MARKER.exists())

    def test_stops_a_server_it_started_when_the_measurement_fails(self):
        cloud = scripted_cloud("STOPPED")
        with self.assertRaises(RuntimeError):
            self.measure(cloud, run_on_remote=mock.Mock(side_effect=RuntimeError("ssh failed")))
        self.assertEqual(cloud.calls, ["start", "stop"])
        self.assertEqual(cloud.current, "STOPPED")

    def test_never_starts_a_server_that_stays_between_states(self):
        cloud = scripted_cloud("STARTING")
        with self.assertRaises(TimeoutError):
            self.measure(cloud)
        self.assertEqual(cloud.calls, [])

    def test_waits_for_a_server_that_is_stopping_then_starts_it(self):
        cloud = scripted_cloud("STOPPING", "STOPPING", "STOPPED")
        self.measure(cloud)
        self.assertEqual(cloud.calls, ["start", "stop"])

    def test_leaves_alone_a_server_someone_else_was_starting(self):
        cloud = scripted_cloud("STARTING", "RUNNING")
        self.measure(cloud)
        self.assertEqual(cloud.calls, [])

    def test_keeps_the_measurement_when_stopping_fails(self):
        cloud = scripted_cloud("STOPPED")
        cloud.fail_stop = True
        with self.assertRaises(TimeoutError):
            self.measure(cloud)
        self.assertEqual(self.kept, [SAMPLE_RUN])
        self.assertTrue(remote.MARKER.exists())

    def test_sends_the_start_so_it_is_answered_just_after_the_charge(self):
        cloud = scripted_cloud("STOPPED", charge_second=56)
        mock.patch("time.time", return_value=1_800_000_000 + 17).start()
        self.measure(cloud)
        self.assertEqual(cloud.started_at_clock, 30)

    def test_leaves_alone_a_server_someone_started_during_the_wait_for_the_charge(self):
        cloud = scripted_cloud("STOPPED", "RUNNING", charge_second=56)
        mock.patch("time.time", return_value=1_800_000_000 + 17).start()
        self.measure(cloud)
        self.assertEqual(cloud.calls, [])
        self.assertFalse(remote.MARKER.exists())

    def test_starts_at_once_when_no_charge_second_is_set(self):
        cloud = scripted_cloud("STOPPED")
        self.measure(cloud)
        self.assertEqual(cloud.started_at_clock, 0)

    def test_keeps_watching_a_server_whose_start_was_never_answered(self):
        cloud = scripted_cloud("STOPPED")
        cloud.fail_start = True
        with self.assertRaises(TimeoutError):
            self.measure(cloud)
        self.assertEqual(cloud.calls, ["start", "stop"])
        self.assertTrue(remote.MARKER.exists())

    def test_keeps_watching_a_server_that_never_came_up(self):
        cloud = scripted_cloud("STOPPED")
        cloud.start = lambda: cloud.calls.append("start")
        with self.assertRaises(TimeoutError):
            self.measure(cloud)
        self.assertEqual(cloud.calls, ["start", "stop"])
        self.assertTrue(remote.MARKER.exists())

    def test_without_aletcloud_the_server_is_never_started_or_stopped(self):
        settings = {key: value for key, value in self.settings.items() if not key.startswith("ALETCLOUD_")}
        aletcloud = mock.patch.object(remote, "AletCloud").start()
        mock.patch.object(remote, "run_on_remote", return_value=dict(SAMPLE_RUN)).start()
        remote.measure_remote(settings, True, keep=lambda payload: None)
        aletcloud.assert_not_called()

    def test_cleanup_without_a_marker_does_not_call_aletcloud(self):
        aletcloud = mock.patch.object(remote, "AletCloud").start()
        remote.cleanup_remote(self.settings)
        aletcloud.assert_not_called()

    def test_cleanup_stops_a_server_an_earlier_run_left_running(self):
        cloud = scripted_cloud("RUNNING")
        mock.patch.object(remote, "AletCloud", return_value=cloud).start()
        remote.MARKER.write_text("earlier")
        remote.cleanup_remote(self.settings)
        self.assertEqual(cloud.calls, ["stop"])
        self.assertFalse(remote.MARKER.exists())

    def test_cleanup_stops_a_server_whose_unanswered_start_took_effect_later(self):
        cloud = scripted_cloud("STOPPED")
        cloud.fail_start = True
        with self.assertRaises(TimeoutError):
            self.measure(cloud)
        cloud.calls.clear()
        cloud.current = "RUNNING"
        remote.cleanup_remote(self.settings)
        self.assertEqual(cloud.calls, ["stop"])
        self.assertFalse(remote.MARKER.exists())

    def test_cleanup_keeps_the_marker_of_a_stopped_server_for_half_an_hour(self):
        cloud = scripted_cloud("STOPPED")
        mock.patch.object(remote, "AletCloud", return_value=cloud).start()
        remote.MARKER.write_text("start never answered")
        remote.cleanup_remote(self.settings)
        self.assertTrue(remote.MARKER.exists())
        half_an_hour_ago = time.time() - remote.UNCONFIRMED_START_WATCH_SECONDS
        os.utime(remote.MARKER, (half_an_hour_ago, half_an_hour_ago))
        remote.cleanup_remote(self.settings)
        self.assertFalse(remote.MARKER.exists())
        self.assertEqual(cloud.calls, [])

    def test_cleanup_waits_its_turn_while_a_run_holds_the_lock(self):
        cloud = scripted_cloud("RUNNING")
        mock.patch.object(remote, "AletCloud", return_value=cloud).start()
        remote.MARKER.write_text("live run")
        with open(remote.LOCK, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            remote.cleanup_remote(self.settings)
        self.assertEqual(cloud.calls, [])


class RemoteRunTest(StateTestCase):
    def test_the_broadband_server_settings_name_the_remote_run(self):
        remote_output = json.dumps(SAMPLE_RUN | {"probe_label": "datacenter", "interval_minutes": 15}).encode()
        ssh = mock.patch.object(remote.subprocess, "run", side_effect=[
            subprocess.CompletedProcess([], 0, b"", b""),
            subprocess.CompletedProcess([], 0, remote_output, b""),
        ]).start()
        payload = remote.run_on_remote(config.RemoteConfig.from_settings(self.settings), True)
        self.assertEqual(payload["probe_label"], "Data center")
        self.assertEqual(payload["interval_minutes"], 180)
        self.assertIn("--probe datacenter --full", ssh.call_args.args[0][-1])

    def test_a_refused_ssh_login_is_reported_with_the_reason(self):
        mock.patch.object(remote.subprocess, "run", return_value=subprocess.CompletedProcess(
            [], 255, b"", b"Permission denied (publickey).")).start()
        with self.assertRaisesRegex(TimeoutError, "Permission denied"):
            remote.run_on_remote(config.RemoteConfig.from_settings(self.settings), True)

    def test_the_remote_command_spools_the_run_before_a_stop_that_fails(self):
        cloud = scripted_cloud("STOPPED")
        cloud.fail_stop = True
        mock.patch.object(remote, "AletCloud", return_value=cloud).start()
        mock.patch.object(remote, "run_on_remote", return_value=dict(SAMPLE_RUN)).start()
        spooled = spool.Spool(self.state / "spool")
        mock.patch.object(cli, "Spool", return_value=spooled).start()
        settings = self.settings | {"TELE_STATUS_API": "https://api.example", "TELE_STATUS_TOKEN": "token"}
        args = cli.parser().parse_args(["remote", "--full"])
        with self.assertRaises(TimeoutError):
            cli.command_remote(args, settings)
        self.assertEqual(len(spooled.waiting()), 1)


class ChargeSecondTest(unittest.TestCase):
    def test_the_start_request_goes_out_nine_seconds_before_the_charge(self):
        for second_of_minute, wait in ((17, 30), (47, 0), (47.5, 59.5), (56, 51), (3, 44)):
            with self.subTest(second_of_minute=second_of_minute):
                self.assertEqual(seconds_until_start_request(second_of_minute, 56), wait)

    def test_a_charge_early_in_the_minute_wraps_to_the_minute_before(self):
        self.assertEqual(seconds_until_start_request(40, 3), 14)


class AletCloudSessionTest(unittest.TestCase):
    def test_an_expired_session_is_replaced_and_the_call_retried(self):
        cloud = AletCloud(AletCloudConfig("token", 1))
        cloud.session_id = "old"
        expired = urllib.error.HTTPError("url", 404, "Not Found", {}, io.BytesIO(b""))
        sent = []

        def post_once(payload):
            sent.append((payload["method"], cloud.session_id))
            if cloud.session_id == "old":
                raise expired
            if payload["method"] == "initialize":
                cloud.session_id = "new"
            return {"result": {"content": [{"text": '{"status": "STOPPED"}'}]}}

        with mock.patch.object(cloud, "_post_once", side_effect=post_once):
            self.assertEqual(cloud.status(), "STOPPED")
        self.assertEqual(sent, [("tools/call", "old"), ("initialize", None),
                                ("notifications/initialized", "new"), ("tools/call", "new")])


class AletCloudStreamTest(unittest.TestCase):
    def test_the_reply_is_read_before_the_stream_breaks_off(self):
        class BrokenStream:
            headers = http.client.HTTPMessage()
            headers["Content-Type"] = "text/event-stream; charset=utf-8"
            headers["Mcp-Session-Id"] = "session"

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def __iter__(self):
                yield b"id:1\n"
                yield b'data:{"jsonrpc": "2.0", "id": 1, "result": {"note": "progress"}}\n'
                yield b'data:{"jsonrpc": "2.0", "id": 2, "result": {"content": [{"text": "{\\"status\\": \\"STOPPED\\"}"}]}}\n'
                raise http.client.IncompleteRead(b"")

            def read(self):
                raise http.client.IncompleteRead(b"")

        cloud = AletCloud(AletCloudConfig("token", 1))
        cloud.session_id = "session"
        cloud.next_id = 1
        with mock.patch("urllib.request.urlopen", return_value=BrokenStream()):
            self.assertEqual(cloud.status(), "STOPPED")


class SpoolTest(unittest.TestCase):
    def setUp(self):
        self.spool = spool.Spool(Path(tempfile.mkdtemp()) / "spool")
        self.spool.directory.mkdir()
        mock.patch.object(sys, "stderr", io.StringIO()).start()
        self.addCleanup(mock.patch.stopall)

    def write(self, name, content):
        (self.spool.directory / name).write_text(content)

    def waiting(self):
        return [path.name for path in self.spool.waiting()]

    def test_a_broken_file_does_not_block_the_runs_after_it(self):
        self.write("2026-12-09T100000Z-a.json", '{"run_id": "a", "trunc')
        self.write("2026-12-09T101500Z-b.json", json.dumps({"run_id": "b"}))
        post = mock.Mock()
        self.spool.flush(None, post=post)
        self.assertEqual([call.args[1]["run_id"] for call in post.call_args_list], ["b"])
        self.assertEqual(self.waiting(), [])
        self.assertTrue((self.spool.rejected / "2026-12-09T100000Z-a.json").exists())

    def test_a_run_the_api_refuses_for_good_is_set_aside(self):
        self.write("2026-12-09T100000Z-a.json", json.dumps({"run_id": "a"}))
        self.write("2026-12-09T101500Z-b.json", json.dumps({"run_id": "b"}))
        refused = urllib.error.HTTPError("url", 400, "Bad Request", {}, io.BytesIO(b'{"error":"probe"}'))
        self.spool.flush(None, post=mock.Mock(side_effect=[refused, {}]))
        self.assertEqual(self.waiting(), [])
        self.assertTrue((self.spool.rejected / "2026-12-09T100000Z-a.json").exists())

    def test_a_server_error_keeps_every_run_for_later(self):
        self.write("2026-12-09T100000Z-a.json", json.dumps({"run_id": "a"}))
        self.write("2026-12-09T101500Z-b.json", json.dumps({"run_id": "b"}))
        failing = urllib.error.HTTPError("url", 503, "Service Unavailable", {}, io.BytesIO(b""))
        self.spool.flush(None, post=mock.Mock(side_effect=failing))
        self.assertEqual(len(self.waiting()), 2)
        self.assertFalse(self.spool.rejected.exists())

    def test_an_outage_keeps_every_run_for_later(self):
        self.write("2026-12-09T100000Z-a.json", json.dumps({"run_id": "a"}))
        self.spool.flush(None, post=mock.Mock(side_effect=urllib.error.URLError("no route")))
        self.assertEqual(len(self.waiting()), 1)

    def test_a_file_another_flush_already_set_aside_is_skipped(self):
        self.write("2026-12-09T100000Z-a.json", json.dumps({"run_id": "a"}))
        path = self.spool.directory / "2026-12-09T100000Z-a.json"

        def refuse_after_the_other_flush_moved_it(api, payload):
            self.spool.set_aside(path, "moved by the other flush")
            raise urllib.error.HTTPError("url", 400, "Bad Request", {}, io.BytesIO(b""))

        self.spool.flush(None, post=refuse_after_the_other_flush_moved_it)
        self.assertEqual(self.waiting(), [])


class ValidationTest(unittest.TestCase):
    def probe(self, **changes):
        fields = dict(id="broadband", label="Broadband", short_label="Broadband", plan_mbps=50.0, plan_kind="plan", interval_minutes=15)
        return ProbeIdentity(**(fields | changes))

    def test_a_probe_id_the_api_would_refuse_is_caught_before_any_run(self):
        for bad_id in ("Broadband", "server.lan", "", "x" * 33):
            with self.assertRaises(ConfigError):
                self.probe(id=bad_id)

    def test_plan_kind_and_interval_are_checked(self):
        with self.assertRaises(ConfigError):
            self.probe(plan_kind="limit")
        with self.assertRaises(ConfigError):
            self.probe(interval_minutes=0)

    def test_a_target_needs_both_coordinates_or_neither(self):
        with self.assertRaises(ValueError):
            Target("site", "Site", "Somewhere", "europe", "servers", page="https://example.com/", lon=1.0)

    def test_a_target_group_is_checked_and_sent(self):
        with self.assertRaises(ValueError):
            Target("site", "Site", "Somewhere", "europe", "Servers abroad", page="https://example.com/")
        site = Target("site", "Site", "Somewhere", "europe", "servers", page="https://example.com/")
        self.assertEqual(site.payload(3)["group"], "servers")

    def test_every_target_has_a_unique_id_and_the_light_run_stays_under_1_mb(self):
        ids = [target.id for target in TARGETS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertLess(len(TARGETS) * PAGE_MAX_BYTES, 1_000_000)

    def test_aletcloud_needs_both_settings_or_neither(self):
        self.assertIsNone(AletCloudConfig.from_settings({}))
        both = {"ALETCLOUD_TOKEN": "token", "ALETCLOUD_VM_ID": "1"}
        self.assertIsNone(AletCloudConfig.from_settings(both).charge_second)
        self.assertEqual(AletCloudConfig.from_settings(both | {"ALETCLOUD_CHARGE_SECOND": "56"}).charge_second, 56)
        with self.assertRaises(ConfigError):
            AletCloudConfig.from_settings(both | {"ALETCLOUD_CHARGE_SECOND": "60"})
        for half in ({"ALETCLOUD_TOKEN": "token"}, {"ALETCLOUD_VM_ID": "1"}):
            with self.assertRaises(ConfigError):
                AletCloudConfig.from_settings(half)

    def test_missing_remote_settings_are_named(self):
        with self.assertRaisesRegex(ConfigError, "REMOTE_SSH"):
            config.RemoteConfig.from_settings({})


def samples_at_speeds(*mbps_each_second):
    """Samples of a transfer that ran at each of these speeds for one second, in order."""
    samples = [measure.Sample(0.0, 0)]
    for second, mbps in enumerate(mbps_each_second):
        for tenth in range(1, 11):
            samples.append(measure.Sample(second + tenth / 10, samples[-1].bytes + int(mbps * 1_000_000 / 8 / 10)))
    return samples


def answer(status=200, chunks=()):
    response = mock.Mock(status=status)
    response.read1.side_effect = [*chunks, b""]
    return response


class SpeedTest(unittest.TestCase):
    def test_a_burst_at_the_start_is_left_out_of_the_speed(self):
        samples = samples_at_speeds(85, 95, 72, 50, 48, 48, 48, 48)
        self.assertAlmostEqual(measure.steady_mbps(samples), 48, places=1)
        self.assertAlmostEqual(measure.burst_mbps(samples), 95, places=1)

    def test_a_transfer_that_ended_early_is_rated_on_its_second_half(self):
        self.assertAlmostEqual(measure.steady_mbps(samples_at_speeds(4, 40)), 40, places=1)

    def test_the_burst_is_taken_from_the_warm_up_only(self):
        self.assertAlmostEqual(measure.burst_mbps(samples_at_speeds(10, 10, 10, 10, 60, 60, 60, 60)), 10, places=1)

    def test_a_transfer_too_short_to_hold_a_burst_window_has_no_burst(self):
        self.assertIsNone(measure.burst_mbps([measure.Sample(0.0, 0), measure.Sample(0.5, 1_250_000)]))

    def test_a_transfer_that_moved_nothing_has_no_speed(self):
        stalled = [measure.Sample(0.0, 0), measure.Sample(8.0, 0)]
        self.assertIsNone(measure.steady_mbps(stalled))
        self.assertIsNone(measure.burst_mbps(stalled))


class TransferTest(unittest.TestCase):
    def setUp(self):
        self.connection = mock.Mock()
        opened = measure.TimedConnection(self.connection, "/", measure.Timings(), 0.0)
        self.open_https = mock.patch.object(measure, "open_https", return_value=opened).start()
        mock.patch.object(measure, "TRANSFER_SECONDS", 0.3).start()
        self.addCleanup(mock.patch.stopall)

    def test_the_bytes_of_every_stream_are_counted_together(self):
        transfer = measure.measure_transfer(lambda opened, progress: progress.add(1000), "https://example.com/", 4)
        self.assertEqual(transfer.bytes, 4000)
        self.assertIsNone(transfer.error)

    def test_a_refused_transfer_gives_the_reason_without_waiting_out_the_clock(self):
        self.open_https.side_effect = ConnectionRefusedError()
        mock.patch.object(measure, "TRANSFER_SECONDS", 60).start()
        transfer = measure.measure_transfer(mock.Mock(), "https://example.com/", 4)
        self.assertEqual((transfer.bytes, transfer.mbps, transfer.error), (0, None, "connection refused"))

    def test_streams_still_moving_bytes_are_stopped_when_time_is_up(self):
        def move_until_stopped(opened, progress):
            while not progress.stopped.wait(0.01):
                progress.add(1000)

        started = time.monotonic()
        transfer = measure.measure_transfer(move_until_stopped, "https://example.com/", 2)
        self.assertLess(time.monotonic() - started, 2)
        self.assertGreater(transfer.mbps, 0)
        self.assertIsNone(transfer.error)

    def test_a_stream_that_breaks_mid_transfer_keeps_its_bytes_and_names_the_error(self):
        def move_then_break(opened, progress):
            progress.add(1000)
            raise ConnectionResetError()

        transfer = measure.measure_transfer(move_then_break, "https://example.com/", 1)
        self.assertEqual((transfer.bytes, transfer.error), (1000, "connection reset"))

    def test_a_file_that_ends_before_time_is_up_is_requested_again(self):
        first_body, second_body = [b"x" * 1000, b"x" * 500], [b"x" * 1000]
        self.connection.getresponse.side_effect = [answer(chunks=first_body), answer(chunks=second_body), answer(status=503)]
        transfer = measure.measure_transfer(measure.download_repeatedly, "https://example.com/", 1)
        self.assertEqual(self.connection.request.call_count, 3)
        self.assertEqual((transfer.bytes, transfer.error), (2500, "HTTP 503"))

    def test_a_refused_download_is_reported_by_its_status(self):
        self.connection.getresponse.return_value = answer(status=403)
        transfer = measure.measure_transfer(measure.download_repeatedly, "https://example.com/", 1)
        self.assertEqual((transfer.bytes, transfer.mbps, transfer.error), (0, None, "HTTP 403"))

    def test_a_download_that_answers_with_no_bytes_is_not_requested_again(self):
        self.connection.getresponse.return_value = answer()
        transfer = measure.measure_transfer(measure.download_repeatedly, "https://example.com/", 1)
        self.assertEqual(self.connection.request.call_count, 1)
        self.assertEqual(transfer.error, "empty answer")

    def test_an_upload_sends_whole_requests_until_one_is_refused(self):
        mock.patch.multiple(measure, UPLOAD_REQUEST_BYTES=3000, UPLOAD_BLOCK_BYTES=1000).start()
        self.connection.getresponse.side_effect = [answer(), answer(status=503)]
        transfer = measure.measure_transfer(measure.upload_repeatedly, "https://example.com/", 1)
        self.assertEqual(self.connection.send.call_count, 6)
        self.assertEqual((transfer.bytes, transfer.error), (6000, "HTTP 503"))


class ResponseTimeTest(unittest.TestCase):
    def setUp(self):
        self.clock_seconds = 0.0
        self.raw_socket = mock.Mock()
        self.tls_context = mock.Mock()
        self.tls_context.wrap_socket.side_effect = self.taking(0.030)
        self.connection = mock.Mock()
        self.connection.getresponse.side_effect = self.taking(0.040, mock.Mock(status=200, **{"read1.return_value": b""}))
        mock.patch.object(measure.time, "monotonic", lambda: self.clock_seconds).start()
        mock.patch.object(socket, "getaddrinfo", self.taking(0.010, [(None, None, None, None, ("192.0.2.1", 443))])).start()
        mock.patch.object(socket, "create_connection", self.taking(0.020, self.raw_socket)).start()
        mock.patch.object(ssl, "SSLContext", return_value=self.tls_context).start()
        self.connection_class = mock.patch.object(http.client, "HTTPSConnection", return_value=self.connection)
        self.connection_class.start()
        measure.tls_context.cache_clear()
        self.addCleanup(measure.tls_context.cache_clear)
        self.addCleanup(mock.patch.stopall)

    def taking(self, seconds, returned=None):
        def step(*args, **kwargs):
            self.clock_seconds += seconds
            return returned
        return step

    def test_the_response_time_is_the_timed_steps_and_none_of_the_probes_own_work(self):
        self.raw_socket.setsockopt.side_effect = self.taking(0.500)
        check = measure.check_page(TARGETS[0])
        self.assertEqual(
            (check.timings.dns_ms, check.timings.connect_ms, check.timings.tls_ms, check.ttfb_ms, check.response_ms),
            (10.0, 20.0, 30.0, 40.0, 100.0))
        self.assertEqual(check.total_ms, 600.0)

    def test_every_connection_of_a_run_shares_one_set_of_certificates(self):
        self.connection_class.stop()
        for url in ("https://one.example/", "https://two.example/", "https://three.example/"):
            measure.open_https(url, True, 5)
        self.assertEqual(ssl.SSLContext.call_count, 1)

    def test_the_request_leaves_without_waiting_for_the_handshake_to_be_acknowledged(self):
        measure.check_page(TARGETS[0])
        self.raw_socket.setsockopt.assert_called_once_with(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.assertEqual(self.tls_context.wrap_socket.call_args.args, (self.raw_socket,))


class RunOrderTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.checks_running = 0
        self.most_checks_at_once = 0
        self.lock = threading.Lock()
        mock.patch.object(measure, "check_page", self.check_page).start()
        mock.patch.object(measure, "measure_ping", self.measure_ping).start()
        mock.patch.object(measure, "fetch_network", measure.Network).start()
        mock.patch.object(measure, "SITE_TURN_SECONDS", 0.05).start()
        self.addCleanup(mock.patch.stopall)

    def check_page(self, target):
        with self.lock:
            self.events.append(target.id)
            self.checks_running += 1
            self.most_checks_at_once = max(self.most_checks_at_once, self.checks_running)
        self.answer(target)
        with self.lock:
            self.checks_running -= 1
        return measure.Check(target.id)

    def answer(self, target):
        time.sleep(0.005)

    def measure_ping(self, host):
        time.sleep(0.02)
        self.events.append("ping")
        return measure.Ping(host)

    def run_light(self):
        return measure.run_measurements(False, ProbeIdentity("broadband", "Broadband", "Broadband", 50, "plan", 15))

    def test_sites_are_checked_one_at_a_time_after_the_pings(self):
        run = self.run_light()
        self.assertEqual(self.events, ["ping"] * len(measure.PING_HOSTS) + [target.id for target in TARGETS])
        self.assertEqual(self.most_checks_at_once, 1)
        self.assertEqual([check["target"] for check in run["checks"]], [target.id for target in TARGETS])

    def test_sites_that_never_answer_do_not_hold_up_the_ones_after_them(self):
        every_site_started = threading.Event()

        def answer(target):
            if target is TARGETS[-1]:
                every_site_started.set()
            self.assertTrue(every_site_started.wait(5), "a later site waited for one that hangs")

        self.answer = answer
        started = time.monotonic()
        run = self.run_light()
        self.assertEqual([check["target"] for check in run["checks"]], [target.id for target in TARGETS])
        self.assertLess(time.monotonic() - started, len(TARGETS) * 0.05 + 1)


class ZipappTest(unittest.TestCase):
    def test_the_remote_package_holds_the_probe_and_nothing_else(self):
        names = zipfile.ZipFile(io.BytesIO(remote.build_zipapp())).namelist()
        self.assertIn("__main__.py", names)
        self.assertIn("tele_status/measure.py", names)
        self.assertTrue(all(name == "__main__.py" or name.startswith("tele_status/") for name in names))
        self.assertFalse(any("__pycache__" in name for name in names))


if __name__ == "__main__":
    unittest.main()
