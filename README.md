# backupwright

![Two hard drives with a teal arrow carrying a folder from one to the other](https://raw.githubusercontent.com/m4bwav/backupwright/main/.github/images/banner.jpg)

A poor man's RAID for people with a big media library, a second big drive, and no wish to pay for cloud storage.

You keep your files on one drive and a backup drive in a bay you switch on only for backups. backupwright keeps the two in step:

- **Catalogs both drives** into small SQLite files, so later runs only look at what changed.
- **Doesn't store anything twice.** If a file is already on the backup under a different folder, it gets moved there instead of copied again.
- **Follows your source layout**, except in areas where you say the backup is organized better.
- **Never deletes or overwrites.** Copies land under a temporary name first. Every action goes to a journal, and moves can be undone.
- **Catches bit rot.** Each power-on re-hashes a rolling sample of files, so the whole drive gets checked about once a year.
- **Runs without an agent.** A scheduled task starts the backup when the drive is switched on.

## Use

```
python skills/backupwright/scripts/bw.py drives
python skills/backupwright/scripts/bw.py run --config my-config.json --dry
python skills/backupwright/scripts/bw.py run --config my-config.json
powershell -File skills/backupwright/scripts/install-task.ps1 -Config my-config.json
```

Start from `skills/backupwright/references/config.example.json`. Keep your config outside this repo.

Install it as an agent plugin to get the skill, which handles the parts that need judgment: the folder map, which backup areas to keep, and what to do about duplicates.

Windows, Python 3.10+, no packages. MIT.
