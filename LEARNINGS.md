# Learnings

- L-001 `commit-per-file-kills-plan` (2026-12-18): committing SQLite after every hashed file and hashing name+size matches made the first plan run ~6 files/s on HDDs (22k/hour). Trust name+size, hash only size-only candidates, commit in batches: the 815k x 567k plan then finished in minutes.
- L-002 `python-copy-small-files-slow` (2026-12-18): shutil copy of audiobook-sized files ran ~20 MB/s drive to drive. Next: robocopy /MT as an optional copy engine.
- L-003 `old-backup-holds-only-copies` (2026-12-18): a long-lived backup drive can hold data the source no longer has (3.5 TB here). Always report EXTRA by folder and name-check it against the source before calling the backup a mirror.
