"""tele-status: measure how well the internet works from this machine and report it.

  python3 -m tele_status run [--full] [--print] [--no-post]
  python3 -m tele_status remote [--full] [--print] [--no-post]
  python3 -m tele_status remote-cleanup
  python3 -m tele_status flush
"""

import argparse
import json
import sys

from .config import ApiConfig, AletCloudConfig, ConfigError, local_probe, read_settings
from .measure import run_measurements
from .remote import cleanup_remote, measure_remote
from .spool import Spool


def command_run(args, settings):
    payload = run_measurements(args.full, local_probe(settings, args))
    if args.print:
        print(json.dumps(payload, indent=2))
    if not args.no_post:
        spool = Spool()
        spool.add(payload)
        spool.flush(ApiConfig.from_settings(settings))
        if AletCloudConfig.from_settings(settings):
            cleanup_remote(settings)


def command_remote(args, settings):
    spool = Spool()
    api = None if args.no_post else ApiConfig.from_settings(settings)
    payload = measure_remote(settings, args.full, keep=spool.add if api else lambda payload: None)
    if args.print:
        print(json.dumps(payload, indent=2))
    if api:
        spool.flush(api)


def parser():
    root = argparse.ArgumentParser(prog="tele-status", description=__doc__.split("\n")[0])
    commands = root.add_subparsers(dest="command", required=True)
    for name, help_text in (("run", "measure from this machine"), ("remote", "measure from the remote server")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--full", action="store_true", help="add download and upload speed tests")
        command.add_argument("--print", action="store_true", help="print the run as JSON")
        command.add_argument("--no-post", action="store_true", help="do not send the run to the API")
    run = commands.choices["run"]
    run.add_argument("--probe", help="probe id, defaults to TELE_STATUS_PROBE or the hostname")
    run.add_argument("--label", help="name shown on the page")
    run.add_argument("--short-label", help="column name on the page, such as Broadband")
    run.add_argument("--plan-mbps", type=float, help="advertised download speed of this connection")
    run.add_argument("--plan-kind", choices=("plan", "cap"), help="whether that speed is a plan or a hard cap")
    run.add_argument("--interval-minutes", type=int, help="how often this probe runs, so the page knows when it is late")
    commands.add_parser("remote-cleanup", help="stop a remote server an earlier run left running")
    commands.add_parser("flush", help="send runs waiting in the spool")
    return root


def main():
    args = parser().parse_args()
    settings = read_settings()
    try:
        if args.command == "run":
            command_run(args, settings)
        elif args.command == "remote":
            command_remote(args, settings)
        elif args.command == "remote-cleanup":
            cleanup_remote(settings)
        elif args.command == "flush":
            Spool().flush(ApiConfig.from_settings(settings))
    except ConfigError as error:
        sys.exit(f"tele-status: {error}")


if __name__ == "__main__":
    main()
