"""End-to-end check of bw.py on a throwaway source/target pair. Run: python tests/test_bw.py"""
import argparse
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

BW = Path(__file__).resolve().parents[1] / "skills" / "backupwright" / "scripts" / "bw.py"


def w(p: Path, data: bytes):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def bw(*args):
    r = subprocess.run([sys.executable, str(BW), *args], capture_output=True, text=True)
    assert r.returncode in (0, 1), r.stderr
    return r.stdout


def main():
    t = Path(tempfile.mkdtemp())
    src, dst, st = t / "src", t / "dst", t / "state"
    big = os.urandom(300_000)
    w(src / "Audio Books/Standard Works/Author/book.m4b", big)          # exists elsewhere on target -> MOVE
    w(src / "Books/new.epub", b"new book")                              # missing -> COPY
    w(src / "Same/ok.txt", b"same")                                     # identical -> OK
    w(src / "Diff/c.txt", b"newer text")                                # same path, other size -> CHANGED
    w(dst / "Diff/c.txt", b"older")
    w(src / "Kept/x.bin", os.urandom(200_000))                          # target layout kept -> KEEP
    w(src / "Skip/junk.tmp", b"junk")                                   # excluded
    w(dst / "Old Place/book.m4b", big)
    w(dst / "Same/ok.txt", b"same")
    w(dst / "Better/x.bin", (src / "Kept/x.bin").read_bytes())
    w(dst / "Mine/only.txt", b"target only")                            # EXTRA
    w(dst / "Mine/twin.bin", (src / "Kept/x.bin").read_bytes())         # EXTRA duplicating Better/x.bin
    cfg = {"source": {"root": str(src)}, "target": {"root": str(dst)}, "state_dir": str(st),
           "exclude": ["Skip"], "keep_target": ["Better"], "map": [["", ""]], "verify_sample": 100}
    cp = t / "c.json"
    cp.write_text(json.dumps(cfg))
    o = bw("run", "--config", str(cp), "--do", "copy,move")
    assert "UNREADABLE" not in o, "run's verify must see moved files at their new paths: " + o
    assert (dst / "Books/new.epub").read_bytes() == b"new book", o
    assert (dst / "Audio Books/Standard Works/Author/book.m4b").exists(), o
    assert not (dst / "Old Place/book.m4b").exists(), o
    assert (dst / "Better/x.bin").exists() and not (dst / "Kept/x.bin").exists(), o
    assert (dst / "Mine/only.txt").exists(), "never deletes"
    assert not (dst / "Skip").exists()
    plan = Path((st / "last-plan.txt").read_text()).read_text()
    for tag in ("MOVE\t", "COPY\t", "OK\t", "KEEP\t", "EXTRA\t"):
        assert tag in plan, tag
    assert "Diff/c.txt\t10\ttarget size 5\n" in plan, "CHANGED names the target file's size"
    assert (dst / "Diff/c.txt").read_bytes() == b"older", "never overwrites a file that differs"
    o = bw("dupes", "--plan", (st / "last-plan.txt").read_text(), "--min-mb", "0.1")
    rep = Path(o.split()[1]).read_text()
    assert "Mine/twin.bin" in rep and "Mine/only.txt" not in rep, rep
    assert (dst / "Mine/twin.bin").exists(), "dupes never deletes"
    out_dir = t / "fromtarget"
    o = bw("extract", "--plan", (st / "last-plan.txt").read_text(), "--to", str(out_dir),
           "--dupes", o.split()[1], "--state", str(t / "xstate"))
    assert (out_dir / "Mine/only.txt").read_bytes() == b"target only", o
    assert not (out_dir / "Mine/twin.bin").exists(), "duplicate skipped"
    assert (dst / "Mine/only.txt").exists(), "extract never deletes"
    o = bw("extract", "--plan", (st / "last-plan.txt").read_text(), "--to", str(out_dir), "--state", str(t / "xstate"))
    assert "COPY 1 " in o and "FAIL 0" in o, o   # only twin.bin; only.txt already there
    j = sorted(st.glob("journal-*.tsv"))[-1]
    bw("undo", "--journal", str(j))
    assert (dst / "Old Place/book.m4b").exists(), "undo restores moves"
    # second run after undo plans the move again, and a corrupted target byte is caught by verify
    bw("verify", "--db", str(st / "target.sqlite"))           # stores full hashes
    p = dst / "Same/ok.txt"
    m = p.stat().st_mtime
    p.write_bytes(b"sAme")
    os.utime(p, (m, m))                                         # bit rot keeps size and mtime
    o = bw("verify", "--db", str(st / "target.sqlite"))
    assert "CORRUPT?\tSame/ok.txt" in o, o
    # verify that dies part-way keeps the files it already checked
    spec = importlib.util.spec_from_file_location("bw_mod", BW)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    db, real, calls = str(st / "target.sqlite"), mod.full_hash, []
    con = sqlite3.connect(db)
    con.execute("UPDATE files SET verified=0")
    con.commit(); con.close()

    def dies_on_second(path):
        calls.append(path)
        if len(calls) == 2:
            raise MemoryError
        return real(path)
    mod.full_hash = dies_on_second
    try:
        mod.cmd_verify(argparse.Namespace(db=db, sample=100))
        raise AssertionError("the MemoryError must not be hidden")
    except MemoryError:
        pass
    con = sqlite3.connect(db)
    n = con.execute("SELECT COUNT(*) FROM files WHERE verified>0").fetchone()[0]
    con.close()
    assert n == 1, f"progress lost: {n} files saved"
    # a live process holding the lock blocks a second apply; a dead pid is taken over
    plans = sorted(st.glob("plan-*.tsv"))
    holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        (st / "bw.lock").write_text(f"{holder.pid} test\n")
        o = bw("apply", "--plan", str(plans[-1]))
        assert "another bw.py" in o, o
    finally:
        holder.kill(); holder.wait()
    o = bw("apply", "--plan", str(plans[-1]))
    assert "another bw.py" not in o, o
    o = bw("health")
    assert "Healthy" in o or "not available" in o or "WARN" in o, o
    print("ok")


if __name__ == "__main__":
    main()
