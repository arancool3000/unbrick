#!/usr/bin/env python3
"""The app's page (ScanAndFix/gui.html): the answer comes first and is true, nothing is asked through browser pop-ups, a typed disk key
goes out once and stays nowhere. The page runs in a real browser (Playwright, if this computer has it) against a stand-in
server with made-up data; no tool is ever started.   python3 -m unittest tests.test_round2_app_page"""
import http.server, json, os, re, shutil, subprocess, tempfile, threading, unittest, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = open(os.path.join(ROOT, "ScanAndFix", "gui.html"), encoding="utf-8").read()


class Words(unittest.TestCase):
    def cards(self): return re.findall(r"^ \['([a-z]+)','((?:[^'\\]|\\.)*)','((?:[^'\\]|\\.)*)',(\[[^]]*\])", HTML, re.M)
    def test_every_card_is_on_one_shelf(self):
        shelves = re.search(r"const SHELVES=\[\n(.*?)\];", HTML, re.S)[1]
        on = " ".join(re.findall(r"','([a-z ]+)'\]", shelves)).split()
        self.assertEqual(sorted(on), sorted(c[0] for c in self.cards()))
    def test_cards_are_short(self):
        for i, _, text, _ in self.cards(): self.assertLess(len(text), 260, i)
    def test_undo_is_offered_where_it_is_promised(self):
        for i, _, text, buttons in self.cards():
            if re.search(r"\bUndo puts\b", text): self.assertIn("'Undo'", buttons, i)
    def test_the_real_size_test_says_it_erases(self):
        self.assertIn("Real size</b>", HTML); self.assertNotIn("Anything on it may be erased", HTML)
        self.assertIn("capacity:'Real size test: this erases everything on the drive", HTML)
        self.assertRegex(HTML, r"dtRisky\('capacity'\)[^\n]*It erases everything on the drive")
    def test_no_browser_pop_ups(self):          # the rescue screen's browser can't show them, so a button would do nothing there
        self.assertIsNone(re.search(r"(?<![\w.])(confirm|alert|prompt)\(", HTML.split("<script>", 1)[1]))
    def test_every_menu_button_has_its_name_in_words(self):
        b = re.findall(r'<button class="rb[^>]*>(.*?)</button>', HTML); self.assertGreater(len(b), 12)
        for x in b: self.assertRegex(x, r"<span>[^<]+</span>$")
    def test_plain_dashes_only(self):
        self.assertIsNone(re.search("[\u2013\u2014]", HTML))
    def test_nothing_on_the_page_looks_like_a_virus_alert(self):      # the owner met one out of nowhere and took it for a scam
        for w in ("Security Alert", "infected", "Call support", "Trojan", "viruses</b>", "Clean now"): self.assertNotIn(w, HTML)


class Stub(http.server.BaseHTTPRequestHandler):
    lines, rc, osname, runs, can, rescue, toured = [], 0, "macOS", [], {}, "", True
    def log_message(self, *a): pass
    def send(self, body, kind="application/json"):
        b = (json.dumps(body) if kind.endswith("json") else body).encode()
        self.send_response(200); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p, S = urllib.parse.urlparse(self.path).path, Stub
        if p == "/": self.send(HTML.replace("__TOKEN__", "t").replace("__OS__", S.osname).replace("__RESCUE__", S.rescue), "text/html; charset=utf-8")
        elif p == "/stream":
            out = "".join("data: " + json.dumps(l) + "\n\n" for l in S.lines) + f"event: done\ndata: {S.rc}\n\n"
            self.send(out, "text/event-stream")
        elif p == "/settings": self.send({"settings": {"auto_repair": S.rescue != "" or not S.toured, "toured": S.toured}, "can": S.can})
        elif p == "/info": self.send({"name": "Test Mac", "os": S.osname, "disk_free_gb": 38, "disk_total_gb": 251})
        elif p in ("/reports", "/drives", "/folders"): self.send([])
        elif p in ("/heal", "/update-check"): self.send({"done": True})
        else: self.send_error(404)
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}"); p = urllib.parse.urlparse(self.path).path
        if p == "/set":
            for k, v in dict(dict(lines=[], rc=0, osname="macOS", runs=[], can={}, rescue="", toured=True), **body).items(): setattr(Stub, k, v)
        if p == "/run": Stub.runs.append(body); self.send({"job": "j%d" % len(Stub.runs)}); return
        self.send({"runs": Stub.runs} if p == "/runs" else {"settings": {}, "can": Stub.can, "stopped": True})

DRIVE = r"""
const {chromium}=require('playwright'), B=process.argv[2], out={}, bad=[];
(async()=>{ const b=await chromium.launch(); const post=(p,o)=>fetch(B+p,{method:'POST',body:JSON.stringify(o||{})}).then(r=>r.json());
 const x=await b.newContext({viewport:{width:1180,height:780}}); const p=await x.newPage(); p.on('pageerror',e=>bad.push(e.message)); p.on('dialog',d=>{ bad.push('pop-up '+d.message()); d.dismiss(); });
 const open=async o=>{ await post('/set',o); await p.goto(B+'/?t=t'); await p.waitForFunction(()=>pcName==='Test Mac'); };
 const job=async(a,e)=>{ await p.evaluate(([a,e])=>go(a,e||{}),[a,e]); await p.waitForFunction(()=>!running); return p.evaluate(()=>({h:q('#voice').textContent,p:q('#next').textContent,b:[...document.querySelectorAll('#btns button')].map(x=>x.textContent),feed:q('#feed').innerText,top:q('#side').scrollTop})); };
 const W='  WARNING: the disk reports it is FAILING. Back up your files now.';
 await open({lines:['[1/2] Disk','  OK','[2/2] Viruses','  nothing found']}); out.clean=await job('scan');
 await open({lines:['[1/1] Disk (SMART)','  not checked: this needs admin rights']}); out.unchecked=await job('scan');
 await open({lines:['[1/1] Disk',W]}); out.dying=await job('scan');
 await open({lines:['[1/1] Disk','  /dev/sda: SMART overall-health self-assessment test result: FAILED!']}); out.smart=await job('scan');
 await open({lines:['[1/1] Disk','  OK'],rc:1}); out.broke=await job('scan'); await open({}); out.silent=await job('scan');
 const A=(again,n)=>['[[pass 1]]','[1/1] Virus scan','  FOUND: Bad.A in /tmp/a','  FOUND: Bad.B in /tmp/b','  10:00:01 FIXED moved to quarantine: a','[[pass-result 1 2]]','[[verify]]',...again,`[[verify-result ${n}]]`,'[[prepare]]','[[finished]]'];
 await open({lines:A([],0)}); out.fixed=await job('auto'); await open({lines:A(['  FOUND: Bad.B in /tmp/b'],1)}); out.back=await job('auto');
 await open({lines:['[[pass 1]]','[1/1] Start-up','  Remove the odd job? -> left for you to decide (run again in ask mode)','[[pass-result 1 0]]','[[finished]]']}); out.yours=await job('auto');
 await open({lines:['Names: not working.','The broken link is names. Press Fix to mend it.','[[look It ended with something that needs you.]]'],rc:1}); out.tool=await job('tool',{id:'network',what:'check'});
 const R='Result: 2 things to look at. Do this first: make a backup.';
 await open({lines:['[1/1] Disk','  still scanning: 1 minute so far','  10:01:02 WARNING your last backup was 9 days ago',R]}); out.result=await job('scan');
 await open({lines:['[1/1] Disk','  10:01:02 WARNING your last backup was 9 days ago','Result: no problems found. There is nothing you need to do.']}); out.rosy=await job('scan');
 await open({lines:['Checking.','Result: no hijacker was found. Next: nothing to do.','Report saved to X']}); out.said=await job('tool',{id:'browser',what:'check'});
 await open({}); out.beat=await p.evaluate(()=>{ curAct='scan'; curInfo=false; line('[1/2] Virus scan'); line('  still scanning: 5 minutes so far'); const r=[q('#next').textContent,seen.size,skipped.length]; closeStep(); return r; });
 out.pops=await p.evaluate(()=>{ curAct='auto'; popped=false; q('#feed').innerHTML=''; line('  locked in quarantine: x.dmg'); line("  WARNING: 3 website(s) that look like scams can send notifications."); const a=document.querySelectorAll('.gonepops').length; line('  10:00:01 FIXED Chrome: 3 website(s) can no longer send notifications'); return [a,document.querySelectorAll('.gonepops span').length,getComputedStyle(q('.gonepops')).position]; });
 const E={lines:['Data (disk5s1): FileVault, locked','A locked disk is not a fault.']}, enc={id:'encryption',what:'check'};
 await open(E); await job('tool',enc); out.box=await p.getAttribute('#diskkey','type'); await p.fill('#diskkey','sesame-1'); await post('/set',{rc:10,lines:['Still locked.']}); await p.click('.keybox .dark'); await p.waitForFunction(()=>!running&&curAct==='tool'&&q('#voice').textContent==='It is still locked.');
 out.sent=(await post('/runs')).runs; out.kept=await p.evaluate(()=>JSON.stringify([document.documentElement.outerHTML,raw,location.href,{...localStorage},{...sessionStorage},[...document.querySelectorAll('input')].map(i=>i.value)])).then(s=>s.includes('sesame-1'));
 await p.click('#btns button').catch(()=>{}); await p.waitForFunction(()=>!running); out.resent=JSON.stringify((await post('/runs')).runs.slice(1)).includes('sesame');
 await open({...E,can:{disk_unlock:false}}); await job('tool',enc); out.nobox=await p.locator('.keybox').count();
 const F={lines:['  Allow Unbrick in System Settings > Privacy & Security > Full Disk Access.','  In Chrome open Settings > Site settings > Notifications.',"  Don't give python3 Full Disk Access."]};
 await open(F); await job('tool',{id:'phonebackups',what:'check'}); out.allow=await p.locator('.allow label').allTextContents(); await p.click('.allow button'); await p.waitForTimeout(200); out.guide=(await post('/runs')).runs.pop();
 await open({...F,osname:'Linux'}); await job('tool',{id:'phonebackups',what:'check'}); out.linux=await p.locator('.allow').count();
 const G={osname:'Windows',lines:['[guardian] Turning the network back on',"  10:00:01 FIXED network adapter 'Wi-Fi' switched back on",'  Still frozen since the alarm:','    oddapp  C:\\\\Temp\\\\oddapp.exe','  Left frozen. It closes when you restart the PC.']};
 await open(G); await p.evaluate(()=>show('repair')); await p.click('.win-only button:has-text("Network back on")'); await p.waitForSelector('#sure:not(.hide)'); out.frozen=await p.textContent('#surep'); out.keep=await p.evaluate(()=>document.activeElement.id); await p.keyboard.press('Enter'); await p.waitForTimeout(150); out.no=(await post('/runs')).runs.length;
 await p.click('.win-only button:has-text("Network back on")'); await p.waitForSelector('#sure:not(.hide)'); await p.click('#sureyes'); await p.waitForTimeout(400); out.yes=(await post('/runs')).runs;
 await open({rescue:'1',toured:false,osname:'Linux'}); await p.waitForSelector('#count:not(.hide)'); out.rescue=await p.isVisible('#tour'); await p.keyboard.press('x'); out.stopped=!await p.isVisible('#count');
 await p.click('.rb:has-text("Switch off")'); out.asks=await p.isVisible('#sure'); out.focus=await p.evaluate(()=>document.activeElement.id); await p.keyboard.press('Escape'); out.closed=!await p.isVisible('#sure');
 out.wide={}; for(const w of [390,760,820,1180]){ await p.setViewportSize({width:w,height:700}); out.wide[w]=await p.evaluate(()=>document.documentElement.scrollWidth-innerWidth); }
 out.bad=bad; console.log(JSON.stringify(out)); await b.close(); })().catch(e=>{ console.error(e); process.exit(1); });
"""

def browser():
    node = shutil.which("node"); npm = shutil.which("npm")
    if not node or not npm: return None
    path = subprocess.run([npm, "root", "-g"], capture_output=True, text=True).stdout.strip(); env = dict(os.environ, NODE_PATH=path)
    test = "const c=require('playwright').chromium; process.exit(require('fs').existsSync(c.executablePath())?0:1)"
    return (node, env) if subprocess.run([node, "-e", test], env=env, capture_output=True).returncode == 0 else None

class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        b = browser()
        if not b: raise unittest.SkipTest("Playwright isn't installed here")
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub); threading.Thread(target=srv.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "drive.js")
            with open(f, "w", encoding="utf-8") as h: h.write(DRIVE)
            r = subprocess.run([b[0], f, "http://127.0.0.1:%d" % srv.server_port], env=b[1], capture_output=True, text=True, timeout=150)
        srv.shutdown(); srv.server_close()
        if r.returncode: raise AssertionError(r.stderr[-1500:])
        cls.o = json.loads(r.stdout)
    def test_no_errors_or_pop_ups(self): self.assertEqual(self.o["bad"], [])
    def test_clean_check(self):
        self.assertEqual(self.o["clean"]["h"], "I didn't find anything wrong."); self.assertEqual(self.o["clean"]["b"], [])
    def test_what_was_not_checked_is_said(self):
        self.assertIn("couldn't be checked", self.o["unchecked"]["p"]); self.assertIn("Disk: not checked", self.o["unchecked"]["feed"])
    def test_a_dying_disk_is_copied_not_repaired(self):
        for k in ("dying", "smart"): self.assertEqual((self.o[k]["h"][:7], self.o[k]["b"]), ("I found", ["Copy my files off"]), k)
    def test_a_check_that_broke_off_is_no_all_clear(self):
        self.assertIn("didn't finish", self.o["broke"]["h"]); self.assertEqual(self.o["silent"]["h"], "No result.")
    def test_second_check_decides_what_still_needs_you(self):
        self.assertEqual(self.o["fixed"]["h"], "Fixed 1 thing."); self.assertIn("checked again", self.o["fixed"]["p"])
        self.assertEqual(self.o["back"]["h"], "Fixed 1 thing. 1 still needs you."); self.assertIn("came back", self.o["back"]["p"])
        need = self.o["back"]["feed"].split("FIXED")[0]; self.assertIn("Bad.B", need); self.assertNotIn("Bad.A", need)
    def test_risky_steps_left_alone_are_listed(self): self.assertEqual(self.o["yours"]["h"], "1 thing needs you."); self.assertIn("Remove the odd job?", self.o["yours"]["feed"])
    def test_a_tools_last_line_is_the_answer(self):
        self.assertEqual((self.o["tool"]["h"], self.o["tool"]["b"], self.o["tool"]["top"]), ("The broken link is names.", ["Fix"], 0))
    def test_the_tools_own_result_line_is_the_headline(self):
        self.assertEqual((self.o["result"]["h"], self.o["result"]["p"]), ("2 things to look at.", "Do this first: make a backup.")); self.assertNotIn("Result:", self.o["result"]["feed"])
        self.assertEqual((self.o["said"]["h"], self.o["said"]["p"]), ("No hijacker was found.", "Next: nothing to do."))
        self.assertEqual(self.o["rosy"]["h"], "I found 1 thing worth a look.", "a closing line rosier than the list is not believed")
    def test_a_long_scan_says_it_is_alive(self): self.assertEqual(self.o["beat"], ["Still scanning: 5 minutes so far.", 0, 0])
    def test_pop_up_labels_only_when_sites_were_switched_off(self): self.assertEqual(self.o["pops"], [0, 3, "static"])
    def test_disk_key_goes_out_once(self):
        self.assertEqual(self.o["box"], "password"); self.assertEqual(self.o["nobox"], 0); self.assertFalse(self.o["kept"]); self.assertFalse(self.o["resent"])
        self.assertEqual(self.o["sent"], [{"action": "tool", "id": "encryption", "what": "unlock", "name": "disk5s1", "secret": "sesame-1"}])
    def test_show_me(self):
        self.assertEqual(self.o["allow"], ["Unbrick needs Full Disk Access for part of this."]); self.assertEqual(self.o["linux"], 0)
        self.assertEqual(self.o["guide"], {"action": "tool", "id": "settingsguide", "what": "open", "permission": "full-disk"})
    def test_network_back_on_asks_about_the_frozen_program_and_defaults_to_no(self):
        self.assertIn("oddapp", self.o["frozen"]); self.assertEqual((self.o["keep"], self.o["no"]), ("sureno", 1))
        self.assertEqual([(r["what"], r.get("answer")) for r in self.o["yes"]], [("reconnect", None), ("reconnect", None), ("reconnect", "yes")])
    def test_started_from_the_stick(self):
        self.assertFalse(self.o["rescue"], "set-up must not stand in the way of hands-free repair"); self.assertTrue(self.o["stopped"])
        self.assertTrue(self.o["asks"]); self.assertEqual(self.o["focus"], "sureno"); self.assertTrue(self.o["closed"])
    def test_fits_every_width(self): self.assertEqual(set(self.o["wide"].values()), {0})


if __name__ == "__main__": unittest.main()
