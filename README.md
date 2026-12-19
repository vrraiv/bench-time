# bench-time — Court Delay Observatory

Reproducible pipeline (and, later, a static site) measuring how long cases take in Ontario's
courts and the federal courts, framed as a court-resourcing / access-to-justice question.

- Spec: `docs/HANDOFF.md`. Conventions for coding sessions: `CLAUDE.md`.
- Verified sources, terms and robots findings: `docs/sources.md`. Estimands: `docs/methods.md`.

## Quick start

```
uv sync                       # Python 3.12 env (uv.toml uses copy link mode)
export COURTDELAY_CONTACT="you@example.org"   # goes into the User-Agent; required for Tier 2
uv run pytest
uv run courtdelay list        # registered sources
uv run courtdelay fetch s1    # fetch + parse + validate one source (cached, rate-limited)
uv run courtdelay fetch s9 --no-fetch   # re-parse cached raw files only
```

`data/manifest.jsonl` (also gitignored; backed up with the raw files); processed Parquet goes to `data/processed/` (gitignored).

## Backups

`scripts/backup.sh` makes encrypted restic backups of `data/raw`, `data/processed`, the request log
and `data/review`. restic encrypts everything before it leaves the machine. Three repositories,
each named by a project-specific environment variable (so other projects on the same machine
cannot write here by accident); passwords live in files outside the repository and in the owner's
password manager, and none of it is stored here (header of `scripts/backup.sh`):

- **Primary** (`COURTDELAY_RESTIC_REPOSITORY`): the private R2 bucket `bench-time-backup`.
  `scripts/backup_if_changed.ps1` runs hourly from Windows Task Scheduler and backs up when the
  data changed since the last good backup; the weekly refresh backs up when its crawls end.
- **Secondary** (`COURTDELAY_RESTIC_SECONDARY`): the OneDrive folder used until 2026-12-18, kept as
  a weekly second copy. `scripts/backup.sh migrate` copies its full snapshot history to the primary.
- **Open data** (`COURTDELAY_RESTIC_OPENDATA_REPOSITORY`): the private R2 bucket
  `bench-time-opendata`, holding only the six Tier 1 open-data sources, with its own password. The
  GitHub workflows restore their cache from it and save their responses and request logs to it.

Docket pages that are re-checked are replaced in the cache, so their earlier states exist only in
the snapshots; nothing is ever pruned, and R2 bucket-lock rules on `bench-time-backup` stop the
backup's data, index, snapshots and keys from being deleted or overwritten by anyone. Known
gap (owner, 2026-12-18): the preview deploy's `CLOUDFLARE_API_TOKEN` has account-wide R2 admin
rights, so in principle it could remove the lock rules; it cannot read the encrypted backup, and
the OneDrive copy is outside Cloudflare. Closing it means a separate bucket-scoped token for the
deploy's R2 step. With the
code in this repository and a restored `data/raw`, `uv run courtdelay fetch <source> --no-fetch`
and `uv run courtdelay build` rebuild every table; `scripts/backup.sh restore-test` checks that.

## Scheduled refreshes

None of the refreshes commits to `main`.

- **Weekly, on the owner's machine** (`scripts/weekly_refresh.ps1`, Sunday night): the court-file
  sources (Federal Court and Federal Court of Appeal, Tax Court, Supreme Court), then the
  open-data pages below once more, then the backups.
- **On GitHub Actions, run by hand** when the owner's machine is off: Statistics Canada tables
  (`.github/workflows/statcan-refresh.yml`) and the statistics pages the courts publish (Supreme
  Court, Ontario Court of Justice, Federal Court, Federal Court of Appeal) and federal judicial
  vacancies (`.github/workflows/court-pages-refresh.yml`). They start from the open-data backup,
  save what they download back to it, and refuse to start on Sunday night while the owner's
  machine is using the same sites.

The GitHub runs open a pull request only when a published table's data has changed. The pull
request also updates `site/src/data/source_vintage.json`, the fetch date of the data behind the
tables of each open-data source. `courtdelay build` compares that date with the local copy of the
source: when the local copy is older, it leaves that source's tables as committed and says which
source to refresh, so a local build cannot replace newer figures with older ones. The weekly
refresh brings the local copy up to date; to do it at once, run
`uv run courtdelay fetch <source> --refresh` (for example `s8`). `--refresh` requests open-data
pages again even when they are cached; a failed answer never replaces a good cached copy.
