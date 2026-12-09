# tele-status

Live internet speeds from Addis Ababa, at [tele-status.kidus.dev](https://tele-status.kidus.dev).

A server on a 50 Mbit/s home broadband line in Addis Ababa times 15 sites inside and outside Ethiopia every 15 minutes. A second server in an Addis Ababa data center does the same every 3 hours. The page shows the latest results side by side, with a speed test you can run from your own browser.

## How it fits together

```
home server ────┐                                    ┌── tele-status.kidus.dev
                ├─ POST /api/runs ─► Worker + D1 ◄───┤      (page/index.html)
remote server ──┘  (sent by the home server)         └── GET /api/latest, /api/history
```

| Path | What it is |
| --- | --- |
| `tele_status/` | The probe. Python 3.10+ standard library only, nothing to install. |
| `tele_status/targets.py` | The 15 sites, with where they are. Edit this to add or change a site. |
| `worker/` | Cloudflare Worker (TypeScript) and D1 schema that store the runs and serve them to the page. |
| `page/index.html` | The status page and browser speed test. One file, no build step. |
| `deploy/systemd/` | User timers that run the probe on the home server. |
| `env.example` | The probe's settings. |
| `tests/` | Tests for the remote server rules, the spool and the settings checks. |

## What is measured

Every **light run** (every 15 minutes) sends one small request to each site and records the DNS lookup, connection, encryption handshake and time to first byte, plus ten pings each to 1.1.1.1 and 8.8.8.8. It uses well under 1 MB.

Every **full run** (hourly) adds a download from each site that has a test file, stopped at 5 MB or 10 seconds, and a 2 MB upload to Cloudflare in Addis Ababa. A full run moves up to about 52 MB, so hourly full runs come to roughly 1.3 GB a day on the broadband line.

The **remote run** (every 3 hours) runs a full run on the remote server. The home server packs the probe into one file, sends it over SSH, runs it there and deletes it, so the remote server needs only Python and always runs the same version. Which server is set in `REMOTE_SSH`.

If `ALETCLOUD_TOKEN` and `ALETCLOUD_VM_ID` are set, the remote server is an AletCloud VM that stays off between runs. The probe starts it only when it is fully stopped, and stops it afterwards only if this run started it, even when the measurement fails. `remote-cleanup`, run after every run, stops a VM that an earlier run left on after a crash or power cut. Leave both settings out for a server that stays on. Setting only one of them is an error.

Results are rated against published limits: [web.dev’s time to first byte guidance](https://web.dev/articles/ttfb) (fast within 0.8 s, very slow over 1.8 s) and [YouTube’s recommended speeds](https://support.google.com/youtube/answer/78358) (fast from 5 Mbit/s, very slow under 1.1 Mbit/s).

No IP address is stored. Each run records only which Cloudflare data center and country it reached Cloudflare through. Runs are kept for good. The browser test's results never leave the visitor's browser.

## Run the probe

```bash
git clone https://github.com/kidesleo/tele-status ~/tele-status
mkdir -p ~/.config/tele-status
cp ~/tele-status/env.example ~/.config/tele-status/env
chmod 600 ~/.config/tele-status/env    # then fill in the API address and token

cd ~/tele-status
python3 -m tele_status run --print --no-post          # one light run, printed only
python3 -m tele_status run --full --print --no-post   # one full run, printed only
python3 -m tele_status remote --print --no-post       # one run on the remote server
```

Every run is written to `~/.local/state/tele-status/spool` first and deleted once the API has it, so runs made during an outage are sent with the next successful one, or by hand with `python3 -m tele_status flush`. A run the API refuses for good is moved to `spool/rejected/` so it cannot hold up the rest. This is state rather than cache: unsent runs must survive a reboot.

To run it on a schedule as a user service:

```bash
mkdir -p ~/.config/systemd/user
cp ~/tele-status/deploy/systemd/* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now tele-status-light.timer tele-status-full.timer
systemctl --user enable --now tele-status-remote.timer    # only with the REMOTE_ settings filled in
sudo loginctl enable-linger "$USER"                        # keep the timers running while logged out
```

The tests need nothing installed:

```bash
python3 -m unittest discover -s tests
```

## Deploy the API

```bash
cd worker
pnpm install
pnpm wrangler d1 create tele-status        # put the printed database_id in wrangler.jsonc
pnpm db:remote                             # create the tables
pnpm wrangler secret put INGEST_TOKEN      # the same value as TELE_STATUS_TOKEN on the probe
pnpm typecheck
pnpm run deploy
```

For local development, put `INGEST_TOKEN=<anything>` in `worker/.dev.vars`, run `pnpm db:local` and `pnpm dev`, and open the page with `?api=http://localhost:8787`. On `localhost` the page uses that address by default.

## The browser test

Your browser measures ping, download and upload against Cloudflare in Addis Ababa, the only server here that lets a browser measure speed, then times one small request to each site. Sites abroad only allow timing, so your results show their response times but no download speed. Hetzner refuses browser requests altogether.
