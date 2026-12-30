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


def catalogued(t: Path, files: dict, **cfg) -> tuple[Path, Path, Path, str]:
    """Two trees from {name: (source bytes, source time, backup bytes, backup time)}; returns src, dst, state, config."""
    src, dst, st = t / "src", t / "dst", t / "state"
    src.mkdir(parents=True); dst.mkdir()
    for name, (a, ta, b, tb) in files.items():
        for root, data, at in ((src, a, ta), (dst, b, tb)):
            if data is not None:
                w(root / name, data)
                os.utime(root / name, (at, at))
    cp = t / "c.json"
    cp.write_text(json.dumps({"source": {"root": str(src)}, "target": {"root": str(dst)}, "state_dir": str(st), "map": [["", ""]], **cfg}))
    return src, dst, st, str(cp)


def test_prove():
    """Same name and size is not proof: a stale copy and a damaged one are found, planned and kept apart."""
    T = 1_700_000_000
    src, dst, st, cp = catalogued(Path(tempfile.mkdtemp()), {
        "stale.opf": (b"new tag", T + 900, b"old tag", T), "touched.txt": (b"same", T + 900, b"same", T),
        "rot.bin": (b"good", T, b"g0od", T), "fine.bin": (b"fine", T, b"fine", T), "empty": (b"", T + 900, b"", T),
        "Keep/k.bin": (b"k" * 50, T, None, 0), "Shelf/k.bin": (None, 0, b"K" * 50, T)}, keep_target=["Shelf"])
    o = bw("run", "--config", cp)
    plan = (st / "last-plan.txt").read_text()
    assert "3 of the files above have the same size but another file time" in o, o
    assert "CHANGED" not in o and "DAMAGED" not in o, "nothing compared yet"
    o = bw("prove", "--plan", plan, "--times")
    assert "STALE\tstale.opf\tstale.opf\tthe source is newer" in o and "compared 3 files" in o and "2 the same" in o, o
    o = bw("prove", "--plan", plan)
    assert "DAMAGED\trot.bin" in o and "DAMAGED\tKeep/k.bin\tShelf/k.bin" in o, o
    o = bw("run", "--config", cp)                               # default --do: finds, changes nothing
    plan = Path((st / "last-plan.txt").read_text())
    text = plan.read_text()
    assert "CHANGED\tstale.opf" in text and "DAMAGED\trot.bin" in text and "DAMAGED\tKeep/k.bin" in text, text
    assert "OK\ttouched.txt" in text and "another file time" not in o, o
    assert (dst / "stale.opf").read_bytes() == b"old tag"
    w(dst / "stale (old).opf", b"taken")
    o = bw("run", "--config", cp, "--do", "copy,update")
    assert (dst / "stale.opf").read_bytes() == b"new tag" and (dst / "stale (old 2).opf").read_bytes() == b"old tag", o
    assert (dst / "stale (old).opf").read_bytes() == b"taken" and (dst / "rot.bin").read_bytes() == b"g0od", "damage is never copied"
    o = bw("run", "--config", cp)
    assert "CHANGED" not in o, o
    w(src / "touched.txt", b"SAME")                              # a new date: the old proof no longer counts
    assert "1 of the files above" in bw("run", "--config", cp)
    # a copy that rotted since its last check is told from a stale one, although the times differ too
    src, dst, st, cp = catalogued(Path(tempfile.mkdtemp()), {"a.bin": (b"abcd", T + 900, b"abcd", T)}, verify_sample=9)
    bw("run", "--config", cp)
    w(dst / "a.bin", b"abXd"); os.utime(dst / "a.bin", (T, T))
    o = bw("prove", "--plan", (st / "last-plan.txt").read_text())
    assert "DAMAGED\ta.bin" in o and "last check" in o, o
    o = bw("verify", "--db", str(st / "target.sqlite"))
    assert "CORRUPT?\ta.bin" in o, "prove keeps the hash of the good copy"
    r = subprocess.run([sys.executable, str(BW), "prove", "--plan", "x", "--sample", "0"], capture_output=True, text=True)
    assert r.returncode == 2 and "1 or more" in r.stderr


def test_source_changes_during_copy():
    """A file that changes while it is copied is a mix of two versions: it must not reach its final name."""
    spec = importlib.util.spec_from_file_location("bw_copy", BW)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    t = Path(tempfile.mkdtemp())
    real = mod.shutil.copyfile

    def busy(s, d):                                              # same length, new contents: the size check is blind to it
        real(s, d)
        w(t / "db.bin", b"BBBB"); os.utime(t / "db.bin", (5, 5))
    w(t / "db.bin", b"AAAA")
    mod.shutil.copyfile = busy
    try:
        mod.copy_one(str(t / "db.bin"), str(t / "out" / "db.bin"))
        raise AssertionError("the change went unnoticed")
    except OSError as e:
        assert "changed during the copy" in str(e), e
    finally:
        mod.shutil.copyfile = real
    assert not list((t / "out").iterdir()), "neither the copy nor its .bwpart stays"


def test_two_sources_one_place():
    """Only one of them can be backed up: the plan says so, and update does not swap them on every run."""
    src, dst, st, cp = catalogued(Path(tempfile.mkdtemp()), {
        "A/x.txt": (b"from A", 5, None, 0), "Down/A/x.txt": (b"from Down", 9, None, 0),
        "A/y.txt": (b"111", 5, b"111", 5), "Down/A/y.txt": (b"222", 9, None, 0)}, map=[["", ""], ["Down", ""]], prove_sample=9)
    for _ in range(3):
        o = bw("run", "--config", cp, "--do", "copy,move,update")
        text = Path((st / "last-plan.txt").read_text()).read_text()
        assert "CLASH\tDown/A/x.txt\tA/x.txt\t9\tsame place as A/x.txt" in text and "NOT BACKED UP: 2 source files" in o, o
    assert sorted(p.name for p in dst.rglob("*.txt")) == ["x.txt", "y.txt"]
    assert (dst / "A/x.txt").read_bytes() == b"from A" and (dst / "A/y.txt").read_bytes() == b"111"


def test_other_capitals():
    """Windows: a file of another size under other capitals holds the place. A move there never happens."""
    if os.name != "nt":
        return
    src, dst, st, cp = catalogued(Path(tempfile.mkdtemp()), {
        "Read Me.bin": (b"new edition", 9, None, 0), "Read me.bin": (None, 0, b"old", 5), "else/Read Me.bin": (None, 0, b"new edition", 9)})
    bw("run", "--config", cp, "--do", "copy,move,update")
    text = Path((st / "last-plan.txt").read_text()).read_text()
    assert "CHANGED\tRead Me.bin\tRead me.bin" in text, text
    assert (dst / "Read me.bin").read_bytes() == b"new edition" and (dst / "Read me (old).bin").read_bytes() == b"old"


def test_prove_says_when_it_could_not():
    """Nothing compared is not the same as nothing wrong; a name the log cannot show ends nothing."""
    src, dst, st, cp = catalogued(Path(tempfile.mkdtemp()), {"\u65e5\u672c.txt": (b"new", 9_000, b"old", 5)})
    env = {k: v for k, v in os.environ.items() if k != "PYTHONUTF8"} | {"PYTHONIOENCODING": "cp1252"}
    run = lambda *a: subprocess.run([sys.executable, str(BW), *a], capture_output=True, env=env)
    bw("run", "--config", cp)
    plan = (st / "last-plan.txt").read_text()
    r = run("prove", "--plan", plan)
    assert r.returncode == 1 and b"STALE" in r.stdout and b"compared 1 files" in r.stdout, r
    away = st.parent / "away"
    w(away / "plan.tsv", Path(plan).read_bytes())
    assert run("prove", "--plan", str(away / "plan.tsv")).returncode == 2 and not list(away.glob("*.sqlite")), "no catalog there"
    assert run("prove", "--plan", str(st / "none.tsv")).returncode == 2
    lock = st / "bw.lock"
    lock.write_text(f"{os.getpid()} now")                        # this test is alive, so it holds the lock
    r = run("prove", "--plan", plan)
    assert r.returncode == 2 and b"another bw.py" in r.stdout, r
    lock.unlink()
    dst.rename(dst.with_name("gone"))
    r = run("prove", "--plan", plan)
    assert r.returncode == 2 and b"not mounted" in r.stdout, r


def test_prove_order_limit_and_what_it_leaves_out():
    """Smallest first, stop at the size limit, and no verdict on a file that changed since the index"""
    T = 1_700_000_000
    src, dst, st, cp = catalogued(Path(tempfile.mkdtemp()), {
        "big": (b"B" * 3000, T + 900, b"b" * 3000, T), "small": (b"S" * 10, T + 900, b"s" * 10, T), "mid": (b"M" * 2000, T + 900, b"m" * 2000, T)})
    bw("run", "--config", cp)
    plan = (st / "last-plan.txt").read_text()
    o = bw("prove", "--plan", plan, "--sample", "1")
    assert "STALE\tsmall" in o and "compared 1 files" in o, o
    o = bw("prove", "--plan", plan, "--limit-gb", "0.000001")     # about 1,000 bytes: the file that passes it is the last one
    assert "STALE\tmid" in o and "compared 1 files" in o, o
    os.utime(src / "big", (T + 5, T + 5))
    o = bw("prove", "--plan", plan, "--times")
    assert "compared 0 files" in o and "big" not in o, o


def test_run_after_an_update():
    """run says it by its exit code, and an update is no damage in the eyes of verify"""
    T = 1_700_000_000
    src, dst, st, cp = catalogued(Path(tempfile.mkdtemp()), {"a.bin": (b"new", T + 900, b"old", T)}, verify_sample=9, prove_sample=9)
    r = subprocess.run([sys.executable, str(BW), "run", "--config", cp], capture_output=True, text=True)
    assert r.returncode == 1 and "STALE\ta.bin" in r.stdout, r
    r = subprocess.run([sys.executable, str(BW), "run", "--config", cp, "--do", "update"], capture_output=True, text=True)
    assert r.returncode == 0 and "CORRUPT" not in r.stdout and (dst / "a (old).bin").read_bytes() == b"old", r


def test_update_puts_the_old_file_back():
    """The drive is full: the copy fails, and the backup is what it was"""
    spec = importlib.util.spec_from_file_location("bw_full", BW)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    src, dst, st, cp = catalogued(Path(tempfile.mkdtemp()), {"a.txt": (b"longer", 9, b"old", 5)})
    bw("run", "--config", cp)
    real = mod.shutil.copyfile

    def full(a, b):
        raise OSError(28, "No space left on device")
    mod.shutil.copyfile = full
    try:
        assert mod.main(["apply", "--plan", (st / "last-plan.txt").read_text(), "--do", "update"]) == 1
    finally:
        mod.shutil.copyfile = real
        mod.release_lock(st / "bw.lock")
    assert [(f.name, f.read_bytes()) for f in dst.iterdir()] == [("a.txt", b"old")]


def test_a_proof_belongs_to_one_source():
    """The map now sends another file of the same size and time to that place"""
    src, dst, st, cp = catalogued(Path(tempfile.mkdtemp()), {
        "A/x": (b"one", 900, None, 0), "B/x": (b"two", 900, None, 0), "x": (None, 0, b"one", 5)}, map=[["A", ""], ["B", None]], prove_sample=9)
    assert "1 the same" in bw("run", "--config", cp) and "another file time" not in bw("run", "--config", cp)
    c = json.loads(Path(cp).read_text())
    Path(cp).write_text(json.dumps({**c, "map": [["B", ""], ["A", None]]}))
    o = bw("run", "--config", cp)
    assert "1 of the files above have the same size but another file time" in o and "STALE\tB/x\tx" in o, o


def test_left_out():
    """Links are not followed; the index says so."""
    t = Path(tempfile.mkdtemp())
    w(t / "a" / "f.txt", b"x")
    try:
        os.symlink(t / "a" / "f.txt", t / "a" / "l.txt")
    except OSError:
        return                                                   # Windows without the right to make links
    o = bw("index", "--root", str(t / "a"), "--db", str(t / "s.sqlite"))
    assert "NOT INDEXED, so not backed up: 1: link l.txt" in o, o


def main():
    test_prove()
    test_source_changes_during_copy()
    test_two_sources_one_place()
    test_other_capitals()
    test_prove_says_when_it_could_not()
    test_prove_order_limit_and_what_it_leaves_out()
    test_run_after_an_update()
    test_update_puts_the_old_file_back()
    test_a_proof_belongs_to_one_source()
    test_left_out()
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
