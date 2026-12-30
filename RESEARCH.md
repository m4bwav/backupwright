# Research: cold-mirror backup on Windows

Checked 2026-12-18. Next check due 2027-03-18 (Backblaze Q4/annual stats arrive about February 2027).

## Decisions this research drove

| Finding | Design response |
|---|---|
| NTFS checksums no file data. ReFS checksums data only with integrity streams on, and on a single disk it detects but cannot repair. | bw.py keeps its own hash catalog and `verify` scrubs a rolling sample. |
| Silent corruption is real: about 400,000 checksum mismatches across 1.53 M drives over 41 months, with an order of magnitude more on nearline disks (Bairavasundaram et al., FAST '08). | Scrub on every power-on; a full pass about once a year. |
| robocopy `/MIR` = `/E /PURGE`: deletions and ransomware damage on the source spread to the backup. | Never mirror deletions. Target-only files are reported (`EXTRA`). |
| FreeFileSync finds moves only from its second run, from its own database, and often misses folder renames. rclone `--track-renames` matches files only. Neither handles "target sometimes better organized" or duplicates inside the target. | Own planner: match by name+size, then size + quick hash (first and last 1 MiB); `keep_target` areas. |
| SnapRAID is parity over several data disks; with one data disk a mirror plus a hash catalog protects the same with less risk. | Not used. Revisit with a third drive. |
| Task Scheduler can trigger on Microsoft-Windows-Partition/Diagnostic event 1006, which fires on connect and disconnect alike. | `run` finds the drive by label/serial and exits quietly when it is absent. |
| Backblaze Q3 2026: drives of 14 TB and up under 1% annualized failure rate; 12 TB and smaller 2.70%. | Expect a failure every 5-8 years; replace at 5-6 years or when SMART 5/197/198 rise. |
| HDD prices up ~46% since September 2026; new 20-32 TB CMR drives about $38-44/TB. | A second cold drive kept offsite is the cheapest 3-2-1 step (about $760-880 for 20 TB). |
| No existing agent skill covers a Windows cold mirror (skills.sh/ClawHub backup skills are Linux, restic, cloud). | Build it. |

## Does "backed up" hold? (2026-12-29)

Preston (*Backup & Recovery*, 2007, Ch. 8) ranks the ways to verify a backup. Comparing its contents with the live files is the
strongest, and the only one that sees a stale copy; Ch. 23 lists what a copy program has to survive when files change under it.
Tested on a real mirror of 1.1 million files that had reported no problem for a week:

- 124,599 files that `plan` called `OK` had another file time than their source. In a random sample of 1,500 with a newer
  source, 150 (10%) had other contents at the same size, mostly small metadata files of an ebook manager, web pages and
  old project files. `verify` had confirmed such copies, because it hashes the backup only.
- The sample was compared by a separate script; `prove` was then run on 3,000 others and named 139.
- Not checked: how often `DAMAGED` occurs on real drives.

A mirror that is attached all the time can be reached by whatever damages the source. Power it on for the run only.

## 3-2-1 status

The source drive plus one cold mirror in the same house is 2 of 3. Cheapest next step: a
second drive rotated offsite, or at least an offsite copy of the irreplaceable part
(personal photos and documents, a few hundred GB).

## Unverified, check next pass

- blake2b throughput on this CPU (expect 0.8-1 GB/s per core; the disk is the bottleneck).
- smartctl on Windows needs admin; a non-admin SMART route.
- Exact payload fields of event 1006.

## Sources

- https://www.backblaze.com/blog/backblaze-drive-stats-for-q3-2026/
- https://learn.microsoft.com/windows-server/storage/refs/integrity-streams
- https://www.usenix.org/conference/fast-08/analysis-data-corruption-storage-stack
- https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/robocopy
- https://freefilesync.org/forum/viewtopic.php?p=7377
- https://forum.rclone.org/t/feature-question-how-does-rclone-track-renames-and-moves/32911
- https://www.mankier.com/1/snapraid
- https://www.elevenforum.com/t/small-app-script-that-will-warn-if-an-external-drive-is-not-connected.20206/page-2
- https://www.tomshardware.com/pc-components/hdds/hard-drive-prices-have-surged-by-an-average-of-46-percent-since-september-iconic-24tb-seagate-barracuda-now-usd500-as-ai-claims-another-victim
