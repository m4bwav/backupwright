# GitHub wiki for backupwright (2026-12-20)

- Pages: Home, Getting-Started, Configuration, Commands, Safety-Rules, Scheduling, FAQ, Versions-and-Upgrading, _Sidebar, _Footer.
- Draft working copy: `../backupwright.wiki-draft` (sibling of the clone). Not pushed yet: the wiki repository does not exist until someone saves a first page at https://github.com/m4bwav/backupwright/wiki/_new (no API). Then: `wikiwright.py preflight m4bwav/backupwright --clone ../backupwright.wiki`, copy the draft pages in, commit, push, `wikiwright.py live m4bwav/backupwright ../backupwright.wiki`.
- Verification: every command line checked against `bw.py <cmd> --help` at 0.1.4; outputs shown for index, stats, verify come from a scratch two-file tree (not a published package; bw.py ships only from the repo). `health` output is marked skip (machine-specific). `python tests/test_bw.py` printed `ok`. `wikiwright.py check --version 0.1.4`: 0 errors. everwrite tells: 0 strong.
- Facts the README lacked: plan row types (OK, MOVE, COPY, KEEP, CHANGED, EXTRA); `.bwpart` landing name; verify prints UNREADABLE and exits 1 on problems; install-task.ps1 options (-Python, -TaskName, -Remove) and its 03:30 daily trigger; extract `--state` for running beside the mirror.
- Inaccuracies in shipped docs: none found. README listed only drives/run: fixed in the same PR as this note (commands table).
- Update procedure: on each release, update Commands, Versions-and-Upgrading, Home's version line and _Footer.
