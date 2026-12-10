const PROBE_ID = /^[a-z0-9][a-z0-9-]{0,31}$/;
const TARGET_ID = /^[a-z0-9][a-z0-9-]{0,31}$/;
const SCOPE = /^[a-z][a-z-]{0,31}$/;
const ISO_SECOND = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/;
const MAX_BODY_BYTES = 64 * 1024;
const MAX_HISTORY_HOURS = 24 * 7;
const LATEST_LOOKBACK_DAYS = 30;
const PLAN_KINDS = ["plan", "cap"] as const;
const RUN_KINDS = ["light", "full"] as const;

type PlanKind = (typeof PLAN_KINDS)[number];
type RunKind = (typeof RUN_KINDS)[number];

interface IncomingTransfer {
  mbps?: unknown;
  burst_mbps?: unknown;
  bytes?: unknown;
  error?: unknown;
}

interface IncomingCheck {
  target: string;
  ok?: unknown;
  status?: unknown;
  dns_ms?: unknown;
  connect_ms?: unknown;
  tls_ms?: unknown;
  ttfb_ms?: unknown;
  response_ms?: unknown;
  total_ms?: unknown;
  error?: unknown;
  download?: IncomingTransfer | null;
}

interface IncomingTarget {
  id?: unknown;
  name?: unknown;
  place?: unknown;
  scope?: unknown;
  group?: unknown;
  lon?: unknown;
  lat?: unknown;
  sort?: unknown;
}

interface IncomingPing {
  host?: unknown;
  sent?: unknown;
  received?: unknown;
  avg_ms?: unknown;
}

interface IncomingRun {
  run_id: string;
  probe: string;
  kind: RunKind;
  started_at: string;
  checks: IncomingCheck[];
  probe_label?: unknown;
  probe_short_label?: unknown;
  plan_mbps?: unknown;
  plan_kind?: unknown;
  interval_minutes?: unknown;
  duration_s?: unknown;
  network?: { colo?: unknown; country?: unknown } | null;
  targets?: unknown;
  ping?: unknown;
  upload?: IncomingTransfer | null;
}

interface RunRow {
  id: number;
  probe: string;
  probe_label: string;
  probe_short_label: string | null;
  plan_mbps: number | null;
  plan_kind: PlanKind | null;
  interval_minutes: number | null;
  kind: RunKind;
  started_at: string;
  duration_s: number | null;
  colo: string | null;
  ping_json: string;
  upload_mbps: number | null;
  upload_burst_mbps: number | null;
}

interface RankedRunRow extends RunRow {
  newest_overall: number;
  newest_of_kind: number;
}

interface CheckRow {
  run_id: number;
  target: string;
  ok: number;
  status: number | null;
  dns_ms: number | null;
  connect_ms: number | null;
  tls_ms: number | null;
  ttfb_ms: number | null;
  response_ms: number | null;
  total_ms: number | null;
  error: string | null;
  download_mbps: number | null;
  download_burst_mbps: number | null;
  download_error: string | null;
}

interface TargetRow {
  id: string;
  name: string;
  place: string;
  scope: string;
  group: string | null;
  lon: number | null;
  lat: number | null;
  sort: number;
}

interface Ping {
  host: string | null;
  sent: number | null;
  received: number | null;
  avg_ms: number | null;
}

interface ShapedRun {
  started_at: string;
  kind: RunKind;
  colo: string | null;
  duration_s: number | null;
  ping: Ping[];
  upload_mbps: number | null;
  upload_burst_mbps: number | null;
  checks: Record<string, Omit<CheckRow, "run_id" | "target" | "ok"> & { ok: boolean }>;
}

interface ProbeSummary {
  probe: string;
  label: string;
  short_label: string | null;
  plan_mbps: number | null;
  plan_kind: PlanKind | null;
  interval_minutes: number | null;
  latest: ShapedRun | null;
  latest_full: ShapedRun | null;
  runs_24h: number;
}

class RequestError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export default {
  async fetch(request, env): Promise<Response> {
    const url = new URL(request.url);
    try {
      if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: corsHeaders() });
      if (url.pathname === "/api/runs" && request.method === "POST") return await ingestRun(request, env);
      if (url.pathname === "/api/latest" && request.method === "GET") return await latest(env);
      if (url.pathname === "/api/history" && request.method === "GET") return await history(url, env);
      return json({ error: "not found" }, 404);
    } catch (error) {
      if (error instanceof RequestError) return json({ error: error.message }, error.status);
      console.error(error);
      return json({ error: "internal error" }, 500);
    }
  },
} satisfies ExportedHandler<Env>;

function corsHeaders(): Record<string, string> {
  return {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
  };
}

function json(body: unknown, status = 200, extraHeaders: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...corsHeaders(), ...extraHeaders },
  });
}

function isoSecondsAgo(seconds: number): string {
  return new Date(Date.now() - seconds * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
}

async function tokenMatches(request: Request, env: Env): Promise<boolean> {
  const header = request.headers.get("Authorization") ?? "";
  const presented = new TextEncoder().encode(header.replace(/^Bearer\s+/i, ""));
  const expected = new TextEncoder().encode(env.INGEST_TOKEN ?? "");
  if (!env.INGEST_TOKEN || presented.byteLength !== expected.byteLength) return false;
  return crypto.subtle.timingSafeEqual(presented, expected);
}

function numberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function responseMs(check: IncomingCheck): number | null {
  let stepsMs = 0;
  for (const step of [check.dns_ms, check.connect_ms, check.tls_ms, check.ttfb_ms]) {
    const stepMs = numberOrNull(step);
    if (stepMs === null) return numberOrNull(check.response_ms);
    stepsMs += stepMs;
  }
  return Math.round(stepsMs * 10) / 10;
}

function textOrNull(value: unknown, maxLength = 160): string | null {
  return typeof value === "string" ? value.slice(0, maxLength) : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isOneOf<T extends string>(value: unknown, options: readonly T[]): value is T {
  return typeof value === "string" && (options as readonly string[]).includes(value);
}

function validateRun(body: unknown): IncomingRun {
  if (!isRecord(body)) throw new RequestError(400, "body must be a JSON object");
  if (typeof body.run_id !== "string" || body.run_id.length > 64) throw new RequestError(400, "run_id is required");
  if (typeof body.probe !== "string" || !PROBE_ID.test(body.probe)) {
    throw new RequestError(400, "probe must be lowercase letters, digits and dashes");
  }
  if (!isOneOf(body.kind, RUN_KINDS)) throw new RequestError(400, "kind must be light or full");
  if (typeof body.started_at !== "string" || !ISO_SECOND.test(body.started_at)) {
    throw new RequestError(400, "started_at must look like 2026-12-09T10:00:00Z");
  }
  if (!Array.isArray(body.checks) || body.checks.length === 0 || body.checks.length > 50) {
    throw new RequestError(400, "checks must be a list of 1 to 50 items");
  }
  const seen = new Set<string>();
  for (const check of body.checks) {
    if (!isRecord(check) || typeof check.target !== "string" || !TARGET_ID.test(check.target)) {
      throw new RequestError(400, "every check needs a valid target id");
    }
    if (seen.has(check.target)) throw new RequestError(400, `target ${check.target} is checked twice`);
    seen.add(check.target);
  }
  return body as unknown as IncomingRun;
}

function pingsOf(value: unknown): Ping[] {
  return (Array.isArray(value) ? value : []).slice(0, 5).map((ping: IncomingPing) => ({
    host: textOrNull(ping?.host, 64),
    sent: numberOrNull(ping?.sent),
    received: numberOrNull(ping?.received),
    avg_ms: numberOrNull(ping?.avg_ms),
  }));
}

async function ingestRun(request: Request, env: Env): Promise<Response> {
  if (!(await tokenMatches(request, env))) throw new RequestError(401, "invalid token");
  const raw = await request.text();
  if (raw.length > MAX_BODY_BYTES) throw new RequestError(413, "run is too large");
  let body: unknown;
  try {
    body = JSON.parse(raw);
  } catch {
    throw new RequestError(400, "body is not valid JSON");
  }
  const run = validateRun(body);

  const statements: D1PreparedStatement[] = [
    env.DB.prepare(
      `INSERT INTO runs (run_uuid, probe, probe_label, probe_short_label, plan_mbps, plan_kind, interval_minutes, kind,
                         started_at, received_at, duration_s, colo, country, ping_json, upload_mbps, upload_burst_mbps,
                         upload_error)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT (run_uuid) DO NOTHING`,
    ).bind(
      run.run_id,
      run.probe,
      textOrNull(run.probe_label, 60) ?? run.probe,
      textOrNull(run.probe_short_label, 24),
      numberOrNull(run.plan_mbps),
      isOneOf(run.plan_kind, PLAN_KINDS) ? run.plan_kind : null,
      Number.isInteger(run.interval_minutes) && (run.interval_minutes as number) > 0 ? run.interval_minutes : null,
      run.kind,
      run.started_at,
      isoSecondsAgo(0),
      numberOrNull(run.duration_s),
      textOrNull(run.network?.colo, 8),
      textOrNull(run.network?.country, 4),
      JSON.stringify(pingsOf(run.ping)),
      numberOrNull(run.upload?.mbps),
      numberOrNull(run.upload?.burst_mbps),
      textOrNull(run.upload?.error),
    ),
  ];
  for (const target of (Array.isArray(run.targets) ? run.targets : []).slice(0, 50) as IncomingTarget[]) {
    if (typeof target?.id !== "string" || !TARGET_ID.test(target.id)) continue;
    if (typeof target.scope !== "string" || !SCOPE.test(target.scope)) continue;
    statements.push(
      env.DB.prepare(
        `INSERT INTO targets (id, name, place, scope, target_group, lon, lat, sort) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT (id) DO UPDATE SET name = excluded.name, place = excluded.place, scope = excluded.scope,
                                       target_group = excluded.target_group,
                                       lon = excluded.lon, lat = excluded.lat, sort = excluded.sort`,
      ).bind(
        target.id,
        textOrNull(target.name, 60) ?? target.id,
        textOrNull(target.place, 60) ?? "",
        target.scope,
        typeof target.group === "string" && SCOPE.test(target.group) ? target.group : null,
        numberOrNull(target.lon),
        numberOrNull(target.lat),
        numberOrNull(target.sort) ?? 99,
      ),
    );
  }
  for (const check of run.checks) {
    statements.push(
      env.DB.prepare(
        `INSERT INTO checks (run_id, target, ok, status, dns_ms, connect_ms, tls_ms, ttfb_ms, response_ms, total_ms,
                             error, download_mbps, download_burst_mbps, download_bytes, download_error)
         SELECT id, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ? FROM runs WHERE run_uuid = ?
         ON CONFLICT (run_id, target) DO NOTHING`,
      ).bind(
        check.target,
        check.ok ? 1 : 0,
        numberOrNull(check.status),
        numberOrNull(check.dns_ms),
        numberOrNull(check.connect_ms),
        numberOrNull(check.tls_ms),
        numberOrNull(check.ttfb_ms),
        responseMs(check),
        numberOrNull(check.total_ms),
        textOrNull(check.error),
        numberOrNull(check.download?.mbps),
        numberOrNull(check.download?.burst_mbps),
        numberOrNull(check.download?.bytes),
        textOrNull(check.download?.error),
        run.run_id,
      ),
    );
  }
  const [runInsert] = await env.DB.batch(statements);
  if (!runInsert || runInsert.meta.changes === 0) return json({ duplicate: true }, 200);
  return json({ stored: true }, 201);
}

function sortProbes(probes: ProbeSummary[]): ProbeSummary[] {
  const interval = (probe: ProbeSummary) => probe.interval_minutes ?? Infinity;
  return probes.sort((a, b) => interval(a) - interval(b) || a.probe.localeCompare(b.probe));
}

function shapeRun(row: RunRow, checkRows: CheckRow[]): ShapedRun {
  const checks: ShapedRun["checks"] = {};
  for (const { run_id: _runId, target, ok, ...measured } of checkRows) checks[target] = { ...measured, ok: ok === 1 };
  return {
    started_at: row.started_at,
    kind: row.kind,
    colo: row.colo,
    duration_s: row.duration_s,
    ping: JSON.parse(row.ping_json) as Ping[],
    upload_mbps: row.upload_mbps,
    upload_burst_mbps: row.upload_burst_mbps,
    checks,
  };
}

async function latest(env: Env): Promise<Response> {
  const [targets, latestRuns, counts] = await env.DB.batch<unknown>([
    env.DB.prepare("SELECT id, name, place, scope, target_group AS \"group\", lon, lat, sort FROM targets ORDER BY sort, id"),
    env.DB.prepare(
      `WITH ranked AS (
         SELECT runs.*,
                ROW_NUMBER() OVER (PARTITION BY probe ORDER BY started_at DESC) AS newest_overall,
                ROW_NUMBER() OVER (PARTITION BY probe, kind ORDER BY started_at DESC) AS newest_of_kind
         FROM runs WHERE started_at > ?)
       SELECT * FROM ranked WHERE newest_overall = 1 OR (kind = 'full' AND newest_of_kind = 1)`,
    ).bind(isoSecondsAgo(LATEST_LOOKBACK_DAYS * 24 * 3600)),
    env.DB.prepare("SELECT probe, COUNT(*) AS runs_24h FROM runs WHERE started_at > ? GROUP BY probe").bind(
      isoSecondsAgo(24 * 3600),
    ),
  ]);
  const runRows = (latestRuns?.results ?? []) as RankedRunRow[];
  const runIds = runRows.map((row) => row.id);
  const checkRows = runIds.length
    ? (
        await env.DB.prepare(`SELECT * FROM checks WHERE run_id IN (${runIds.map(() => "?").join(",")})`)
          .bind(...runIds)
          .all<CheckRow>()
      ).results
    : [];
  const checksByRun = Map.groupBy(checkRows, (check) => check.run_id);
  const runsLast24h = new Map(
    ((counts?.results ?? []) as { probe: string; runs_24h: number }[]).map((row) => [row.probe, row.runs_24h]),
  );

  const probes = new Map<string, ProbeSummary>();
  for (const row of runRows) {
    const entry: ProbeSummary = probes.get(row.probe) ?? {
      probe: row.probe,
      label: row.probe_label,
      short_label: null,
      plan_mbps: null,
      plan_kind: null,
      interval_minutes: null,
      latest: null,
      latest_full: null,
      runs_24h: runsLast24h.get(row.probe) ?? 0,
    };
    const shaped = shapeRun(row, checksByRun.get(row.id) ?? []);
    if (row.newest_overall === 1) {
      Object.assign(entry, {
        latest: shaped,
        label: row.probe_label,
        short_label: row.probe_short_label,
        plan_mbps: row.plan_mbps,
        plan_kind: row.plan_kind,
        interval_minutes: row.interval_minutes,
      });
    }
    if (row.kind === "full" && row.newest_of_kind === 1) entry.latest_full = shaped;
    probes.set(row.probe, entry);
  }

  return json(
    {
      generated_at: isoSecondsAgo(0),
      targets: (targets?.results ?? []) as TargetRow[],
      probes: sortProbes([...probes.values()]),
    },
    200,
    { "Cache-Control": "public, max-age=30" },
  );
}

async function history(url: URL, env: Env): Promise<Response> {
  const probe = url.searchParams.get("probe") ?? "";
  if (!PROBE_ID.test(probe)) throw new RequestError(400, "probe is required");
  const hours = Math.min(Math.max(Number(url.searchParams.get("hours")) || 24, 1), MAX_HISTORY_HOURS);
  const since = isoSecondsAgo(hours * 3600);
  const [runs, checks] = await env.DB.batch<unknown>([
    env.DB.prepare(
      `SELECT id, started_at, kind, ping_json, upload_mbps, upload_burst_mbps FROM runs
       WHERE probe = ? AND started_at > ? ORDER BY started_at`,
    ).bind(probe, since),
    env.DB.prepare(
      `SELECT checks.run_id, checks.target, checks.ok, checks.response_ms, checks.download_mbps,
              checks.download_burst_mbps
       FROM checks JOIN runs ON runs.id = checks.run_id
       WHERE runs.probe = ? AND runs.started_at > ?`,
    ).bind(probe, since),
  ]);
  type HistoryRun = Pick<RunRow, "id" | "started_at" | "kind" | "ping_json" | "upload_mbps" | "upload_burst_mbps">;
  type HistoryCheck = Pick<CheckRow, "run_id" | "target" | "ok" | "response_ms" | "download_mbps" | "download_burst_mbps">;
  const checksByRun = Map.groupBy((checks?.results ?? []) as HistoryCheck[], (check) => check.run_id);
  return json(
    {
      probe,
      hours,
      runs: ((runs?.results ?? []) as HistoryRun[]).map((run) => ({
        started_at: run.started_at,
        kind: run.kind,
        ping: JSON.parse(run.ping_json) as Ping[],
        upload_mbps: run.upload_mbps,
        upload_burst_mbps: run.upload_burst_mbps,
        checks: Object.fromEntries(
          (checksByRun.get(run.id) ?? []).map((check) => [
            check.target,
            {
              ok: check.ok === 1,
              response_ms: check.response_ms,
              download_mbps: check.download_mbps,
              download_burst_mbps: check.download_burst_mbps,
            },
          ]),
        ),
      })),
    },
    200,
    { "Cache-Control": "public, max-age=60" },
  );
}
