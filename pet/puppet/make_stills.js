// The pictures stash.js shows where a computer can't draw him: ScanAndFix/stash/still-*.png, taken from stash.js itself.
//   node make_stills.js        needs playwright; run it after make_layers.py
const http = require("http"), fs = require("fs"), path = require("path"), {chromium} = require("playwright"), root = path.join(__dirname, "..", "..", "ScanAndFix");
(async () => {
  const web = http.createServer((q, r) => { const f = path.join(root, path.normalize(new URL(q.url, "http://x").pathname)); if (f === root + path.sep) return r.end('<div id="b" style="width:321px;height:366px"></div><script src="/stash.js"></script>'); fs.readFile(f, (e, d) => { r.statusCode = e ? 404 : 200; r.end(d); }); }).listen(0, "127.0.0.1");
  const browser = await chromium.launch({args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]}), page = await browser.newPage({viewport: {width: 600, height: 600}});
  await page.goto("http://127.0.0.1:" + web.address().port + "/"); await page.evaluate(() => Stash.mount(document.getElementById("b"), {manual: true, seed: 5}));
  for (const mood of ["idle", "working", "happy", "worried"]) fs.writeFileSync(path.join(root, "stash", "still-" + mood + ".png"), Buffer.from(await page.evaluate(m => { const s = Stash._puppet; s.setLimit(900); s.still(m); return s.canvas.toDataURL(); }, mood).then(d => d.split(",")[1]), "base64"));
  await browser.close(); web.close();
})();
