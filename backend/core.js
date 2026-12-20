// Unbrick community server: the logic. worker.js is the entry point; this file has no side effects.
const FORMAT = "unbrick-blocklist/1";
const MAX_BODY = 64 * 1024;
const SHA_RE = /^[0-9a-f]{64}$/;
const STICK_RE = /^[0-9a-f]{32}$/;
const KEY_RE = /^[a-z][a-z0-9_.-]{3,31}$/;
const SIG_RE = /^[A-Za-z0-9][A-Za-z0-9 ._:\/()+-]{0,79}$/;
const PLATFORM_RE = /^(windows|mac|linux|pi|other)(-(x86_64|amd64|arm64|aarch64|armv7l|armv6l|i686|x86))?$/;
const RESULTS = new Set(["yes", "no", "partly"]);

// Anything matching one of these is treated as personal data or file contents, and the whole report is refused.
const PERSONAL = [
  [/[\x00-\x1f\x7f]|[^\x00-\x7e]/, "control or non-ASCII characters (looks like file contents)"],
  [/[A-Za-z0-9._%+-]+@(?!\S*\.(service|socket|timer|mount|target|path|slice)\b)[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}\b/, "an email address"],
  [/\b(?:\d{1,3}\.){3}\d{1,3}\b/, "an IP address"],
  [/\b(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{0,4}\b/i, "an IPv6 address"],
  [/\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b/i, "a MAC address"],
  [/\/Users\/|\/home\/|\/root\/|\\Users\\|\\Documents and Settings\\|~\/|%USERPROFILE%|\$HOME/i, "a home folder path"],
  [/[0-9a-f]{24,}/i, "a long ID or hash outside the file list"],
  [/[A-Za-z0-9+\/_=-]{32,}/, "a long token or encoded data"],
  [/sk-[A-Za-z0-9]|gh[pousr]_|github_pat_|xox[abpr]-|AKIA[0-9A-Z]{8}|AIza|-----BEGIN|bearer\s|passw(or)?d\s*[=:]|api[_-]?key\s*[=:]|token\s*[=:]|secret\s*[=:]/i, "a password, key or token"],
  [/\+?\d[\d ().-]{8,}\d/, "a phone or long ID number"],
  [/\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{12,}\b/, "a serial number"],
  [/https?:\/\/\S*[?@#]/i, "a web address with private parts"],
  // owner-named places and secrets given as plain words (found by adversarial testing)
  [/\/media\/|\/run\/media\/|\/Volumes\/|\/mnt\/[^\s\/]|\/var\/mobile\/|\\\\[A-Za-z0-9]/i, "a removable drive, network share or user path"],
  [/\bpass(word|wd|phrase)?\s+\S|\bpsk\b|\bwpa-?psk\b|\buser(name)?=|\bnet\s+user\b|\bpasswd\s+\S|\bchpasswd\b/i, "a password or account name"],
  [/\bwifi\s+connect\b|setairportnetwork|\bssid\b|\bwlan\s+connect\b|netsh\s+wlan/i, "a Wi-Fi network name"],
  [/ComputerName|LocalHostName|HostName\s|hostnamectl\s+set|\.local\b|\.lan\b|\.home\b/i, "a computer name"],
];

// Fix steps are shown to people on other computers. Anything that downloads and runs code, hides a
// command, or erases or opens up a disk or the system is refused, whoever says it worked.
const DANGER = /\b(curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod|invoke-expression|iex|eval|downloadstring|downloadfile|bitsadmin|certutil|mshta|regsvr32|rundll32|nc|ncat|netcat|start-bitstransfer)\b|base64|frombase64|\|\s*(sudo\s+)?(ba|z|da|k|c|tc|fi)?sh\b|\b(ba|z|da)?sh\s+-c\b|\b(python[0-9.]*|perl|ruby|node|php|osascript)\s+-[ce]\b|\s-e(nc|ncodedcommand)?\s+[A-Za-z0-9+\/=]{8,}|\bdd\b[^|;&]*\bof=|\b(mkfs|wipefs|shred|fdisk|sfdisk|parted|sgdisk|gdisk|diskpart|blkdiscard|srm)\b|\bformat\s+[a-z]:|diskutil\s+(erase|zero|secureErase|partition|reformat|apfs\s+delete)|\brm\s+(-\S+\s+)*(\/|\/\*|\*|~|\.\.?)(\s|$)|--no-preserve-root|\bchmod\s+(-\S+\s+)*[0-7]*7[0-7]{2}\b|\bchown\s+-R\b|>\s*\/dev\/(sd|nvme|disk|mmcblk|hd)|\bcrontab\b|\/etc\/(sudoers|passwd|shadow|hosts)|\bvisudo\b|setenforce\s+0|csrutil\s+disable|spctl\s+--master-disable|(Set|Add)-MpPreference|DisableAntiSpyware|\bufw\s+disable|iptables\s+-F|\bbcdedit\b|\bvssadmin\b|\bcipher\s+\/w|\breg\s+(add|delete)|Remove-Item\s+.*-Recurse/i;

export function dangerous(steps) {
  return DANGER.test(steps);
}

export function personal(s) {
  for (const [re, what] of PERSONAL) if (re.test(s)) return what;
  return null;
}

export const json = (obj, status = 200, extra = {}) =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "X-Content-Type-Options": "nosniff", ...extra },
  });
export const fail = (status, error) => json({ error }, status, { "Cache-Control": "no-store" });
const int = (v, d) => (Number.isFinite(parseInt(v, 10)) ? parseInt(v, 10) : d);
const enc = new TextEncoder();

async function sha256hex(text) {
  const d = await crypto.subtle.digest("SHA-256", enc.encode(text));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
const b64 = (bytes) => {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
};
const unb64 = (s) => Uint8Array.from(atob(s.replace(/\s+/g, "")), (c) => c.charCodeAt(0));

// ---------------------------------------------------------------- networks, never stored as such
export function networkPrefix(ip) {
  if (!ip) return null;
  const v4 = ip.match(/^(\d{1,3})\.(\d{1,3})\.\d{1,3}\.\d{1,3}$/);
  if (v4) return `v4:${+v4[1]}.${+v4[2]}`;
  const mapped = ip.match(/^::ffff:(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})$/i);
  if (mapped) return networkPrefix(mapped[1]);
  if (!ip.includes(":")) return null;
  const [head, tail = ""] = ip.toLowerCase().split("::");
  const h = head ? head.split(":") : [];
  const t = tail ? tail.split(":") : [];
  const groups = ip.includes("::") ? [...h, ...Array(Math.max(0, 8 - h.length - t.length)).fill("0"), ...t] : h;
  if (groups.length !== 8 || !groups.every((g) => /^[0-9a-f]{1,4}$/.test(g))) return null;
  return `v6:${parseInt(groups[0], 16)}:${parseInt(groups[1], 16)}`;   // the /32
}

// An IPv6 user normally holds a whole /64, so limits count the /64, not the single address.
export function rateKey(ip) {
  if (!ip.includes(":") || /^::ffff:\d/i.test(ip)) return ip;
  const [head, tail = ""] = ip.toLowerCase().split("::");
  const h = head ? head.split(":") : [];
  const t = tail ? tail.split(":") : [];
  const g = ip.includes("::") ? [...h, ...Array(Math.max(0, 8 - h.length - t.length)).fill("0"), ...t] : h;
  return g.length === 8 ? "v6:" + g.slice(0, 4).map((x) => parseInt(x, 16) || 0).join(":") : ip;
}

async function rateLimited(request, env, bucket, limit) {
  if (typeof caches === "undefined" || !caches.default) return false;   // no cache: no limit (workers.dev)
  try {
    const ip = rateKey(request.headers.get("CF-Connecting-IP") || "none");
    const hour = Math.floor(Date.now() / 3600000);
    const id = await sha256hex(`${env.NET_SALT}|rl|${bucket}|${hour}|${ip}`);
    const key = new Request(`https://rate-limit.invalid/${id}`);
    const hit = await caches.default.match(key);
    const n = hit ? int(await hit.text(), 0) : 0;
    if (n >= limit) return true;
    await caches.default.put(key, new Response(String(n + 1), { headers: { "Cache-Control": "max-age=3600" } }));
  } catch (e) {
    // the limiter must never break the service
  }
  return false;
}

async function readBody(request) {
  if (int(request.headers.get("Content-Length"), 0) > MAX_BODY) return null;
  if (!request.body) return "";
  const reader = request.body.getReader();
  const parts = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.length;
    if (size > MAX_BODY) {
      try { await reader.cancel(); } catch (e) {}
      return null;
    }
    parts.push(value);
  }
  const all = new Uint8Array(size);
  let o = 0;
  for (const p of parts) { all.set(p, o); o += p.length; }
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(all);
  } catch (e) {
    return undefined;
  }
}

// ---------------------------------------------------------------- report validation
const isObj = (v) => v && typeof v === "object" && !Array.isArray(v);
const onlyKeys = (o, allowed) => Object.keys(o).every((k) => allowed.includes(k));
const count = (v) => Number.isInteger(v) && v >= 0 && v <= 10000;

export function validateReport(r) {
  if (!isObj(r) || !onlyKeys(r, ["v", "stick_id", "platform", "summary", "fixes", "files"])) return "unexpected fields";
  if (r.v !== 1) return "unsupported report version";
  if (typeof r.stick_id !== "string" || !STICK_RE.test(r.stick_id)) return "bad stick_id";
  if (typeof r.platform !== "string" || !PLATFORM_RE.test(r.platform)) return "bad platform";
  const s = r.summary;
  if (!isObj(s) || !onlyKeys(s, ["found", "fixed", "warnings", "keys"])) return "bad summary";
  if (!count(s.found) || !count(s.fixed) || !(s.warnings === undefined || count(s.warnings))) return "bad summary counts";
  if (!Array.isArray(s.keys) || s.keys.length > 40 || !s.keys.every((k) => typeof k === "string" && KEY_RE.test(k)))
    return "bad summary keys";
  const fixes = r.fixes === undefined ? [] : r.fixes;
  if (!Array.isArray(fixes) || fixes.length > 10) return "bad fixes";
  for (const f of fixes) {
    if (!isObj(f) || !onlyKeys(f, ["keys", "steps", "result"])) return "bad fix";
    if (!Array.isArray(f.keys) || f.keys.length < 1 || f.keys.length > 20 ||
        !f.keys.every((k) => typeof k === "string" && KEY_RE.test(k))) return "bad fix keys";
    if (typeof f.steps !== "string" || f.steps.length < 3 || f.steps.length > 300) return "bad fix steps";
    if (!RESULTS.has(f.result)) return "bad fix result";
    if (dangerous(f.steps)) return "refused: a fix step downloads and runs code, or erases or opens up the system";
  }
  const files = r.files === undefined ? [] : r.files;
  if (!Array.isArray(files) || files.length > 50) return "bad files";
  for (const f of files) {
    if (!isObj(f) || !onlyKeys(f, ["sha256", "size", "signature_or_reason"])) return "bad file entry";
    if (typeof f.sha256 !== "string" || !SHA_RE.test(f.sha256)) return "bad sha256";
    if (!Number.isInteger(f.size) || f.size <= 0 || f.size >= 2 ** 40) return "bad size";
    if (typeof f.signature_or_reason !== "string" || !SIG_RE.test(f.signature_or_reason)) return "bad signature_or_reason";
  }
  // every free-text field is checked for anything personal
  const texts = [...s.keys, ...fixes.flatMap((f) => [...f.keys, f.steps]), ...files.map((f) => f.signature_or_reason)];
  for (const t of texts) {
    const why = personal(t);
    if (why) return `refused: it seems to contain ${why}`;
  }
  return null;
}

// ---------------------------------------------------------------- POST /v1/report
export async function report(request, env) {
  if (!env.NET_SALT) return fail(503, "the community server isn't set up yet");
  if (await rateLimited(request, env, "report", int(env.REPORTS_PER_HOUR, 20)))
    return fail(429, "too many reports from this network; try again in an hour");
  const ct = request.headers.get("Content-Type") || "";
  if (!ct.toLowerCase().startsWith("application/json")) return fail(415, "send JSON");
  const text = await readBody(request);
  if (text === null) return fail(413, "report too large (64 KB at most)");
  if (text === undefined) return fail(400, "report is not valid text");
  let r;
  try { r = JSON.parse(text); } catch (e) { return fail(400, "report is not valid JSON"); }
  const bad = validateReport(r);
  if (bad) return fail(422, bad);

  const prefix = networkPrefix(request.headers.get("CF-Connecting-IP"));
  if (!prefix) return fail(400, "couldn't tell which network this came from");
  const net = (await sha256hex(`${env.NET_SALT}|net|${prefix}`)).slice(0, 32);
  const stick = (await sha256hex(`${env.NET_SALT}|stick|${r.stick_id}`)).slice(0, 32);
  const now = Date.now();
  const day = new Date(now).toISOString().slice(0, 10);
  const db = env.DB;
  const stmts = [
    db.prepare(`INSERT INTO summaries (day, platform, reports, found, fixed) VALUES (?1, ?2, 1, ?3, ?4)
                ON CONFLICT(day, platform) DO UPDATE SET reports = reports + 1, found = found + ?3, fixed = fixed + ?4`)
      .bind(day, r.platform, r.summary.found, r.summary.fixed),
  ];
  let files = 0;
  for (const f of r.files || []) {
    if (f.signature_or_reason.startsWith("Unbrick.Community.")) continue;   // never count our own list as evidence
    files++;
    stmts.push(db.prepare(`INSERT INTO file_reports (sha256, size, label, stick, net, platform, first_seen, last_seen)
                           VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?7)
                           ON CONFLICT(sha256, stick) DO UPDATE SET last_seen = ?7`)
      .bind(f.sha256, f.size, f.signature_or_reason, stick, net, r.platform, now));
  }
  for (const f of r.fixes || []) {
    const steps = f.steps.replace(/\s+/g, " ").trim();
    const id = (await sha256hex(`fix|${steps}`)).slice(0, 32);
    stmts.push(db.prepare(`INSERT OR IGNORE INTO fixes (id, steps, first_seen) VALUES (?1, ?2, ?3)`).bind(id, steps, now));
    for (const k of [...new Set(f.keys)])
      stmts.push(db.prepare(`INSERT OR IGNORE INTO fix_keys (fix, key) VALUES (?1, ?2)`).bind(id, k));
    stmts.push(db.prepare(`INSERT INTO fix_results (fix, stick, net, result, updated) VALUES (?1, ?2, ?3, ?4, ?5)
                           ON CONFLICT(fix, stick) DO UPDATE SET result = ?4, updated = ?5`)
      .bind(id, stick, net, f.result, now));
  }
  await db.batch(stmts);
  return json({ ok: true, files, fixes: (r.fixes || []).length }, 200, { "Cache-Control": "no-store" });
}

// ---------------------------------------------------------------- GET /v1/fixes
export async function fixes(request, env, url) {
  if (await rateLimited(request, env, "read", int(env.READS_PER_HOUR, 120)))
    return fail(429, "too many requests from this network; try again in an hour");
  const keys = [...new Set((url.searchParams.get("keys") || "").split(",").map((k) => k.trim()).filter(Boolean))];
  if (!keys.length || keys.length > 20 || !keys.every((k) => KEY_RE.test(k)))
    return fail(400, "keys must be 1 to 20 problem words, separated by commas");
  const minSticks = int(env.MIN_STICKS, 3), minNets = int(env.MIN_NETS, 2);
  const marks = keys.map((_, i) => `?${i + 4}`).join(",");
  const { results } = await env.DB.prepare(
    `SELECT f.steps, m.hits, s.sticks, s.nets, s.yes, s.partly
       FROM (SELECT fix, COUNT(*) AS hits FROM fix_keys WHERE key IN (${marks}) GROUP BY fix HAVING hits >= ?1) m
       JOIN fixes f ON f.id = m.fix
       JOIN (SELECT fix, COUNT(*) AS sticks, COUNT(DISTINCT net) AS nets,
                    SUM(result = 'yes') AS yes, SUM(result = 'partly') AS partly
               FROM fix_results GROUP BY fix) s ON s.fix = m.fix
      WHERE s.sticks >= ?2 AND s.nets >= ?3`)
    .bind(Math.min(2, keys.length), minSticks, minNets, ...keys).all();
  const ranked = (results || [])
    .map((x) => ({ steps: x.steps, sticks: x.sticks, fixed: x.yes, partly: x.partly, matched: x.hits,
                   score: x.hits * (x.yes + 0.5 * x.partly + 1) / (x.sticks + 2) }))
    .sort((a, b) => b.score - a.score || b.sticks - a.sticks)
    .slice(0, 5)
    .map(({ score, ...rest }) => rest);
  return json({ fixes: ranked, note: "suggestions from other sticks; never run them without checking" }, 200,
              { "Cache-Control": "public, max-age=600" });
}

// ---------------------------------------------------------------- GET /v1/blocklist
export async function blocklist(request, env, url) {
  if (await rateLimited(request, env, "read", int(env.READS_PER_HOUR, 120)))
    return fail(429, "too many requests from this network; try again in an hour");
  const row = await env.DB.prepare(`SELECT payload, signature, hsb FROM published WHERE id = 1`).first();
  if (!row) return fail(503, "the community list hasn't been published yet");
  const cache = { "Cache-Control": "public, max-age=900" };
  if (url.searchParams.get("format") === "hsb")
    return new Response(row.hsb, { headers: { "Content-Type": "text/plain; charset=utf-8", ...cache } });
  return json({ format: FORMAT, payload: b64(enc.encode(row.payload)), signature: row.signature }, 200, cache);
}

// ---------------------------------------------------------------- cron: decide and sign
async function malwareBazaar(env, sha256) {
  const now = Date.now();
  const seen = await env.DB.prepare(`SELECT status, checked FROM mb_checks WHERE sha256 = ?1`).bind(sha256).first();
  if (seen && (seen.status === "ok" || now - seen.checked < 24 * 3600000)) return seen.status === "ok";
  let status = "error";
  try {
    const res = await fetch("https://mb-api.abuse.ch/api/v1/", {
      method: "POST",
      headers: { "Auth-Key": env.MB_API_KEY, "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ query: "get_info", hash: sha256 }).toString(),
      signal: AbortSignal.timeout(10000),
    });
    if (res.ok) {
      const j = await res.json();
      status = j.query_status === "ok" ? "ok" : j.query_status === "hash_not_found" ? "not_found" : "error";
    }
  } catch (e) {
    status = "error";
  }
  if (status !== "error")
    await env.DB.prepare(`INSERT INTO mb_checks (sha256, status, checked) VALUES (?1, ?2, ?3)
                          ON CONFLICT(sha256) DO UPDATE SET status = ?2, checked = ?3`).bind(sha256, status, now).run();
  return status === "ok";
}

export async function publish(env) {
  const db = env.DB, now = Date.now();
  const keep = now - int(env.RETENTION_DAYS, 180) * 86400000;
  await db.batch([
    db.prepare(`DELETE FROM file_reports WHERE last_seen < ?1`).bind(keep),
    db.prepare(`DELETE FROM fix_results WHERE updated < ?1`).bind(keep),
    db.prepare(`DELETE FROM summaries WHERE day < ?1`).bind(new Date(keep).toISOString().slice(0, 10)),
  ]);
  const { results: cands } = await db.prepare(
    `SELECT r.sha256, r.size, COUNT(*) AS sticks, COUNT(DISTINCT r.net) AS nets, MIN(r.first_seen) AS first
       FROM file_reports r
      WHERE r.sha256 NOT IN (SELECT sha256 FROM blocklist) AND r.sha256 NOT IN (SELECT sha256 FROM overrides)
      GROUP BY r.sha256, r.size
     HAVING sticks >= ?1 AND nets >= ?2 AND first <= ?3
      ORDER BY sticks DESC LIMIT 200`)
    .bind(int(env.MIN_STICKS, 3), int(env.MIN_NETS, 2), now - int(env.MIN_AGE_HOURS, 12) * 3600000).all();
  // Community votes alone can be faked (stick numbers are free, two networks are easy) and honest
  // behaviour false alarms would be copied to every stick. So by default a hash also needs MalwareBazaar
  // (MB_API_KEY) or a maintainer 'block'. AUTO_LIST = "1" restores the community-only rule.
  const auto = String(env.AUTO_LIST || "0") === "1";
  let added = 0, checks = 0, pending = 0;
  for (const c of cands || []) {
    let source = "community";
    if (!env.MB_API_KEY && !auto) { pending++; continue; }   // waits for a maintainer decision
    if (env.MB_API_KEY) {
      if (checks++ >= 25) break;                       // stay well inside the free API allowance
      if (!(await malwareBazaar(env, c.sha256))) continue;
      source = "community+malwarebazaar";
    }
    const r = await db.prepare(`INSERT OR IGNORE INTO blocklist (sha256, size, added, source) VALUES (?1, ?2, ?3, ?4)`)
      .bind(c.sha256, c.size, now, source).run();
    added += r.meta && r.meta.changes ? r.meta.changes : 0;
  }
  // Fresh malware from MalwareBazaar (CC0 data), so every stick gets it without needing its own abuse.ch key.
  if (env.MB_API_KEY) {
    try {
      const res = await fetch("https://mb-api.abuse.ch/api/v1/", { method: "POST",
        headers: { "Auth-Key": env.MB_API_KEY, "Content-Type": "application/x-www-form-urlencoded" },
        body: new URLSearchParams({ query: "get_recent", selector: "100" }).toString() });
      const j = await res.json();
      for (const d of (j && j.data) || []) {
        const h = String(d.sha256_hash || "").toLowerCase(), size = Number(d.file_size) || 0;
        if (!/^[0-9a-f]{64}$/.test(h) || size <= 0) continue;
        const r = await db.prepare(`INSERT OR IGNORE INTO blocklist (sha256, size, added, source) VALUES (?1, ?2, ?3, 'malwarebazaar')`)
          .bind(h, size, now).run();
        added += r.meta && r.meta.changes ? r.meta.changes : 0;
      }
    } catch (e) { /* MalwareBazaar unreachable this round: the community list is still published */ }
  }
  await db.prepare(`INSERT OR IGNORE INTO blocklist (sha256, size, added, source)
                    SELECT sha256, size, ?1, 'maintainer' FROM overrides WHERE action = 'block' AND size > 0`).bind(now).run();
  const { results: rows } = await db.prepare(
    `SELECT id, sha256, size FROM blocklist
      WHERE sha256 NOT IN (SELECT sha256 FROM overrides WHERE action = 'allow')
      ORDER BY id DESC LIMIT ?1`).bind(int(env.MAX_ENTRIES, 8000)).all();
  const entries = (rows || []).reverse().map((e) => ({ id: e.id, sha256: e.sha256, size: e.size }));
  const hsb = entries.map((e) => `${e.sha256}:${e.size}:Unbrick.Community.${e.id}\n`).join("");
  const payload = JSON.stringify({ format: FORMAT, serial: now, generated: new Date(now).toISOString(),
                                   count: entries.length, entries, hsb });
  if (!env.SIGNING_KEY) throw new Error("SIGNING_KEY secret is not set; nothing published");
  const key = await crypto.subtle.importKey("pkcs8", unb64(env.SIGNING_KEY), { name: "Ed25519" }, false, ["sign"]);
  const sig = new Uint8Array(await crypto.subtle.sign({ name: "Ed25519" }, key, enc.encode(payload)));
  await db.prepare(`INSERT INTO published (id, serial, payload, signature, hsb, updated) VALUES (1, ?1, ?2, ?3, ?4, ?1)
                    ON CONFLICT(id) DO UPDATE SET serial = ?1, payload = ?2, signature = ?3, hsb = ?4, updated = ?1`)
    .bind(now, payload, b64(sig), hsb).run();
  return { added, pending, entries: entries.length, serial: now };
}

