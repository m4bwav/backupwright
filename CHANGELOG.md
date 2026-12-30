# Changelog

## 0.2.0 - 2026-12-29
- `bw.py prove`: reads the backup copy and its source and compares the contents. `plan` compares name and size only, and `verify` takes its first hash from the backup itself, so a stale or bad copy passed both for ever. Files whose time differs from the source come first, then ones never compared, then the longest ago. `STALE` pairs show as `CHANGED` in the next plan, a mismatch between files of the same time as `DAMAGED`; `apply` never touches a `DAMAGED` row. Config `prove_sample` and `prove_gb` add it to `run`.
- `plan` says how many files have the same size but another file time.
- `apply --do update` (never by default): replaces a `CHANGED` file and keeps the old version beside it as `name (old).ext`. `undo` does not reverse it.
- `plan`: two source files that map to one place give a `CLASH` row and a warning; until now both counted as backed up. A file whose place holds a file of another size under other capitals is `CHANGED`; it was planned as a move that never happened.
- A file name the console or the task's log cannot show no longer ends a run.
- `prove` holds the same lock as `apply` and `run`, and exits 2 when it could compare nothing (no plan, no catalog, a drive missing).
- A file that changes while it is copied is refused (`FAIL`, taken again by the next run). Until now only a change of size was noticed.
- `index` counts the links, files and folders it could not take: `NOT INDEXED, so not backed up`.
- `run` ends with exit 1 when `verify` or `prove` finds a problem.
- because: W. Curtis Preston, *Backup & Recovery* (O'Reilly, 2007), Ch. 2, 8 and 23; measured in RESEARCH.md

## 0.1.8 - 2026-12-22
- bw.py plan: a `CHANGED` row now shows the size of the target file; it printed the modification time as "target size".

## 0.1.7 - 2026-12-22
- bw.py verify: saves its progress every 30 s and when it stops early, so a crash no longer discards the files already checked. Hashing reuses one 1 MiB buffer instead of allocating 8 MiB per read (a run died with MemoryError on a busy machine).

## 0.1.6 - 2026-12-20
- bw.py: a run removes its bw.lock when it exits, so a later process that reuses the pid never makes the scheduled task stand down.

## 0.1.5 - 2026-12-20
- bw.py run: after the apply, moved files are renamed in the target catalog, so the verify pass checks them at their new paths (it reported every moved file as UNREADABLE) and the next index keeps their hashes instead of re-reading them.

## 0.1.4 - 2026-12-20
- bw.py health: Windows health flag per physical disk (no admin needed); `run` prints it before every mirror pass.

## 0.1.3 - 2026-12-20
- bw.py extract: copy EXTRA (target-only) files out to a folder so content that lives only on the backup gets a second copy; skips one of each duplicate pair from a dupes report; copies only, journaled, own --state lock.

## 0.1.2 - 2026-12-18
- bw.py dupes: read-only report of EXTRA target files that duplicate another target file (size + quick hash), with the GiB they hold.

## 0.1.1 - 2026-12-18
- run and apply take a per-state-folder lock (state/bw.lock) so a scheduled run never overlaps a running copy; a lock left by a dead process is taken over.

## 0.1.0 - 2026-12-18
- bw.py: drives, index, stats, plan, apply, undo, verify, run.
- Plans copies, same-drive moves (no second copy), KEEP areas, EXTRA and CHANGED review rows.
- install-task.ps1: Task Scheduler on disk-attach event 1006 plus a daily fallback.
