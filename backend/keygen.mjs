// Make the community signing key pair, locally. Nothing is sent anywhere.
//   node keygen.mjs
// Prints:
//   SIGNING_KEY  base64 PKCS#8 private key  -> `wrangler secret put SIGNING_KEY` (paste it), then forget it
//   PUBLIC_KEY   64 hex characters          -> ScanAndFix/community.py PUBLIC_KEYS
// Keep an offline backup of the private key (a password manager). Losing it means shipping a new public key.
const { privateKey, publicKey } = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
const pk8 = new Uint8Array(await crypto.subtle.exportKey("pkcs8", privateKey));
const raw = new Uint8Array(await crypto.subtle.exportKey("raw", publicKey));
console.log("SIGNING_KEY=" + Buffer.from(pk8).toString("base64"));
console.log("PUBLIC_KEY=" + Buffer.from(raw).toString("hex"));
