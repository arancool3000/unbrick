"""Stash on the app's page (ScanAndFix/stash.js): the pieces fit their sheet, and in a real browser he shows, moves, rests when
hidden, keeps still for people who ask for less movement, and leaves quietly when his pictures or the graphics are missing."""
import json, os, re, shutil, struct, subprocess, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.join(os.path.dirname(HERE), "ScanAndFix"); JS = os.path.join(APP, "stash.js")
with open(JS, encoding="utf-8") as _f: SRC = _f.read()

def png_size(p):
    with open(p, "rb") as f: return struct.unpack(">II", f.read(24)[16:24])
def jpg_size(p):
    with open(p, "rb") as f: d = f.read()
    i = 2
    while i < len(d):
        if d[i + 1] in (0xC0, 0xC1, 0xC2): h, w = struct.unpack(">HH", d[i + 5:i + 9]); return w, h
        i += 2 + struct.unpack(">H", d[i + 2:i + 4])[0]
def browser():
    """NODE_PATH for a node that has playwright, or None."""
    node = shutil.which("node")
    if not node: return None
    paths = [os.environ.get("NODE_PATH", "")]
    try: paths.append(subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, timeout=20).stdout.strip())
    except (OSError, subprocess.SubprocessError): pass
    return next((p for p in paths if p and os.path.isdir(os.path.join(p, "playwright"))), None)

class Pieces(unittest.TestCase):
    def test_sheet_and_map_agree(self):
        size = tuple(json.loads(re.search(r"SHEET = (\[\d+, \d+\])", SRC).group(1)))
        self.assertEqual(jpg_size(os.path.join(APP, "stash", "colour.jpg")), size); self.assertEqual(png_size(os.path.join(APP, "stash", "alpha.png")), size)
        self.assertTrue(all(n & (n - 1) == 0 for n in size), "WebGL 1 only shrinks sheets whose sides are powers of two")
        boxes = {k: json.loads(v) for k, v in re.findall(r"(\w+): (\[[\d,-]+\])", re.search(r"var MAP = \{(.*)\};", SRC).group(1))}; self.assertEqual(len(boxes), 16)
        for n, (x, y, w, h, _, _) in boxes.items(): self.assertTrue(0 <= x and 0 <= y and x + w <= size[0] and y + h <= size[1], n)
        L = list(boxes.items())
        for i, (n, a) in enumerate(L):
            for m, b in L[i + 1:]: self.assertFalse(a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3], f"{n} and {m} overlap")
    def test_a_finished_picture_for_every_mood(self):
        for m in ("idle", "working", "happy", "worried"): self.assertGreater(png_size(os.path.join(APP, "stash", f"still-{m}.png"))[1], 300)
    def test_never_uses_the_old_wave_with_the_loose_arm(self): self.assertNotIn("s_wave", SRC)
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_syntax(self): self.assertEqual(subprocess.run(["node", "--check", JS], capture_output=True).returncode, 0)

DRIVE = r"""
const http = require("http"), fs = require("fs"), path = require("path"), {chromium} = require("playwright"), root = process.argv[2], out = {errors: []};
let gone = null; const asked = [];
const web = http.createServer((q, r) => { const u = new URL(q.url, "http://x"); asked.push(u.pathname + u.search); if (u.pathname === "/") return r.end('<div id="a" style="width:193px;height:220px"></div><div id="b" style="width:120px;height:137px"></div><script src="/stash.js?t=key"></script>');
  if (gone && gone.test(u.pathname)) { r.statusCode = 404; return r.end(); } fs.readFile(path.join(root, path.normalize(u.pathname)), (e, d) => { r.statusCode = e ? 404 : 200; if (u.pathname.endsWith(".js")) r.setHeader("content-type", "text/javascript"); r.end(d); }); }).listen(0, "127.0.0.1");
const wait = ms => new Promise(r => setTimeout(r, ms));
async function open(args, calm) { const b = await chromium.launch({args}), p = await (await b.newContext({viewport: {width: 500, height: 500}, reducedMotion: calm ? "reduce" : "no-preference"})).newPage(); p.on("pageerror", e => out.errors.push(e.message)); await p.goto("http://127.0.0.1:" + web.address().port + "/"); return {b, p}; }
const gpu = ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"], shape = () => ["a", "b"].map(i => [...document.getElementById(i).children].map(e => e.tagName + (getComputedStyle(e).opacity > .9 ? "" : " unseen")).join());
(async () => {
  let {b, p} = await open(gpu);
  Object.assign(out, await p.evaluate(async () => {
    const o = {}, a = document.getElementById("a"), wait = ms => new Promise(r => setTimeout(r, ms)); Stash.mood("happy"); o.shown = await Stash.mount(a); const c = a.querySelector("canvas"), gl = c.getContext("webgl"), clear = gl.clear.bind(gl); let n = 0; gl.clear = m => { n++; clear(m); };
    await wait(900); o.moving = n; a.style.display = "none"; await wait(250); n = 0; await wait(500); o.hidden = n; a.style.display = ""; await wait(500); o.back = n;
    o.moved = await Stash.mount(document.getElementById("b")) && document.getElementById("b").firstChild === c && !a.firstChild; await wait(200); Stash.mood("no such mood"); Stash.unmount(); o.left = document.querySelectorAll("canvas,img").length; o.nowhere = await Stash.mount(null); return o; }));
  out.key = asked.filter(u => u.startsWith("/stash/")).every(u => u.endsWith("?t=key"));
  Object.assign(out, await p.evaluate(async () => {        // stepped by hand: is he whole in every mood, and inside his frame?
    const o = {specks: 0, clipped: 0, solid: 1, changed: {}}, u = async () => { const a = document.getElementById("a"); a.style.width = "386px"; a.style.height = "440px"; await Stash.mount(a, {manual: true, seed: 11}); Stash._puppet.setLimit(440); Stash._puppet.step(.1); return Stash._puppet; }, s = await u(), g = document.createElement("canvas"); g.width = s.canvas.width; g.height = s.canvas.height; const k = g.getContext("2d", {willReadFrequently: true}), W = g.width, H = g.height;
    const alpha = () => { k.clearRect(0, 0, W, H); k.drawImage(s.canvas, 0, 0); return k.getImageData(0, 0, W, H).data; };
    for (const m of Stash.moods) { s.mood(m); let first = null; for (let i = 0; i < 9; i++) { s.step(.37); const d = alpha(), seen = new Uint8Array(W * H), groups = []; if (!first) first = d; else { let ch = 0; for (let j = 0; j < d.length; j += 4) if (Math.abs(d[j] - first[j]) > 24) ch++; o.changed[m] = Math.max(o.changed[m] || 0, ch); }
        for (let j = 0; j < W * H; j++) if (!seen[j] && d[j * 4 + 3] > 50) { let q = [j], c = 0; seen[j] = 1; while (q.length) { const v = q.pop(); c++; for (const w of [v - 1, v + 1, v - W, v + W, v - W - 1, v - W + 1, v + W - 1, v + W + 1]) if (w >= 0 && w < W * H && !seen[w] && d[w * 4 + 3] > 50) { seen[w] = 1; q.push(w); } } groups.push(c); }
        groups.sort((x, y) => y - x); if ((groups[1] || 0) > 6) o.specks++; for (let y = 0; y < H * .9; y++) if (d[(y * W) * 4 + 3] > 60 || d[(y * W + W - 1) * 4 + 3] > 60) { o.clipped++; break; } } } return o; }));
  await b.close();
  ({b, p} = await open(gpu, true)); out.calm = await p.evaluate(async () => { const a = document.getElementById("a"); const ok = await Stash.mount(a), gl = a.querySelector("canvas").getContext("webgl"), clear = gl.clear.bind(gl); let n = 0; await new Promise(r => setTimeout(r, 300)); gl.clear = m => { n++; clear(m); }; await new Promise(r => setTimeout(r, 500)); const still = n; Stash.mood("worried"); return [ok, still, n]; });
  gone = /colour|still/; await p.reload(); out.missing = [await p.evaluate(() => Stash.mount(document.getElementById("a"))), await p.evaluate(shape)]; gone = null; await b.close();
  ({b, p} = await open(["--disable-3d-apis"])); out.plain = [await p.evaluate(async () => { const ok = await Stash.mount(document.getElementById("a")); Stash.mood("worried"); return ok; }), await p.evaluate(shape)]; await p.evaluate(() => Stash.mount(document.getElementById("b"))); out.plainMoved = await p.evaluate(shape); await b.close();
  web.close(); console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""
WHERE = browser()
@unittest.skipUnless(WHERE, "needs node with playwright")
class InABrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "drive.js")
            with open(f, "w") as h: h.write(DRIVE)
            r = subprocess.run(["node", f, APP], capture_output=True, text=True, timeout=110, env=dict(os.environ, NODE_PATH=WHERE))
        if r.returncode: raise AssertionError(r.stderr[-2000:])
        cls.o = json.loads(r.stdout.strip().splitlines()[-1])
    def test_shows_moves_and_rests(self):
        o = self.o; self.assertEqual(o["errors"], []); self.assertTrue(o["shown"]); self.assertGreater(o["moving"], 1); self.assertEqual(o["hidden"], 0, "he must cost nothing while hidden"); self.assertGreater(o["back"], 0)
        self.assertTrue(o["moved"]); self.assertEqual(o["left"], 0); self.assertFalse(o["nowhere"]); self.assertTrue(o["key"], "the page's key goes with every picture")
    def test_whole_in_every_mood(self):
        self.assertEqual(self.o["specks"], 0, "nothing may float loose from him"); self.assertEqual(self.o["clipped"], 0, "nothing may be cut off at the sides")
        for m, n in self.o["changed"].items(): self.assertGreater(n, 1000, m + " looks like a still picture")
    def test_less_movement_means_a_still_picture(self): ok, still, after = self.o["calm"]; self.assertTrue(ok); self.assertEqual(still, 0); self.assertEqual(after, 1)
    def test_missing_pictures_leave_nothing_behind(self): self.assertEqual(self.o["missing"], [False, ["", ""]])
    def test_without_graphics_a_plain_picture(self): self.assertEqual(self.o["plain"], [True, ["IMG", ""]]); self.assertEqual(self.o["plainMoved"], ["", "IMG"])
if __name__ == "__main__": unittest.main()
