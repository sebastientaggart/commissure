# __SOLUTION_NAME__

## Start here

This solution was created __DATE__ by `commissure new` and does nothing yet. To build it:

1. **Add documents** to `intake/<batch>/`. `intake/README.md` says what goes there and what goes in `docs/` instead.
2. **Describe the job** in `docs/notes.md`: what it should do, for whom, what it should deliver, and any data or model constraints. Unknowns are fine: list them under Open questions.
3. **Open your coding agent in this folder** and ask it to investigate, for example: `Investigate this solution: follow .agents/commissure/skills/investigate-solution/SKILL.md.` It reads your notes, profiles your documents, drafts a contract in `AGENTS.md` for your approval, and stops. Then it builds one stage at a time, stopping after each for you to check.

The rest of this file is for whoever runs the solution later. Your agent fills it in as it builds, and replaces this section with what the solution does, for whom, and what it delivers.

A [Commissure](https://github.com/sebastientaggart/commissure) solution. Everything runs on this machine; input documents in `intake/` and results in `workspace/` never leave it and are never committed.

## Setup

Requires [`uv`](https://docs.astral.sh/uv/):

```sh
uv sync
```

## Run

From this folder (`commissure` defaults to `recipe/` and `workspace/` here):

```sh
# Register a folder of documents and ingest it (one source per batch)
uv run commissure run --step ingest --source intake/<batch> --role corpus --json

# Extract text; scanned pages need --parser ocr and the tesseract binary
uv run commissure run --step parse --json

# TODO: the recipe's stages, in order
uv run commissure run --step <stage> --json

# Results, and /review to sample and grade them against the originals
uv run commissure serve
```

## Back up

Review verdicts, recorded in `/review` or with `commissure review`, are the one thing here that can't be rebuilt. Everything else comes back from `intake/` and `recipe/`; verdicts live only in `workspace/state.db`. Back it up after every review session with SQLite's own copy, which is safe while a run or review is writing:

```sh
sqlite3 workspace/state.db ".backup '/path/to/backups/state-$(date +%F).db'"

# Without the sqlite3 binary (Windows, slim Linux images), the same copy through uv:
uv run python -c "import sqlite3,sys; d=sqlite3.connect(sys.argv[2]); sqlite3.connect(sys.argv[1]).backup(d); d.close()" workspace/state.db "/path/to/backups/state-$(date +%F).db"
```

In PowerShell, write `$(Get-Date -Format yyyy-MM-dd)` for `$(date +%F)`. Check a backup before relying on it: it should print `ok` and the verdict count the live database has.

```sh
sqlite3 /path/to/backups/state-<date>.db "PRAGMA integrity_check; SELECT count(*) FROM verdicts;"
uv run python -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print(c.execute('PRAGMA integrity_check').fetchone()[0], c.execute('SELECT count(*) FROM verdicts').fetchone()[0])" /path/to/backups/state-<date>.db
```

Never copy a live `state.db` with `cp` or a file-sync tool: committed changes can still sit in `state.db-wal`, and a copy without it is behind or corrupt. Point Time Machine, restic, or rsync at the backup files instead.

To restore, stop `run` and `serve`, move `workspace/state.db`, `state.db-wal`, and `state.db-shm` aside, and copy the backup in as `workspace/state.db`.

More (a full workspace backup, continuous copies, a text record of verdicts in git): `.agents/commissure/docs/guide.md`, "Keeping Verdicts".

## Layout

```text
AGENTS.md, CLAUDE.md   the solution's contract for coding agents (core's rules are in .agents/commissure/)
recipe/                the code: stages, schemas, interface
tests/                 tests and small synthetic fixtures (uv run pytest)
docs/                  reference documents and operator notes
intake/                input documents (local; only intake/README.md is tracked)
workspace/             state.db, blobs/, outputs/ (created by the first run; local)
CHANGELOG.md           one entry per released version
```

## Releasing

Bump `version` in `pyproject.toml`, add its entry to `CHANGELOG.md`, run `uv run pytest`, commit, and tag `v<version>`. The repository at that tag is the release.
