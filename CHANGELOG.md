# Changelog

## 0.1.2 - 2026-12-18
- bw.py dupes: read-only report of EXTRA target files that duplicate another target file (size + quick hash), with the GiB they hold.

## 0.1.1 - 2026-12-18
- run and apply take a per-state-folder lock (state/bw.lock) so a scheduled run never overlaps a running copy; a lock left by a dead process is taken over.

## 0.1.0 - 2026-12-18
- bw.py: drives, index, stats, plan, apply, undo, verify, run.
- Plans copies, same-drive moves (no second copy), KEEP areas, EXTRA and CHANGED review rows.
- install-task.ps1: Task Scheduler on disk-attach event 1006 plus a daily fallback.
