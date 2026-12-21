// GET /outbreaks: the signed outbreak-fix recipes (format "unbrick-outbreaks/1").
// outbreaks.signed.json is made offline by sign-outbreaks.py; the private key never reaches the Worker.
// Sticks verify the Ed25519 signature against the public key in ScanAndFix/outbreak.py, so this route
// only has to serve the file as it is.
import bundle from "./outbreaks.signed.json";
import { json } from "./core.js";

export function outbreaks() {
  return json(bundle, 200, { "Cache-Control": "public, max-age=900" });
}
