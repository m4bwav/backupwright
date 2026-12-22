# Changelog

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
