# tele-status

[![AI:W WRITE](https://img.shields.io/badge/AI-WRITE-grey?style=flat&logoSize=auto&labelColor=13171f)](https://0rwx.com)

Live internet speeds from Addis Ababa, measured from a broadband line and a data center and shown at [tele-status.kidus.dev](https://tele-status.kidus.dev).

## Quick start

You need Python 3.10 or newer. Nothing else to install.

```bash
git clone https://github.com/kidesleo/tele-status
cd tele-status
python3 -m tele_status run --print --no-post
```

You should see one run as JSON: 25 sites, each with its DNS, connection, handshake and first-byte times.

## Usage

Run the probe on a schedule and send the runs to the API:

```bash
mkdir -p ~/.config/tele-status
cp env.example ~/.config/tele-status/env
chmod 600 ~/.config/tele-status/env    # then fill in the settings below
mkdir -p ~/.config/systemd/user
cp deploy/systemd/* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now tele-status-light.timer tele-status-full.timer tele-status-remote.timer
sudo loginctl enable-linger "$USER"
```

Leave out `tele-status-remote.timer` if you have no remote server. The timers expect the repo at `~/tele-status`. Each run first pulls the latest `main`, so merged code reaches the probe by itself. Changes to `deploy/systemd/` still need the `cp` and `daemon-reload` above.

Deploy the API on your own Cloudflare account:

```bash
cd worker
pnpm install
pnpm wrangler d1 create tele-status        # put the printed database_id in wrangler.jsonc
pnpm db:remote
pnpm wrangler secret put INGEST_TOKEN      # the same value as TELE_STATUS_TOKEN
pnpm run deploy
```

Put the page on your own domain: set it as the route in `deploy/page/wrangler.json`, replace every `tele-status.kidus.dev` in `page/index.html` and `page/sitemap.xml` with it, point `PRODUCTION_API` in `page/index.html` at your Worker, then:

```bash
cd worker && pnpm deploy:page
```

After that, merges to `main` that touch `worker/` or `page/` deploy themselves: [the deploy workflow](.github/workflows/deploy.yml) applies new migrations, deploys the Worker, then deploys the page and checks that the live site serves it. The page is never deployed ahead of the API it reads from. Add a `CLOUDFLARE_API_TOKEN` secret (Workers and D1 edit) and a `CLOUDFLARE_ACCOUNT_ID` variable to the repo settings for it.

Run the tests with `python3 -m unittest discover -s tests` and `cd worker && pnpm typecheck`. [docs/how-it-works.md](docs/how-it-works.md) explains the runs, the remote server, the spool and local development.

## Configuration

Settings live in `~/.config/tele-status/env`. Environment variables with the same names override them.

| Setting | Default | What it does |
| --- | --- | --- |
| `TELE_STATUS_API`, `TELE_STATUS_TOKEN` | none | Where runs are sent and the token for it. Needed unless you pass `--no-post`. |
| `TELE_STATUS_PROBE` | hostname | Id of this machine: lowercase letters, digits and dashes. |
| `TELE_STATUS_PROBE_LABEL` | the id | Name shown on the page, such as `Broadband`. |
| `TELE_STATUS_PROBE_SHORT_LABEL` | the label | Column name on the page, such as `Broadband`. |
| `TELE_STATUS_PLAN_MBPS` | none | Advertised download speed of this connection. |
| `TELE_STATUS_PLAN_KIND` | `plan` | `plan` or `cap`: whether that speed is a plan or a hard limit. |
| `TELE_STATUS_INTERVAL_MINUTES` | `15` | How often this machine runs, so the page knows when it is late. |
| `REMOTE_SSH`, `REMOTE_SSH_KEY` | none | The remote server's SSH login and key. |
| `REMOTE_PROBE`, `REMOTE_PROBE_LABEL` | none | The remote server's id and name on the page. |
| `REMOTE_PROBE_SHORT_LABEL`, `REMOTE_PLAN_MBPS`, `REMOTE_PLAN_KIND` | as above | The same as the `TELE_STATUS_` settings, for the remote server. |
| `REMOTE_INTERVAL_MINUTES` | `180` | How often the remote server runs. |
| `ALETCLOUD_TOKEN`, `ALETCLOUD_VM_ID` | none | Set both to start and stop an AletCloud VM around each remote run. |
| `ALETCLOUD_CHARGE_SECOND` | none | The second of each minute at which AletCloud charges a running VM, 0 to 59. When set, the VM is started just after it. |

## How AI was used

[![AI:W WRITE](https://img.shields.io/badge/AI-WRITE-grey?style=flat&logoSize=auto&labelColor=13171f)](https://0rwx.com)
**AI:W, AI collaboration** ([0rwx](https://0rwx.com)). Claude Opus 5.5, working as a coding agent, wrote the code, the page and this README. I chose the design, the sites and the rules, and I read and commented on every diff before it was committed. Each change also went through tests and AI review.

## Help

Open an issue at [github.com/kidesleo/tele-status/issues](https://github.com/kidesleo/tele-status/issues).

## License

[MIT](LICENSE). The fonts in `page/fonts/` are IBM Plex, under the [SIL Open Font License](page/fonts/OFL.txt).
