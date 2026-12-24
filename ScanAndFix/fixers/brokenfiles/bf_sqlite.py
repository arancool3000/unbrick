"""SQLite databases (used by browsers, phones, photo apps, password-less app data).

Always works on a private copy (with its -wal/-journal files), never the original.
1. If the sqlite3 program is available: its ".recover" command (the official way).
2. Otherwise: copy every table that SQLite can still read, row by row around damaged spots.
3. For what that can't reach: read the database's pages directly, find every surviving row, put each in its
   own table again (using the database's own table list when it survived), and keep rows whose table can't
   be identified in a table called lost_and_found.
"""
import os, re, shutil, sqlite3, struct, time

from bf_common import Outcome, Plain, NeedsTool, find_tool, run, scratch_dir, rmtree_quiet, write_atomic, human


CREATE = re.compile(r"\s*CREATE\s+(?:UNIQUE\s+|VIRTUAL\s+)?(?:TABLE|INDEX|VIEW|TRIGGER)\b", re.I)


def _make(con, sql):
    """Run a CREATE statement found in the damaged file. Nothing else a hostile file holds (ATTACH, DROP...) is run:
    it could reach other files."""
    if not isinstance(sql, str) or not CREATE.match(sql):
        raise sqlite3.DatabaseError("not a table description")
    con.execute(sql)


def _connect(path, seconds=1800):
    con = sqlite3.connect(path); end = time.time() + seconds
    con.set_progress_handler(lambda: time.time() > end, 200000)      # a trap in the file can't run for ever
    return con


def _work_copy(path, tmp):
    dst = os.path.join(tmp, "work.db")
    shutil.copyfile(path, dst)
    for suf in ("-wal", "-journal", "-shm"):
        if os.path.exists(path + suf):
            try:
                shutil.copyfile(path + suf, dst + suf)
            except OSError:
                pass
    return dst


def check(path):
    tmp = scratch_dir()
    try:
        w = _work_copy(path, tmp)
        try:
            con = _connect(w, 600)
            try:
                r = con.execute("PRAGMA quick_check").fetchall()
            finally:
                con.close()
        except sqlite3.DatabaseError as e:
            if "interrupted" in str(e).lower():
                raise NeedsTool("checking this big database took too long")
            return ["the database can't be opened (%s)" % _plain_db(e)]
        if not r or r[0][0] != "ok":
            return ["the database reports %d damaged spot%s" % (len(r), "" if len(r) == 1 else "s")]
        return []
    finally:
        rmtree_quiet(tmp)


def _plain_db(e):
    s = str(e).lower()
    if "not a database" in s:
        return "its header is damaged"
    if "malformed" in s:
        return "it is damaged inside"
    if "locked" in s:
        return "another program has it open"
    return "it is damaged"


# ---------------------------------------------------------------- reading pages directly

def _varint(b, i):
    v = 0
    for k in range(8):
        if i >= len(b):
            raise ValueError
        c = b[i]; i += 1
        v = (v << 7) | (c & 0x7F)
        if not c & 0x80:
            return v, i
    if i >= len(b):
        raise ValueError
    return (v << 8) | b[i], i + 1


def _record(p, enc):
    hlen, i = _varint(p, 0)
    if hlen > len(p) or hlen < 1:
        raise ValueError
    types = []
    while i < hlen:
        t, i = _varint(p, i); types.append(t)
    j = hlen; vals = []
    for t in types:
        if t == 0: vals.append(None)
        elif 1 <= t <= 6:
            n = (1, 2, 3, 4, 6, 8)[t - 1]
            if j + n > len(p): raise ValueError
            vals.append(int.from_bytes(p[j:j + n], "big", signed=True)); j += n
        elif t == 7:
            if j + 8 > len(p): raise ValueError
            vals.append(struct.unpack(">d", p[j:j + 8])[0]); j += 8
        elif t == 8: vals.append(0)
        elif t == 9: vals.append(1)
        elif t >= 12:
            n = (t - 12) // 2
            if j + n > len(p): raise ValueError
            raw = p[j:j + n]; j += n
            if t % 2:
                vals.append(raw.decode({1: "utf-8", 2: "utf-16-le", 3: "utf-16-be"}.get(enc, "utf-8"), "replace"))
            else:
                vals.append(bytes(raw))
        else:
            raise ValueError
    return vals


class Pages(object):
    def __init__(self, b):
        self.b = b
        ps = struct.unpack(">H", b[16:18])[0] if len(b) >= 100 else 0
        ps = 65536 if ps == 1 else ps
        if b[:16] != b"SQLite format 3\x00" or ps < 512 or ps & (ps - 1):
            ps = self._guess()
        self.ps = ps
        self.reserved = b[20] if len(b) > 20 and b[:16] == b"SQLite format 3\x00" else 0
        self.usable = ps - self.reserved
        self.enc = struct.unpack(">I", b[56:60])[0] if len(b) >= 60 and b[:16] == b"SQLite format 3\x00" else 1
        if self.enc not in (1, 2, 3):
            self.enc = 1
        self.n = len(b) // ps
        self.bad = 0
        self.header_pages = None
        if b[:16] == b"SQLite format 3\x00" and len(b) >= 100 and b[92:96] == b[24:28]:
            self.header_pages = struct.unpack(">I", b[28:32])[0]

    def _guess(self):
        best = (0, 4096)
        for ps in (512, 1024, 2048, 4096, 8192, 16384, 32768, 65536):
            good = sum(1 for k in range(1, min(len(self.b) // ps, 200)) if self.b[k * ps] in (2, 5, 10, 13))
            if good > best[0]:
                best = (good, ps)
        return best[1]

    def page(self, no):
        o = (no - 1) * self.ps
        return self.b[o:o + self.ps]

    def kind(self, no):
        if no < 1 or no > self.n:
            return None
        p = self.page(no); h = 100 if no == 1 else 0
        return p[h] if h < len(p) else None

    def _cells(self, no):
        p = self.page(no); h = 100 if no == 1 else 0
        t = p[h]
        ncell = struct.unpack(">H", p[h + 3:h + 5])[0]
        hl = 12 if t in (2, 5) else 8
        ptrs = []
        for k in range(ncell):
            q = h + hl + 2 * k
            if q + 2 > len(p): break
            ptrs.append(struct.unpack(">H", p[q:q + 2])[0])
        return p, t, h, ptrs

    def children(self, no):
        p, t, h, ptrs = self._cells(no)
        out = []
        if t == 5:
            for c in ptrs:
                if c + 4 <= len(p):
                    out.append(struct.unpack(">I", p[c:c + 4])[0])
            out.append(struct.unpack(">I", p[h + 8:h + 12])[0])
        return out

    def leaves(self, root, limit=10000000):
        out = []; seen = set(); stack = [root]
        while stack and len(seen) < limit:
            no = stack.pop()
            if no in seen:
                continue
            if no < 1 or no > self.n:
                self.bad += 1; continue
            seen.add(no)
            k = self.kind(no)
            if k == 13:
                out.append(no)
            elif k == 5:
                try:
                    stack.extend(reversed(self.children(no)))
                except (struct.error, IndexError):
                    self.bad += 1
            else:
                self.bad += 1          # a page the table points to is damaged or missing
        return out

    def rows(self, no):
        """(rowid, values) for every readable cell of a table leaf page."""
        out = []
        try:
            p, t, h, ptrs = self._cells(no)
        except (struct.error, IndexError):
            return out
        U = self.usable; X = U - 35
        for c in ptrs:
            try:
                P, i = _varint(p, c); rowid, i = _varint(p, i)
                if P <= X:
                    payload = p[i:i + P]
                else:
                    M = ((U - 12) * 32 // 255) - 23
                    K = M + ((P - M) % (U - 4))
                    local = K if K <= X else M
                    payload = bytearray(p[i:i + local])
                    nxt = struct.unpack(">I", p[i + local:i + local + 4])[0]
                    hops = 0
                    while len(payload) < P and nxt and hops < 100000:
                        if nxt > self.n: raise ValueError
                        op = self.page(nxt)
                        nxt = struct.unpack(">I", op[:4])[0]
                        payload += op[4:U]; hops += 1
                    payload = bytes(payload[:P])
                if len(payload) < P:
                    continue
                out.append((rowid, _record(payload, self.enc)))
            except (ValueError, struct.error, IndexError):
                continue
        return out


def raw_recover(b):
    """{'schema': [(type,name,tbl,root,sql)], 'tables': {name: [(rowid, vals)]}, 'lost': [(page,rowid,vals)]}"""
    pg = Pages(b)
    schema = []
    for leaf in pg.leaves(1):
        for rowid, v in pg.rows(leaf):
            if len(v) == 5 and v[0] in ("table", "index", "view", "trigger") and isinstance(v[1], str):
                schema.append(tuple(v))
    tables = {}; claimed = set()
    for typ, name, tbl, root, sql in schema:
        if typ != "table" or not isinstance(root, int) or root < 1 or name.startswith("sqlite_"):
            continue
        if sql and "WITHOUT ROWID" in sql.upper():
            continue
        rows = []
        for leaf in pg.leaves(root):
            claimed.add(leaf); rows.extend(pg.rows(leaf))
        tables[name] = rows
    lost = []
    for no in range(2, pg.n + 1):
        if no in claimed or pg.kind(no) != 13:
            continue
        for rowid, v in pg.rows(no):
            lost.append((no, rowid, v))
    return {"schema": schema, "tables": tables, "lost": lost, "bad_pages": pg.bad,
            "missing_pages": max(0, (pg.header_pages or 0) - pg.n), "pages": pg.n}


# ---------------------------------------------------------------- the repair

def _cols(con, table):
    info = con.execute('PRAGMA main.table_info("%s")' % table.replace('"', '""')).fetchall()
    names = [r[1] for r in info]
    pks = [r for r in info if r[5]]
    alias = None
    if len(pks) == 1 and (pks[0][2] or "").upper() == "INTEGER":
        alias = names.index(pks[0][1])
    return names, alias


def _insert_raw(con, table, rows):
    names, alias = _cols(con, table)
    if not names:
        return 0
    q = 'INSERT OR IGNORE INTO "%s" (rowid, %s) VALUES (%s)' % (
        table.replace('"', '""'), ", ".join('"%s"' % n.replace('"', '""') for n in names), ", ".join("?" * (len(names) + 1)))
    n = 0
    for rowid, v in rows:
        v = list(v[:len(names)]) + [None] * (len(names) - len(v))
        if alias is not None and v[alias] is None:
            v[alias] = rowid
        try:
            cur = con.execute(q, [rowid] + v)
            n += cur.rowcount if cur.rowcount > 0 else 0
        except sqlite3.DatabaseError:
            continue
    return n


def _sql_copy(work, out):
    """Copy what SQLite itself can read. Returns (schema rows, {table: rows copied}, {table: had errors})."""
    con = _connect(out)
    try: return _sql_copy_into(con, work)
    finally: con.close()          # Windows can't delete or replace a file that is still open


def _sql_copy_into(con, work):
    con.execute("ATTACH DATABASE ? AS old", (work,))
    schema = con.execute("SELECT type, name, tbl_name, rootpage, sql FROM old.sqlite_master").fetchall()
    copied = {}; errors = {}
    for typ, name, tbl, root, sql in schema:
        if typ != "table" or not sql or name.startswith("sqlite_"):
            continue
        try:
            _make(con, sql)
        except sqlite3.DatabaseError:
            if not con.execute("SELECT 1 FROM main.sqlite_master WHERE name = ?", (name,)).fetchone():
                errors[name] = True      # (a search table's helper tables are already there: made with it)
            continue
        qn = '"%s"' % name.replace('"', '""')
        try:
            con.execute("INSERT INTO main.%s SELECT * FROM old.%s" % (qn, qn))
            copied[name] = con.execute("SELECT count(*) FROM main.%s" % qn).fetchone()[0]
            con.commit()
            continue
        except sqlite3.DatabaseError:
            con.rollback()
            errors[name] = True
        # row by row, stepping over damaged spots
        n = 0; last = -(1 << 63); step = 1; fails = 0
        ncols = len(_cols(con, name)[0])
        while fails < 200 and last < (1 << 63) - 1:
            try:
                rows = con.execute("SELECT rowid, * FROM old.%s WHERE rowid > ? ORDER BY rowid LIMIT 200" % qn,
                                   (last,)).fetchall()
            except sqlite3.DatabaseError:
                fails += 1; last += step; step *= 4; continue
            if not rows:
                break
            step = 1
            for r in rows:
                try:
                    con.execute("INSERT OR IGNORE INTO main.%s (rowid, %s) VALUES (%s)" % (
                        qn, ", ".join('"%s"' % c.replace('"', '""') for c in _cols(con, name)[0]),
                        ", ".join("?" * (ncols + 1))), list(r[:ncols + 1]))
                    n += 1
                except sqlite3.DatabaseError:
                    pass
                last = r[0]
        con.commit()
        copied[name] = n
    con.commit()
    con.execute("DETACH DATABASE old")
    con.close()
    return schema, copied, errors


def _count_rows(dbpath):
    con = sqlite3.connect(dbpath)
    try:
        out = {}
        for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            try:
                out[name] = con.execute('SELECT count(*) FROM "%s"' % name.replace('"', '""')).fetchone()[0]
            except sqlite3.DatabaseError:
                pass
        return out
    finally:
        con.close()


def repair(path, name_for, note=None):
    ext = os.path.splitext(path)[1]
    out = name_for(ext if ext and len(ext) <= 9 else ".sqlite")
    tmp = scratch_dir()
    try:
        work = _work_copy(path, tmp)
        with open(work, "rb") as f:
            raw = f.read()
        if not raw.strip(b"\x00"):
            raise Plain("the database contains only zeros")
        # what the damaged file says it holds (rough: rows on its table pages)
        try:
            rr = raw_recover(raw)
        except Exception:
            rr = {"schema": [], "tables": {}, "lost": [], "bad_pages": 0, "missing_pages": 0, "pages": 0}
        expected = sum(len(v) for v in rr["tables"].values()) + len(rr["lost"])
        new = os.path.join(tmp, "new.db")
        how = None
        cli = find_tool(["sqlite3"])
        if cli:
            # -safe: text inside a hostile database can't make the tool run commands or open other files
            rc, sql, err = run([cli, "-safe", work, ".recover"], timeout=3600)
            if rc == 0 and sql.strip():
                rc2, _, _ = run([cli, "-safe", new], stdin_data=sql, timeout=3600)
                try:
                    if rc2 is not None and os.path.exists(new) and sum(_count_rows(new).values()):
                        how = "sqlite3 .recover"       # (nothing in it: use our own way below)
                except sqlite3.DatabaseError:
                    pass
        if how is None:
            if os.path.exists(new):
                os.remove(new)           # our own scratch file
            try:
                schema, copied, errors = _sql_copy(work, new)
                how = "copy"
            except sqlite3.DatabaseError:
                schema, copied, errors = [], {}, {"*": True}
                if os.path.exists(new):
                    os.remove(new)
            con = _connect(new)
            try:
                have = set(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'"))
                if not schema:
                    # the table list itself was unreadable: use the one found on the pages
                    for typ, name, tbl, root, sql in rr["schema"]:
                        if typ == "table" and sql and not name.startswith("sqlite_") and name not in have:
                            try:
                                _make(con, sql); have.add(name)
                            except sqlite3.DatabaseError:
                                pass
                for name, rows in rr["tables"].items():
                    if name in have and (name in errors or "*" in errors or name not in copied):
                        _insert_raw(con, name, rows)
                if rr["lost"] and (errors or not schema):
                    width = max(len(v) for _, _, v in rr["lost"])
                    con.execute("CREATE TABLE IF NOT EXISTS lost_and_found (from_page INTEGER, old_rowid INTEGER, %s)"
                                % ", ".join("c%d" % k for k in range(width)))
                    for no, rowid, v in rr["lost"]:
                        con.execute("INSERT INTO lost_and_found VALUES (%s)" % ", ".join("?" * (width + 2)),
                                    [no, rowid] + list(v) + [None] * (width - len(v)))
                # last, so the database's own triggers don't act on the rows being put back
                for typ, name, tbl, root, sql in schema or rr["schema"]:
                    if typ in ("index", "view", "trigger") and sql:
                        try: _make(con, sql)
                        except sqlite3.DatabaseError: pass
                con.commit()
            finally:
                con.close()
            how = "page scan" if (errors or not schema) else "copy"
        # tables whose rows couldn't all be read and can't be found by the page scan either
        short = [] if how == "sqlite3 .recover" else sorted(n for n in errors if n != "*" and n not in rr["tables"])
        counts = _count_rows(new)
        con = sqlite3.connect(new)
        ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        con.close()
        if not ok:
            raise Plain("the rebuilt database still reports damage")
        total = sum(v for k, v in counts.items() if k != "lost_and_found")
        lost = counts.get("lost_and_found", 0)
        if total + lost == 0:
            raise Plain("no rows could be read from this database")
        shutil.copyfile(new, out + ".part")
        os.replace(out + ".part", out)
        tabs = [k for k in counts if k != "lost_and_found"]
        msg = "Recovered %d row%s in %d table%s" % (total, "" if total == 1 else "s", len(tabs), "" if len(tabs) == 1 else "s")
        notes = []
        if lost and not total:
            msg = "Recovered %d row%s, but which table they belong to was lost: they are together in one called lost_and_found" % (
                lost, "" if lost == 1 else "s")
        elif lost:
            notes.append("%d more row%s whose table couldn't be identified are in a table called lost_and_found"
                         % (lost, "" if lost == 1 else "s"))
        frac = None
        if expected:
            frac = min(1.0, (total + lost) / float(expected))
            if frac < 0.999:
                msg += " (about %d rows were on the damaged file's pages)" % expected
        if rr.get("missing_pages"):
            mp = rr["missing_pages"]
            notes.append("the file was cut off: %d of its %d pages are missing, and the rows stored on them are lost"
                         % (mp, mp + rr["pages"]))
            frac = min(frac if frac is not None else 1.0, rr["pages"] / float(mp + rr["pages"]))
        if rr.get("bad_pages"):
            notes.append("%d damaged page%s could not be read; the rows stored there are lost"
                         % (rr["bad_pages"], "" if rr["bad_pages"] == 1 else "s"))
            frac = None if frac is None or frac >= 0.999 else frac
        if short:
            notes.append("some or all rows of %d table%s could not be read: %s" % (
                len(short), "" if len(short) == 1 else "s", ", ".join(short[:10]) + (" and %d more" % (len(short) - 10) if len(short) > 10 else "")))
            frac = None
        st = "repaired" if (frac is None or frac >= 0.999) and not short and not lost and not rr.get("bad_pages") \
            and not rr.get("missing_pages") else "partial"
        return Outcome(st, msg + ".", frac, [out], notes)
    finally:
        rmtree_quiet(tmp)
