#!/usr/bin/env python3
"""backupwright engine: keep a cold mirror drive in step with a source tree.

Stdlib only. Subcommands:
  drives                     list mounted volumes with label and serial
  health                     Windows health flag per physical disk (also printed by run)
  index   --root R --db C    catalog a tree (incremental: unchanged files keep their hashes)
  stats   --db C [--depth N] sizes and counts per folder
  plan    --config F         compare source and target catalogs through the folder map
  apply   --plan P [--do copy,move,update] [--limit-gb N]   carry out a plan, journaled
  undo    --journal J        reverse the moves of an apply run (copies are left in place)
  verify  --db C [--sample N] re-hash files and report silent corruption
  prove   --plan P [--sample N] [--limit-gb N] [--times]   read backup and source, compare the contents
  dupes   --plan P [--min-mb N] EXTRA target files that duplicate another target file (read-only)
  extract --plan P --to DIR [--dupes T] [--only A,B]  copy EXTRA (target-only) files out to DIR
  run     --config F         unattended: find drives by label, index, plan, apply, report

Rules the engine keeps: never deletes, never overwrites a different file, copies
land under a temporary name and are renamed only after the size checks out,
every action is written to a journal first.
"""
from __future__ import annotations

import argparse
import atexit
import ctypes
import fnmatch
import hashlib
import json
import os
import random
import shutil
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

CHUNK = 1 << 20  # 1 MiB
TMP_SUFFIX = ".bwpart"


def out(msg: str) -> None:
    sys.stdout.write(msg + "\n")
    sys.stdout.flush()


def long(p: str) -> str:
    """Windows extended-length path so 260+ character paths work."""
    if os.name != "nt" or p.startswith("\\\\?\\"):
        return p
    p = os.path.abspath(p)
    return "\\\\?\\" + p


# ---------------------------------------------------------------- volumes

def volumes() -> list[dict]:
    res = []
    if os.name != "nt":
        return res
    k32 = ctypes.windll.kernel32
    mask = k32.GetLogicalDrives()
    for i in range(26):
        if not mask & (1 << i):
            continue
        root = f"{chr(65 + i)}:\\"
        name = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        serial = ctypes.c_uint32()
        ok = k32.GetVolumeInformationW(ctypes.c_wchar_p(root), name, 261, ctypes.byref(serial), None, None, fs, 261)
        if ok:
            free, total = ctypes.c_ulonglong(), ctypes.c_ulonglong()
            k32.GetDiskFreeSpaceExW(ctypes.c_wchar_p(root), None, ctypes.byref(total), ctypes.byref(free))
            res.append({"letter": root[:2], "label": name.value, "serial": f"{serial.value:08X}",
                        "fs": fs.value, "total_gb": total.value // 2**30, "free_gb": free.value // 2**30})
    return res


def find_volume(label: str | None, serial: str | None) -> str | None:
    for v in volumes():
        if serial and v["serial"].upper() == serial.upper():
            return v["letter"]
        if label and not serial and v["label"].lower() == label.lower():
            return v["letter"]
    return None


# ---------------------------------------------------------------- catalog

SCHEMA = """
CREATE TABLE IF NOT EXISTS proof(dst TEXT PRIMARY KEY, src TEXT, size INT, smtime INT, tmtime INT, res TEXT, at INT);
CREATE TABLE IF NOT EXISTS files(
  rel TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, qhash TEXT, fhash TEXT,
  seen INTEGER, verified INTEGER);
CREATE INDEX IF NOT EXISTS files_size ON files(size);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def db_open(path: str) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    con.execute("PRAGMA journal_mode=WAL")
    return con


def quick_hash(path: str, size: int) -> str:
    h = hashlib.blake2b(digest_size=16)
    h.update(size.to_bytes(8, "little"))
    with open(long(path), "rb") as f:
        h.update(f.read(CHUNK))
        if size > 2 * CHUNK:
            f.seek(size - CHUNK)
            h.update(f.read(CHUNK))
    return h.hexdigest()


def full_hash(path: str) -> str:
    h = hashlib.blake2b(digest_size=20)
    buf = memoryview(bytearray(CHUNK))  # reused, so hours of hashing do not depend on fresh allocations
    with open(long(path), "rb", buffering=0) as f:
        while n := f.readinto(buf):
            h.update(buf[:n])
    return h.hexdigest()


def walk(root: str, excludes: list[str], left_out: list[str] | None = None):
    """Yield (rel, size, mtime). Names that cannot be read, and links, go to left_out."""
    left_out = [] if left_out is None else left_out
    stack = [""]
    while stack:
        rel = stack.pop()
        full = os.path.join(root, rel) if rel else root
        try:
            it = os.scandir(long(full))
        except OSError as e:
            out(f"  skip {full}: {e.strerror}")
            left_out.append(f"folder {rel or root}")
            continue
        with it:
            for e in it:
                r = f"{rel}/{e.name}" if rel else e.name
                if any(fnmatch.fnmatch(r, x) or fnmatch.fnmatch(e.name, x) for x in excludes):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(r)
                    elif e.is_file(follow_symlinks=False):
                        st = e.stat(follow_symlinks=False)
                        yield r, st.st_size, st.st_mtime_ns // 1_000_000_000
                    else:
                        left_out.append(f"link {r}")
                except OSError as x:
                    left_out.append(f"unreadable {r}: {x.strerror}")


DEFAULT_EXCLUDES = ["$RECYCLE.BIN", "System Volume Information", "*" + TMP_SUFFIX, ".backupwright",
                    "Thumbs.db", "desktop.ini"]


def cmd_index(a) -> int:
    con = db_open(a.db)
    stamp = int(time.time())
    con.execute("INSERT OR REPLACE INTO meta VALUES('root',?)", (a.root,))
    n = changed = 0
    total = 0
    t0 = time.time()
    cur = con.cursor()
    left_out: list[str] = []
    for rel, size, mtime in walk(a.root, DEFAULT_EXCLUDES + (a.exclude or []), left_out):
        n += 1
        total += size
        row = cur.execute("SELECT size,mtime FROM files WHERE rel=?", (rel,)).fetchone()
        if row and row[0] == size and row[1] == mtime:
            cur.execute("UPDATE files SET seen=? WHERE rel=?", (stamp, rel))
        else:
            changed += 1
            cur.execute("INSERT OR REPLACE INTO files(rel,size,mtime,qhash,fhash,seen,verified) VALUES(?,?,?,?,?,?,NULL)",
                        (rel, size, mtime, None, None, stamp))
        if n % 20000 == 0:
            con.commit()
            out(f"  {n:,} files, {total / 2**40:.2f} TiB, {time.time() - t0:.0f}s")
    gone = cur.execute("SELECT COUNT(*) FROM files WHERE seen<>?", (stamp,)).fetchone()[0]
    cur.execute("DELETE FROM files WHERE seen<>?", (stamp,))
    con.execute("INSERT OR REPLACE INTO meta VALUES('indexed',?)", (datetime.now().isoformat(timespec="seconds"),))
    con.commit()
    out(f"indexed {a.root}: {n:,} files, {total / 2**40:.2f} TiB, {changed:,} new/changed, {gone:,} gone")
    if left_out:
        out(f"NOT INDEXED, so not backed up: {len(left_out):,}: " + "; ".join(left_out[:5]) + ("; ..." if len(left_out) > 5 else ""))
    return 0


def cmd_stats(a) -> int:
    con = db_open(a.db)
    agg: dict[str, list[int]] = {}
    for rel, size in con.execute("SELECT rel,size FROM files"):
        key = "/".join(rel.split("/")[: a.depth]) if "/" in rel else "(root files)"
        v = agg.setdefault(key, [0, 0])
        v[0] += 1
        v[1] += size
    for k, (c, s) in sorted(agg.items(), key=lambda x: -x[1][1])[: a.top]:
        out(f"{s / 2**30:10.1f} GiB {c:9,}  {k}")
    return 0


# ---------------------------------------------------------------- plan

def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.setdefault("map", [])
    cfg.setdefault("keep_target", [])
    cfg.setdefault("exclude", [])
    cfg.setdefault("state_dir", str(Path(path).parent / "state"))
    return cfg


def map_path(rel: str, rules: list[list[str]]) -> str | None:
    """Longest source prefix wins. A rule with target null means 'do not back up'."""
    best = None
    for src, dst in rules:
        if src == "" or rel == src or rel.startswith(src + "/"):
            if best is None or len(src) > len(best[0]):
                best = (src, dst)
    if best is None:
        return None
    src, dst = best
    if dst is None:
        return None
    tail = rel[len(src):].lstrip("/") if src else rel
    return f"{dst}/{tail}".strip("/") if dst else tail


def under(rel: str, prefixes: list[str]) -> bool:
    return any(rel == p or rel.startswith(p + "/") for p in prefixes)


def ensure_qhash(con, root: str, rels: list[str]) -> dict[str, str]:
    res = {}
    for rel in rels:
        row = con.execute("SELECT size,qhash FROM files WHERE rel=?", (rel,)).fetchone()
        if not row:
            continue
        if row[1]:
            res[rel] = row[1]
            continue
        try:
            q = quick_hash(os.path.join(root, rel), row[0])
        except OSError:
            continue
        con.execute("UPDATE files SET qhash=? WHERE rel=?", (q, rel))
        res[rel] = q
    return res


def cmd_plan(a, cfg=None) -> str:
    cfg = cfg or load_config(a.config)
    sdir = Path(cfg["state_dir"])
    src_root, dst_root = cfg["_src_root"], cfg["_dst_root"]
    scon, tcon = db_open(str(sdir / "source.sqlite")), db_open(str(sdir / "target.sqlite"))
    tfiles = {rel: (size, mtime) for rel, size, mtime in tcon.execute("SELECT rel,size,mtime FROM files")}
    by_size: dict[int, list[str]] = {}
    by_name: dict[tuple[str, int], list[str]] = {}
    for rel, (size, _) in tfiles.items():
        by_size.setdefault(size, []).append(rel)
        by_name.setdefault((rel.rsplit("/", 1)[-1].lower(), size), []).append(rel)
    proof = {d: tuple(v) for d, *v in tcon.execute("SELECT dst,src,size,smtime,tmtime,res FROM proof")}
    unsure = 0  # same size, other file time, contents never compared

    def settled(rel, dst, size, mtime) -> str:
        """What prove found for this pair, as long as neither file has a new date or size."""
        nonlocal unsure
        known = proof.get(dst)
        if known and known[:4] == (rel, size, mtime, tfiles[dst][1]):
            return known[4]
        unsure += abs(mtime - tfiles[dst][1]) > 2
        return ""

    folded = {os.path.normcase(r): r for r in tfiles} if os.name == "nt" else {}  # Windows: other capitals, same file
    placed: dict[str, str] = {}

    def clash(rel, dst, size) -> bool:
        """Two source files mapped to one place: only the first is backed up, and update must not swap them for ever."""
        first = placed.setdefault(os.path.normcase(dst), rel)
        if first != rel:
            rows.append(("CLASH", rel, dst, size, f"same place as {first}"))
        return first != rel

    claimed: set[str] = set()
    rows: list[tuple] = []
    pending_match: list[tuple] = []
    excl = cfg["exclude"]
    for rel, size, mtime in scon.execute("SELECT rel,size,mtime FROM files ORDER BY rel"):
        if under(rel, excl):
            continue
        dst = map_path(rel, cfg["map"])
        if dst is None:
            rows.append(("UNMAPPED", rel, "", size, ""))
            continue
        t = tfiles.get(dst)
        if t is None:  # case-insensitive filesystem: try a case-folded hit
            alt = folded.get(os.path.normcase(dst)) or next((r for r in by_name.get((dst.rsplit("/", 1)[-1].lower(), size), []) if r.lower() == dst.lower()), None)
            if alt:
                dst, t = alt, tfiles[alt]
        if t is not None:
            claimed.add(dst)
            if clash(rel, dst, size):
                continue
            if t[0] == size:
                res = settled(rel, dst, size, mtime)
                if res == "stale":
                    rows.append(("CHANGED", rel, dst, size, "same size, other contents"))
                elif res == "damaged":
                    rows.append(("DAMAGED", rel, dst, size, "same size and time, other contents"))
                else:
                    rows.append(("OK", rel, dst, size, ""))
            else:
                rows.append(("CHANGED", rel, dst, size, f"target size {t[0]}"))
            continue
        pending_match.append((rel, dst, size, mtime))
    # second pass: find files that already exist elsewhere on the target
    hashed = 0
    for rel, dst, size, mtime in pending_match:
        hit = None
        named = [c for c in by_name.get((rel.rsplit("/", 1)[-1].lower(), size), []) if c not in claimed]
        if named:  # same name and size: trusted; verify scrubs content later
            hit = named[0]
        cands = [] if hit else [c for c in by_size.get(size, []) if c not in claimed] if size >= cfg.get("min_match_bytes", 1 << 20) else []
        if cands:
            hashed += 1
            if hashed % 200 == 0:
                scon.commit(); tcon.commit(); out(f"  hashed {hashed:,} size-only candidates")
            sq = ensure_qhash(scon, src_root, [rel]).get(rel)
            if sq:
                tq = ensure_qhash(tcon, dst_root, cands[:8])
                hit = next((c for c in cands[:8] if tq.get(c) == sq), None)
        if not (hit and under(hit, cfg["keep_target"])) and clash(rel, dst, size):
            continue
        if hit:
            claimed.add(hit)
            if under(hit, cfg["keep_target"]):
                res = settled(rel, hit, size, mtime)
                rows.append(("DAMAGED" if res == "damaged" else "CHANGED" if res == "stale" else "KEEP", rel, hit, size, "target layout kept"))
            else:
                rows.append(("MOVE", rel, hit, size, dst))
        else:
            rows.append(("COPY", rel, dst, size, ""))
    scon.commit(); tcon.commit()
    extra = [(r, s) for r, (s, _) in tfiles.items() if r not in claimed and not under(r, cfg.get("target_exclude", []))]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    plan = sdir / f"plan-{stamp}.tsv"
    with open(plan, "w", encoding="utf-8") as f:
        f.write(f"#src\t{src_root}\n#dst\t{dst_root}\n")
        for r in rows:
            f.write("\t".join(map(str, r)) + "\n")
        for r, s in extra:
            f.write(f"EXTRA\t\t{r}\t{s}\t\n")
    summary: dict[str, list[int]] = {}
    for r in rows:
        v = summary.setdefault(r[0], [0, 0]); v[0] += 1; v[1] += r[3]
    v = summary.setdefault("EXTRA", [0, 0])
    for _, s in extra:
        v[0] += 1; v[1] += s
    lines = [f"plan {plan}"] + [f"  {k:9} {c:9,} files {b / 2**30:10.1f} GiB" for k, (c, b) in sorted(summary.items())]
    if "CLASH" in summary:
        lines.append(f"  NOT BACKED UP: {summary['CLASH'][0]:,} source files map to a place another source file takes (CLASH rows): change the map")
    if unsure:
        lines.append(f"  {unsure:,} of the files above have the same size but another file time: bw.py prove --plan <this plan> --times compares them")
    out("\n".join(lines))
    (sdir / "last-plan.txt").write_text(str(plan), encoding="utf-8")
    return str(plan)


# ---------------------------------------------------------------- apply

def copy_one(src: str, dst: str) -> None:
    os.makedirs(long(os.path.dirname(dst)), exist_ok=True)
    tmp = dst + TMP_SUFFIX
    before = os.stat(long(src))
    shutil.copyfile(long(src), long(tmp))
    shutil.copystat(long(src), long(tmp))
    after = os.stat(long(src))
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        os.remove(long(tmp))
        raise OSError("source changed during the copy; the next run takes it again")
    if os.path.getsize(long(tmp)) != after.st_size:
        os.remove(long(tmp))
        raise OSError("size mismatch after copy")
    os.rename(long(tmp), long(dst))


def old_name(path: str) -> str:
    """A free name beside path for the version that is replaced: name (old).ext, name (old 2).ext, ..."""
    base, ext = os.path.splitext(path)
    n = 1
    while True:
        p = f"{base} (old{'' if n == 1 else f' {n}'}){ext}"
        if not os.path.lexists(long(p)):
            return p
        n += 1


def pid_alive(pid: int) -> bool:
    """True if a process with this id is running. Never signals it (os.kill would end it on Windows)."""
    if pid <= 0:
        return False
    if os.name == "nt":
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def take_lock(sdir: Path) -> bool:
    """One bw.py run or apply per state folder. A lock whose process is gone is taken over."""
    sdir.mkdir(parents=True, exist_ok=True)
    lock = sdir / "bw.lock"
    try:
        held = int(lock.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        held = 0
    if held and held != os.getpid() and pid_alive(held):
        out(f"another bw.py (pid {held}) is working on {sdir}; nothing to do")
        return False
    lock.write_text(f"{os.getpid()} {datetime.now().isoformat(timespec='seconds')}\n")
    atexit.register(release_lock, lock)
    return True


def release_lock(lock: Path) -> None:
    """Remove the lock at exit if this process still holds it, so a reused pid never blocks a later run."""
    try:
        if int(lock.read_text().split()[0]) == os.getpid():
            lock.unlink()
    except (OSError, ValueError, IndexError):
        pass


def cmd_apply(a, plan_path=None) -> int:
    plan_path = plan_path or a.plan
    if not take_lock(Path(plan_path).parent):
        return 0
    do = set((a.do or "copy,move").split(","))
    limit = (a.limit_gb or 0) * 2**30
    src_root = dst_root = None
    sdir = Path(plan_path).parent
    journal = sdir / ("journal-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".tsv")
    done = {"COPY": [0, 0], "MOVE": [0, 0], "UPDATE": [0, 0], "FAIL": [0, 0]}
    moved = last_n = 0
    with open(plan_path, encoding="utf-8") as f, open(journal, "w", encoding="utf-8") as j:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if p[0] == "#src":
                src_root = p[1]; continue
            if p[0] == "#dst":
                dst_root = p[1]; j.write(f"#dst\t{dst_root}\n"); continue
            act = p[0]
            if act == "COPY" and "copy" in do:
                if limit and moved >= limit:
                    continue
                s, d, size = os.path.join(src_root, p[1]), os.path.join(dst_root, p[2]), int(p[3])
                if os.path.exists(long(d)):
                    j.write(f"SKIPEXISTS\t{p[1]}\t{p[2]}\n"); continue
                try:
                    copy_one(s, d)
                    j.write(f"COPY\t{p[1]}\t{p[2]}\n"); done["COPY"][0] += 1; done["COPY"][1] += size; moved += size
                except OSError as e:
                    j.write(f"FAIL\t{p[1]}\t{p[2]}\t{e}\n"); done["FAIL"][0] += 1
            elif act == "MOVE" and "move" in do:
                old, new = os.path.join(dst_root, p[2]), os.path.join(dst_root, p[4])
                if os.path.exists(long(new)) or not os.path.exists(long(old)):
                    j.write(f"SKIPMOVE\t{p[2]}\t{p[4]}\n"); continue
                try:
                    os.makedirs(long(os.path.dirname(new)), exist_ok=True)
                    os.rename(long(old), long(new))
                    j.write(f"MOVE\t{p[2]}\t{p[4]}\n"); done["MOVE"][0] += 1; done["MOVE"][1] += int(p[3])
                except OSError as e:
                    j.write(f"FAIL\t{p[2]}\t{p[4]}\t{e}\n"); done["FAIL"][0] += 1
            elif act == "CHANGED" and "update" in do:
                if limit and moved >= limit:
                    continue
                s, d, size = os.path.join(src_root, p[1]), os.path.join(dst_root, p[2]), int(p[3])
                try:
                    os.stat(long(s))
                    kept = old_name(d)
                    os.rename(long(d), long(kept))
                    try:
                        copy_one(s, d)
                    except OSError:
                        os.rename(long(kept), long(d))
                        raise
                    j.write(f"MOVE\t{p[2]}\t{os.path.relpath(kept, dst_root).replace(os.sep, '/')}\nCOPY\t{p[1]}\t{p[2]}\n")
                    done["UPDATE"][0] += 1; done["UPDATE"][1] += size; moved += size
                except OSError as e:
                    j.write(f"FAIL\t{p[1]}\t{p[2]}\t{e}\n"); done["FAIL"][0] += 1
            j.flush()
            n = done["COPY"][0] + done["MOVE"][0]
            if n and n % 500 == 0 and n != last_n:
                last_n = n
                out(f"  {done['COPY'][0]:,} copied ({done['COPY'][1] / 2**30:.1f} GiB), {done['MOVE'][0]:,} moved")
    out(f"journal {journal}")
    if getattr(a, "catalog", None) and done["MOVE"][0] + done["UPDATE"][0]:
        catalog_moves(a.catalog, journal)
    for k, (c, b) in done.items():
        out(f"  {k:5} {c:9,} {b / 2**30:10.1f} GiB")
    return 1 if done["FAIL"][0] else 0


def catalog_moves(db: str, journal: Path) -> None:
    """Rename moved files' rows in the target catalog, so verify checks files where they now
    are and the next index keeps their hashes instead of re-reading them."""
    con = db_open(db)
    for line in Path(journal).read_text(encoding="utf-8").splitlines():
        p = line.split("\t")
        if p[0] == "MOVE":
            con.execute("DELETE FROM files WHERE rel=?", (p[2],))
            con.execute("UPDATE files SET rel=? WHERE rel=?", (p[2], p[1]))
    con.commit()


def cmd_undo(a) -> int:
    lines = Path(a.journal).read_text(encoding="utf-8").splitlines()
    root = next((l.split("\t")[1] for l in lines if l.startswith("#dst\t")), None)
    n = 0
    for line in reversed(lines):
        p = line.split("\t")
        if p[0] != "MOVE":
            continue
        cur, back = os.path.join(root, p[2]), os.path.join(root, p[1])
        if os.path.exists(long(cur)) and not os.path.exists(long(back)):
            os.makedirs(long(os.path.dirname(back)), exist_ok=True)
            os.rename(long(cur), long(back))
            n += 1
    out(f"undid {n} moves; copies stay (they only add files)")
    return 0


# ---------------------------------------------------------------- verify

def cmd_verify(a) -> int:
    con = db_open(a.db)
    root = con.execute("SELECT v FROM meta WHERE k='root'").fetchone()[0]
    rows = con.execute("SELECT rel,size,fhash FROM files ORDER BY COALESCE(verified,0) LIMIT ?", (a.sample,)).fetchall()
    bad, saved = 0, time.monotonic()
    try:
        for rel, size, fh in rows:
            try:
                h = full_hash(os.path.join(root, rel))
            except OSError as e:
                out(f"UNREADABLE\t{rel}\t{e}"); bad += 1; continue
            if fh and fh != h:
                out(f"CORRUPT?\t{rel}\t(stored {fh[:12]} now {h[:12]}; check the other copy)"); bad += 1
            con.execute("UPDATE files SET fhash=?, verified=? WHERE rel=?", (h, int(time.time()), rel))
            if time.monotonic() - saved > 30:
                con.commit()
                saved = time.monotonic()
    finally:
        con.commit()  # a crash or Ctrl-C keeps what was already checked
    out(f"verified {len(rows):,} files, {bad} problems")
    return 1 if bad else 0


def cmd_prove(a, plan_path=None) -> int:
    """Read both copies of files the plan calls backed up. First those whose file time differs (smallest first),
    then never compared ones at random, then the longest ago. What it finds, the next plan shows."""
    plan_path = plan_path or a.plan
    sdir = Path(plan_path).parent
    missing = [str(p) for p in (Path(plan_path), sdir / "source.sqlite", sdir / "target.sqlite") if not p.is_file()]
    if missing:
        out(f"nothing compared: {', '.join(missing)} not found (a plan stays in its state folder)"); return 2
    if not take_lock(sdir):
        return 2
    tcon, scon = db_open(str(sdir / "target.sqlite")), db_open(str(sdir / "source.sqlite"))
    proof = {r[0]: r[1:] for r in tcon.execute("SELECT dst,src,size,smtime,tmtime,at FROM proof")}
    stime = dict(scon.execute("SELECT rel,mtime FROM files"))
    ttime = dict(tcon.execute("SELECT rel,mtime FROM files"))
    todo, src_root, dst_root = [], "", ""
    with open(plan_path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if p[0] == "#src":
                src_root = p[1]
            elif p[0] == "#dst":
                dst_root = p[1]
            elif p[0] in ("OK", "KEEP") and p[1] in stime and p[2] in ttime:
                size, sm, tm = int(p[3]), stime[p[1]], ttime[p[2]]
                last = proof.get(p[2])
                at = last[4] if last and last[:4] == (p[1], size, sm, tm) else 0
                if not at and abs(sm - tm) > 2:
                    key = (0, size)
                elif a.times:
                    continue
                else:
                    key = (1, random.random()) if not at else (2, at)
                todo.append((key, p[1], p[2], size, sm, tm))
    if not os.path.isdir(src_root) or not os.path.isdir(dst_root):
        out(f"nothing compared: source {src_root or '?'} or target {dst_root or '?'} is not mounted"); return 2
    todo.sort()
    limit = (a.limit_gb or 0) * 2**30
    n = same = bad = read = 0
    saved = time.monotonic()
    try:
        with ThreadPoolExecutor(2) as two:  # one reader per drive
            for _, rel, dst, size, sm, tm in todo[:a.sample]:
                if limit and read >= limit:
                    break
                s, d = os.path.join(src_root, rel), os.path.join(dst_root, dst)
                try:
                    job = two.submit(full_hash, d)
                    try:
                        hs = full_hash(s)
                    finally:
                        ht = job.result()
                    now = [(st.st_size, st.st_mtime_ns // 1_000_000_000) for st in (os.stat(long(s)), os.stat(long(d)))]
                except OSError as e:
                    out(f"UNREADABLE\t{rel}\t{e}"); bad += 1; continue
                if now != [(size, sm), (size, tm)]:
                    continue  # changed since the index; the next run sees it
                n += 1; read += size
                old = tcon.execute("SELECT fhash FROM files WHERE rel=?", (dst,)).fetchone()
                if hs == ht:
                    res = "same"; same += 1
                elif old and old[0] and old[0] != ht:
                    res = "damaged"; why = "the backup copy is not what it was at its last check"
                elif abs(sm - tm) <= 2:
                    res = "damaged"; why = "same file time: one of the two is damaged, or was rewritten within two seconds" + ("; the backup is as it was at its last check" if old and old[0] else "")
                else:
                    res = "stale"; why = f"the {'source' if sm > tm else 'backup'} is newer"
                if res != "same":
                    bad += 1
                    out(f"{res.upper()}\t{rel}\t{dst}\t{why}")
                if res != "damaged":
                    tcon.execute("UPDATE files SET fhash=?, verified=? WHERE rel=?", (ht, int(time.time()), dst))
                tcon.execute("INSERT OR REPLACE INTO proof VALUES(?,?,?,?,?,?,?)", (dst, rel, size, sm, tm, res, int(time.time())))
                if time.monotonic() - saved > 30:
                    tcon.commit()
                    saved = time.monotonic()
    finally:
        tcon.commit()
    out(f"compared {n:,} files on both drives ({read / 2**30:.1f} GiB): {same:,} the same, {bad} problems; {max(0, len(todo) - n):,} not looked at")
    return 1 if bad else 0


# ---------------------------------------------------------------- run

def resolve_roots(cfg: dict) -> bool:
    s, t = cfg["source"], cfg["target"]
    if s.get("root") and t.get("root"):  # explicit folders (tests, non-volume use)
        cfg["_src_root"], cfg["_dst_root"] = s["root"], t["root"]
        return os.path.isdir(s["root"]) and os.path.isdir(t["root"])
    sl = find_volume(s.get("label"), s.get("serial")) if not s.get("letter") else s["letter"]
    tl = find_volume(t.get("label"), t.get("serial"))
    if not sl or not tl:
        out(f"drive not mounted (source {sl}, target {tl}); nothing to do")
        return False
    cfg["_src_root"] = os.path.join(sl + "\\", s.get("path", ""))
    cfg["_dst_root"] = os.path.join(tl + "\\", t.get("path", ""))
    return True


def disk_health() -> list[dict]:
    """Windows' own health flag per physical disk (no admin needed). [] where unavailable."""
    if os.name != "nt":
        return []
    import subprocess
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Get-PhysicalDisk | Select-Object FriendlyName,HealthStatus,OperationalStatus,Size | ConvertTo-Json"],
                           capture_output=True, text=True, timeout=60)
        d = json.loads(r.stdout or "[]")
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    return d if isinstance(d, list) else [d]


def cmd_health(a) -> int:
    disks = disk_health()
    if not disks:
        out("disk health not available on this system"); return 0
    bad = 0
    for d in disks:
        ok = str(d.get("HealthStatus")) in ("Healthy", "0")
        bad += not ok
        out(f"{'ok  ' if ok else 'WARN'} {d.get('FriendlyName')}  {d.get('HealthStatus')}  "
            f"{(d.get('Size') or 0) / 1e12:.1f} TB")
    return 1 if bad else 0


def cmd_run(a) -> int:
    cfg = load_config(a.config)
    if not resolve_roots(cfg):
        return 0
    cmd_health(a)
    sdir = Path(cfg["state_dir"])
    if not take_lock(sdir):
        return 0
    ns = argparse.Namespace
    cmd_index(ns(root=cfg["_src_root"], db=str(sdir / "source.sqlite"), exclude=cfg.get("index_exclude", [])))
    cmd_index(ns(root=cfg["_dst_root"], db=str(sdir / "target.sqlite"), exclude=cfg.get("target_exclude", [])))
    plan = cmd_plan(a, cfg)
    if a.dry:
        return 0
    rc = cmd_apply(ns(do=a.do or cfg.get("auto_do", "copy"), limit_gb=a.limit_gb,
                      catalog=str(sdir / "target.sqlite")), plan)
    if cfg.get("verify_sample"):
        rc = cmd_verify(ns(db=str(sdir / "target.sqlite"), sample=cfg["verify_sample"])) or rc
    if cfg.get("prove_sample"):
        rc = cmd_prove(ns(sample=cfg["prove_sample"], limit_gb=cfg.get("prove_gb"), times=False), plan) or rc
    return rc

def cmd_dupes(a) -> int:
    """Report EXTRA target files whose content also lives elsewhere on the target. Read-only."""
    plan = Path(a.plan)
    dst_root, extra = None, []
    with open(plan, encoding="utf-8") as f:
        for line in f:
            c = line.rstrip("\n").split("\t")
            if c[0] == "#dst":
                dst_root = c[1]
            elif c[0] == "EXTRA" and len(c) > 3 and int(c[3]) >= a.min_mb * 2**20:
                extra.append((c[2], int(c[3])))
    if not dst_root or not os.path.isdir(dst_root):
        out(f"target root {dst_root} is not mounted"); return 2
    con = db_open(str(plan.parent / "target.sqlite"))
    by_size: dict[int, list[str]] = {}
    for rel, size in con.execute("SELECT rel,size FROM files WHERE size>=?", (int(a.min_mb * 2**20),)):
        by_size.setdefault(size, []).append(rel)
    rows, done = [], 0
    for rel, size in sorted(extra, key=lambda x: -x[1]):
        others = [r for r in by_size.get(size, []) if r != rel]
        if not others:
            continue
        q = ensure_qhash(con, dst_root, [rel] + others[:8])
        twin = next((o for o in others[:8] if q.get(rel) and q.get(o) == q.get(rel)), None)
        done += 1
        if done % 200 == 0:
            con.commit(); out(f"  checked {done:,} candidates")
        if twin:
            rows.append((rel, size, twin))
    con.commit()
    rep = plan.parent / f"dupes-{datetime.now().strftime('%Y%m%d-%H%M%S')}.tsv"
    with open(rep, "w", encoding="utf-8") as f:
        f.write("extra\tbytes\tsame_content_as\n")
        for r in rows:
            f.write("\t".join(map(str, r)) + "\n")
    tot = sum(r[1] for r in rows)
    out(f"dupes {rep}\n  {len(rows):,} EXTRA files ({tot / 2**30:.1f} GiB) duplicate another target file "
        f"(quick hash: size + first and last 1 MiB); nothing was deleted")
    return 0


def cmd_extract(a) -> int:
    """Copy EXTRA (target-only) files out to a folder so content that lives only on the
    backup gets a second copy. Copies only; keeps one of each duplicate pair from `dupes`."""
    plan = Path(a.plan)
    dst_root, extra = None, []
    only = [x.strip().strip("/") for x in (a.only or "").split(",") if x.strip()]
    with open(plan, encoding="utf-8") as f:
        for line in f:
            c = line.rstrip("\n").split("\t")
            if c[0] == "#dst":
                dst_root = c[1]
            elif c[0] == "EXTRA" and len(c) > 3 and (not only or under(c[2], only)):
                extra.append((c[2], int(c[3])))
    if not dst_root or not os.path.isdir(dst_root):
        out(f"target root {dst_root} is not mounted"); return 2
    skip: set[str] = set()
    if a.dupes:
        with open(a.dupes, encoding="utf-8") as f:
            next(f, None)
            for line in f:
                rel, _, twin = line.rstrip("\n").split("\t")[:3]
                if twin not in skip:
                    skip.add(rel)
    sdir = Path(a.state) if a.state else plan.parent
    if not take_lock(sdir):
        return 0
    os.makedirs(long(a.to), exist_ok=True)
    journal = sdir / ("extract-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".tsv")
    n = b = fails = skipped = 0
    with open(journal, "w", encoding="utf-8") as j:
        j.write(f"#from\t{dst_root}\n#to\t{a.to}\n")
        for rel, size in extra:
            if rel in skip:
                j.write(f"SKIPDUPE\t{rel}\n"); skipped += 1; continue
            s, d = os.path.join(dst_root, rel), os.path.join(a.to, rel)
            if os.path.exists(long(d)):
                j.write(f"SKIPEXISTS\t{rel}\n"); continue
            try:
                copy_one(s, d)
                j.write(f"COPY\t{rel}\n"); n += 1; b += size
            except OSError as e:
                j.write(f"FAIL\t{rel}\t{e}\n"); fails += 1
            j.flush()
            if n and n % 500 == 0:
                out(f"  {n:,} copied ({b / 2**30:.1f} GiB)")
    out(f"journal {journal}\n  COPY {n:,} ({b / 2**30:.1f} GiB)  SKIPDUPE {skipped:,}  FAIL {fails:,}")
    return 1 if fails else 0


def positive(v: str) -> int:
    n = int(v)
    if n < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bw.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("drives"); sp.add_parser("health")
    p = sp.add_parser("index"); p.add_argument("--root", required=True); p.add_argument("--db", required=True); p.add_argument("--exclude", action="append")
    p = sp.add_parser("stats"); p.add_argument("--db", required=True); p.add_argument("--depth", type=int, default=2); p.add_argument("--top", type=int, default=60)
    p = sp.add_parser("plan"); p.add_argument("--config", required=True)
    p = sp.add_parser("apply"); p.add_argument("--plan", required=True); p.add_argument("--do"); p.add_argument("--limit-gb", type=float)
    p = sp.add_parser("undo"); p.add_argument("--journal", required=True)
    p = sp.add_parser("verify"); p.add_argument("--db", required=True); p.add_argument("--sample", type=int, default=2000)
    p = sp.add_parser("prove"); p.add_argument("--plan", required=True); p.add_argument("--sample", type=positive, default=2000)
    p.add_argument("--limit-gb", type=float); p.add_argument("--times", action="store_true", help="only files whose time differs from the source")
    p = sp.add_parser("dupes"); p.add_argument("--plan", required=True); p.add_argument("--min-mb", type=float, default=1)
    p = sp.add_parser("extract"); p.add_argument("--plan", required=True); p.add_argument("--to", required=True)
    p.add_argument("--dupes"); p.add_argument("--only"); p.add_argument("--state")
    p = sp.add_parser("run"); p.add_argument("--config", required=True); p.add_argument("--dry", action="store_true")
    p.add_argument("--do"); p.add_argument("--limit-gb", type=float)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # a file name the console or the task's log cannot show must not end the run
        sys.stdout.reconfigure(errors="backslashreplace")
    if a.cmd == "drives":
        for v in volumes():
            out(f"{v['letter']}  {v['label']:<20} {v['serial']}  {v['fs']:<6} {v['free_gb']:>6}/{v['total_gb']} GiB free")
        return 0
    if a.cmd == "plan":
        cfg = load_config(a.config)
        if not resolve_roots(cfg):
            return 2
        cmd_plan(a, cfg)
        return 0
    return {"index": cmd_index, "stats": cmd_stats, "apply": cmd_apply, "undo": cmd_undo,
            "verify": cmd_verify, "prove": cmd_prove, "run": cmd_run, "dupes": cmd_dupes, "extract": cmd_extract, "health": cmd_health}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
