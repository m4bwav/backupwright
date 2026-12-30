---
name: backupwright
description: Keep a cold mirror drive (a backup disk powered on only for backups, a "poor man's RAID") in step with a source tree on Windows, without cloud and without storing anything twice. bw.py catalogs both drives, plans copies plus same-drive moves so the backup follows the source layout, applies them journaled, undoes moves, and scrubs for bit rot. Use on 'back up my drive', 'sync the backup drive', 'what isn't backed up', 'reorganize the backup drive', 'find duplicates on the backup', 'check the backup for corruption', 'is my backup any good', 'schedule the backup', 'refresh backupwright'. Not for cloud backup or for shelving new downloads (media-organizer).
---

# backupwright

One source tree, one cold mirror drive, no cloud. Everything mechanical lives in
`scripts/bw.py` (stdlib Python 3.10+), so the routine run needs no LLM. The agent's
job is the judgment the script cannot make: the folder map, which target areas
are better organized than the source, and what to do with target-only files.

## Files

- Engine: `scripts/bw.py` (`python bw.py -h`).
- Config and state: a private folder outside this repo (the sidecar). Config
  example: `references/config.example.json`. State holds `source.sqlite`,
  `target.sqlite`, `plan-*.tsv`, `journal-*.tsv`.
- Research and design reasons: `RESEARCH.md` at the repo root.

## Rules the engine keeps

- Drives are found by volume label or serial, never by letter. Not mounted means exit 0, nothing done.
- Never deletes. Never overwrites a file that differs. Copies land as `*.bwpart`, then rename after the size checks out.
- A file already on the target at another path is **moved** there (same-volume rename), not copied again.
- Areas listed in `keep_target` keep their target layout: a match there counts as backed up (`KEEP`).
- Every action is journaled before the next; `bw.py undo --journal J` reverses moves.
- Source deletions are not carried to the target. Target-only files are listed as `EXTRA` for review.

## Workflow

1. `bw.py drives` to confirm labels and serials. Put the serials in the config.
2. Index both: `bw.py index --root <src> --db state/source.sqlite`, same for the target.
   Incremental after the first run.
3. Study both layouts: `bw.py stats --db ... --depth 2`. Write the `map`: source
   prefix → target prefix, longest prefix wins, `null` target means "do not back up".
   The source layout wins by default; put target areas that are better organized in
   `keep_target` and say why in the config's `notes`.
4. `bw.py plan --config C`. Read the summary; spot-check `MOVE` and `CHANGED` rows.
   `CHANGED` (same path, other size or contents) is never overwritten: decide per file, or `apply --do update`
   after the user's yes: it copies the source and keeps the old version as `name (old).ext`.
   `CLASH` (two source files mapped to one place): only one is backed up, so change the map.
5. `bw.py apply --plan P --do move` first (fast renames), then `--do copy`
   (hours; run in the background). `--limit-gb` caps one session.
6. `bw.py verify --db state/target.sqlite --sample N` on each power-on: re-hashes the
   least recently checked files. A `CORRUPT?` line means restore that file from the other drive.
   It never looks at the source. `bw.py prove --plan P` does: it reads both copies and names `STALE` and `DAMAGED`
   pairs. `plan` trusts name and size, so say "backed up" only for what `prove` compared; run it with `--times` once
   after the first plan. `DAMAGED`: open both files, keep the good one.
7. Unattended: `bw.py run --config C` prints disk health (`bw.py health`), then does index, plan, apply (`auto_do`, default
   copies only), verify and prove samples. Schedule it with `scripts/install-task.ps1`.
8. Space on the target: `bw.py dupes --plan P [--min-mb N]` lists EXTRA files whose
   content (size + quick hash) also lives elsewhere on the target. Read-only; the
   user deletes what they choose.
9. Content only on the target: `bw.py extract --plan P --to DIR [--dupes T] [--only A,B]
   [--state S]` copies EXTRA files out (to a folder on the source drive) so they get
   a second copy, keeping one of each duplicate pair. Copies only; only after the
   user says yes, and not while another job is reading that drive.

## Organizing

The target should end up with one copy of each file, in the source's shelf layout
(for media libraries, the media-organizer conventions). Reorganizing the source
itself is the media-organizer's job; this skill only makes the mirror follow it.
Duplicates inside the target show up as `EXTRA` rows whose size and hash match a
claimed file: report them, never delete them unasked.

## Maintenance

Evergreen unit: research cadence and sources in `RESEARCH.md`, lessons in `LEARNINGS.md`.
