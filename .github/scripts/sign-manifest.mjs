// Sign a file with the stick-update key (env UPDATE_SIGNING_KEY: base64 PKCS#8 Ed25519). Prints the signature as hex.
//   node sign-manifest.mjs MANIFEST.sha256 > MANIFEST.sha256.sig
import { readFileSync } from "node:fs";
const b64 = process.env.UPDATE_SIGNING_KEY;
if (!b64) { console.error("UPDATE_SIGNING_KEY is not set"); process.exit(1); }
const key = await crypto.subtle.importKey("pkcs8", Buffer.from(b64, "base64"), { name: "Ed25519" }, false, ["sign"]);
const sig = new Uint8Array(await crypto.subtle.sign({ name: "Ed25519" }, key, readFileSync(process.argv[2])));
console.log(Buffer.from(sig).toString("hex"));
