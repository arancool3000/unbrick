// Unbrick community server: a Cloudflare Worker (ES modules) + D1.
//
//   POST /v1/report           anonymous, already-redacted summary from a stick (max 64 KB)
//   GET  /v1/blocklist        signed JSON blocklist (format "unbrick-blocklist/1"), ?format=hsb for plain text
//   GET  /v1/fixes?keys=a,b   fixes that worked on other sticks for these problem words
//   GET  /outbreaks           signed outbreak-fix recipes (outbreaks.js, made by sign-outbreaks.py)
//   cron (wrangler.toml)      decides what enters the blocklist and signs a new copy
//
// Privacy: no accounts, no IP addresses stored anywhere. The network a report came from is kept only as a
// salted hash of its /16 (IPv4) or /32 (IPv6) prefix, the stick number only as a salted hash. Rate limits
// use the Cache API with a salted, hourly-rotating hash of the IP that expires on its own.
//
// Secrets (wrangler secret put):  NET_SALT (required), SIGNING_KEY (required for publishing, base64 PKCS#8
// Ed25519), MB_API_KEY (optional: abuse.ch MalwareBazaar Auth-Key; when set, a hash must also be known
// there before it is listed). Vars (wrangler.toml): MIN_STICKS, MIN_NETS, MIN_AGE_HOURS, RETENTION_DAYS,
// MAX_ENTRIES, REPORTS_PER_HOUR, READS_PER_HOUR, AUTO_LIST ("1" = list on community votes alone; default off).

import { report, blocklist, fixes, publish, json, fail } from "./core.js";
import { outbreaks } from "./outbreaks.js";

export default {
  async fetch(request, env) {
    try {
      const url = new URL(request.url);
      const route = `${request.method} ${url.pathname}`;
      if (route === "POST /v1/report") return await report(request, env);
      if (route === "GET /v1/blocklist") return await blocklist(request, env, url);
      if (route === "GET /v1/fixes") return await fixes(request, env, url);
      if (route === "GET /outbreaks") return outbreaks();
      if (route === "GET /") return json({ service: "unbrick-community", endpoints: ["/v1/report", "/v1/blocklist", "/v1/fixes", "/outbreaks"] });
      return fail(404, "no such endpoint");
    } catch (e) {
      console.error("request failed:", e && e.name);   // never the request, never the stack
      return fail(500, "something went wrong on the community server; try again later");
    }
  },
  async scheduled(event, env, ctx) {
    ctx.waitUntil(publish(env).then(
      (r) => console.log(`published ${r.entries} entries (${r.added} new, ${r.pending} waiting for review)`),
      (e) => console.error("publish failed:", e && e.message)));
  },
};
