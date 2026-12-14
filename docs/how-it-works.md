# How tele-status works

```
broadband server ──┐                                    ┌── tele-status.kidus.dev
                   ├─ POST /api/runs ─► Worker + D1 ◄───┤      (page/index.html)
remote server ─────┘  (sent by the broadband server)    └── GET /api/latest, /api/history
```

| Path | What it is |
| --- | --- |
| `tele_status/` | The probe. Python 3.10+ standard library only, nothing to install. |
| `tele_status/targets.py` | The 25 sites, with where they are and which group the page shows them in. Edit this to add or change a site. |
| `.github/workflows/` | When a merge to `main` changes `worker/` or `page/`: applies migrations, deploys the Worker, deploys the page, then checks that the live site serves that commit's page. A failed step stops the ones after it. |
| `worker/` | Cloudflare Worker (TypeScript) that stores the runs and serves them to the page. The database tables are built by the files in `worker/migrations/`: the deploy workflow applies new ones before it deploys, or run `pnpm db:remote` by hand before `pnpm run deploy`. |
| `page/` | The status page and browser speed test in one HTML file, plus its fonts, icons and sitemap. No build step. |
| `deploy/page/` | Cloudflare settings for the page: every file in `page/` is served as it is, from the domain named there. |
| `deploy/systemd/` | User timers that run the probe on the broadband server. Each run pulls `main` first and carries on with the code it has if the pull fails. |
| `tests/` | Tests for the remote server rules, the spool and the settings checks. |

## Runs

A **light run** (every 15 minutes) sends one small request to each site, one site at a time so no check slows another. A site that has not answered within 2 seconds keeps waiting while the next one starts. It records the DNS lookup, connection, encryption handshake and wait for the first byte; the response time is their sum. It also sends ten pings each to 1.1.1.1 and 8.8.8.8. It uses well under 1 MB.

A **full run** (every 3 hours, in place of that quarter hour's light run) adds an 8-second download from each site that has a test file, on one connection. Cloudflare in Addis Ababa gets an 8-second download and an 8-second upload, each on four connections at once, because that pair measures the line itself.

The first 4 seconds of every transfer are a warm-up and are left out of the speed. A connection takes time to reach full speed, and a line can run above its plan for its first seconds: a 50 Mbit/s Ethio Telecom line moves about 95 Mbit/s for two to three seconds before it settles. The fastest second of the warm-up is stored on its own as the burst speed. A file that ends before the 8 seconds are up is requested again on the same connection.

A full run on a 50 Mbit/s line moves about 350 MB when the sites abroad are in their usual state, and up to about 700 MB if every site ran at the full line speed. Eight full runs a day come to roughly 3 GB.

A **remote run** (every 3 hours, seven minutes after the broadband full run) is a full run on the remote server. The broadband server packs the probe into one file, sends it over SSH, runs it there and deletes it. The remote server needs only Python and always runs the broadband server's version.

## The remote server

`REMOTE_SSH` says which server. If `ALETCLOUD_TOKEN` and `ALETCLOUD_VM_ID` are set, it is an AletCloud VM that stays off between runs:

- The probe starts it only when it is fully stopped. A VM that is starting or stopping is waited out, never taken over.
- The probe stops it afterwards only if this run started it, even when the measurement fails.
- The run is saved before the stop, so a failed stop cannot lose it.
- `remote-cleanup`, run after every broadband run, stops a VM that an earlier run left on after a crash or power cut.
- A start request that AletCloud never answers can still take effect minutes later. `remote-cleanup` keeps checking for half an hour after one and stops the VM if it came up.

AletCloud charges a running VM once a minute, always at the same second, and counts it as running from the moment the start request is answered, 11 to 17 seconds after it is sent. If `ALETCLOUD_CHARGE_SECOND` is set, the probe waits up to a minute and sends the start 9 seconds before that second, so the answer lands just after a charge. A run that keeps the VM on for under three minutes then pays for two minutes, not three. To find the second, look at the times of the per-minute usage deductions in the account's transaction history. A shutdown from inside the VM does not stop the charge: AletCloud boots it again within seconds.

## The spool

Every run is written to `~/.local/state/tele-status/spool` first and deleted once the API has it. Runs made during an outage go out with the next successful one. To send waiting runs by hand, run `python3 -m tele_status flush`. A run the API refuses for good moves to `spool/rejected/`, so it cannot hold up the rest. The spool is state, not cache: unsent runs must survive a reboot.

## Local development

Try the probe without sending anything:

```bash
python3 -m tele_status run --print --no-post           # a light run
python3 -m tele_status run --full --print --no-post    # a full run
python3 -m tele_status remote --print --no-post        # a run on the remote server
```

Run the Worker on your machine. `pnpm dev` keeps running:

```bash
cd worker
pnpm install
echo "INGEST_TOKEN=local-dev-token" > .dev.vars
pnpm db:local
pnpm dev                                # the API on http://localhost:8787
```

In a second terminal, serve the page:

```bash
cd page
python3 -m http.server 8790
```

Open http://localhost:8790. On `localhost` the page reads from `http://localhost:8787`. Add `?api=<address>` to read from another API.

## Ratings

Results are rated against published limits:

- [web.dev's time to first byte guidance](https://web.dev/articles/ttfb): fast within 0.8 s, very slow over 1.8 s.
- [YouTube's recommended speeds](https://support.google.com/youtube/answer/78358): fast from 5 Mbit/s, very slow under 1.1 Mbit/s.

## Privacy

No IP address is stored. Each run records only which Cloudflare data center and country it reached Cloudflare through. Runs are kept for good. The browser test's results never leave the visitor's browser.

## The browser test

Your browser measures ping, download and upload against Cloudflare in Addis Ababa. Download and upload follow the full run's rule: 8 seconds each, the first 4 left out. While they run, the page draws the speed second by second, so a burst at the start is visible. That is the only server here that lets a browser measure speed. Then it times one small request to each site. Sites abroad only allow timing, so your results show their response times but no download speed. Hetzner refuses browser requests altogether.
