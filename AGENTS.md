# backupwright

Agent plugin: one skill (`skills/backupwright/SKILL.md`) and one stdlib engine (`skills/backupwright/scripts/bw.py`).

- Test: `python tests/test_bw.py` (prints `ok`). Run it after any change to bw.py.
- The engine must never delete or overwrite: keep it that way, and keep a test for any new action.
- Personal config, drive serials and catalogs live in a private sidecar, never in this repo.
- Research and design reasons: `RESEARCH.md`. Handoff and log: `ai-docs/`.
