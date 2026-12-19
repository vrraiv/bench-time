#!/usr/bin/env bash
# Encrypted, incremental backups with restic (owner decisions 2026-11-17 and 2026-12-18).
#
#   scripts/backup.sh                   back up data/raw, data/processed, data/manifest.jsonl and
#                                       data/review to the primary repository, then a quick check
#   scripts/backup.sh hourly            the same without the repository check (backup_if_changed.ps1)
#   scripts/backup.sh secondary         the same backup to the secondary repository (weekly copy)
#   scripts/backup.sh restore-test [folder]   restore data/raw into an empty folder, re-parse every
#                                       source from it with --no-fetch and compare the parsed
#                                       tables' row counts with data/processed (slow; monthly)
#   scripts/backup.sh opendata          back up the open-data sources only to the open-data
#                                       repository that the GitHub workflows restore from
#   scripts/backup.sh verify            deeper check of the primary: read 5% of packs + restore 25
#                                       random cached responses and compare their SHA-256 with the
#                                       fetch-time sidecars
#   scripts/backup.sh list              list the primary's snapshots
#   scripts/backup.sh migrate           once: create the primary with the secondary's chunker
#                                       settings and copy every snapshot across (keeps history)
#   scripts/backup.sh init | opendata-init    create the primary / the open-data repository
#
# Repositories (user environment variables on the machine that runs backups):
#   COURTDELAY_RESTIC_REPOSITORY            primary, the private R2 bucket bench-time-backup:
#                                           s3:https://<account id>.r2.cloudflarestorage.com/bench-time-backup
#   COURTDELAY_RESTIC_SECONDARY             optional second copy (the OneDrive folder used until
#                                           2026-12-18); same password as the primary
#   COURTDELAY_RESTIC_OPENDATA_REPOSITORY   s3:https://<account id>.r2.cloudflarestorage.com/bench-time-opendata
# Passwords, never committed or printed (lost password = unreadable backup; both are in the
# owner's password manager):
#   primary/secondary: $RESTIC_PASSWORD_FILE, else %USERPROFILE%\.restic-courtdelay
#   open-data:         $COURTDELAY_RESTIC_OPENDATA_PASSWORD_FILE, else %USERPROFILE%\.restic-courtdelay-opendata
#                      (a different password: CI holds it, and it must not open the full backup)
# R2 keys for s3: repositories: COURTDELAY_R2_ACCESS_KEY_ID and COURTDELAY_R2_SECRET_ACCESS_KEY,
# else the file %USERPROFILE%\.courtdelay-r2 with those two KEY=value lines.
#
# data/raw holds party names in raw court responses and decision texts; restic encrypts before
# anything leaves the PC. The open-data repository holds only Tier 1 open-data sources.
# Snapshots are never pruned by this script. The primary bucket has indefinite R2 bucket-lock
# rules on data/, index/, snapshots/, keys/ and config (owner decision 2026-12-18): restic can add
# to them but nothing can delete or overwrite them, so `restic forget`, `prune` and
# `repair index` fail there by design; only locks/ stays writable. Removing a rule takes the
# owner (wrangler r2 bucket lock remove). A successful primary backup writes its start time
# to data/.last_backup, which scripts/backup_if_changed.ps1 compares against.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
HOME_DIR="${USERPROFILE:-$HOME}"
# Open-data sources (Tier 1, no party names); the GitHub workflows fetch these and nothing else.
OPENDATA_SOURCES="s1_statcan_iccs s2_statcan_civil s5_scc_statistics s7_ocj_statistics s8_federal_workload s9_fja_vacancies"

RESTIC="$(command -v restic || true)"
if [ -z "$RESTIC" ]; then
  for c in "${LOCALAPPDATA:-}/Microsoft/WinGet/Links/restic.exe" \
           "/c/Users/${USERNAME:-}/AppData/Local/Microsoft/WinGet/Links/restic.exe"; do
    [ -f "$c" ] && RESTIC="$c" && break
  done
fi
[ -n "$RESTIC" ] || { echo "restic not found (winget install restic.restic)"; exit 2; }

# The generic RESTIC_REPOSITORY / RESTIC_PASSWORD* variables are deliberately not read: set
# user-wide, they would send any other project's restic commands here. Each repository is
# named by a variable for THIS project and passed explicitly.
unset RESTIC_REPOSITORY RESTIC_PASSWORD
need() {  # need VAR: the variable must be set
  if [ -z "${!1:-}" ]; then echo "$1 is not set (see the header of scripts/backup.sh)"; exit 2; fi
}
password_file() {  # password_file VAR default-path
  local f="${!1:-$2}"
  [ -f "$f" ] || { echo "No restic password file: set $1 or create $2 (one line)."; exit 2; }
  printf '%s' "$f"
}
r2_credentials() {  # export the R2 keys for restic's s3 backend
  local id="${COURTDELAY_R2_ACCESS_KEY_ID:-}" secret="${COURTDELAY_R2_SECRET_ACCESS_KEY:-}"
  local f="$HOME_DIR/.courtdelay-r2"
  if { [ -z "$id" ] || [ -z "$secret" ]; } && [ -f "$f" ]; then
    # read KEY=value lines; the file is never executed
    # "|| [ -n "$k" ]": also read a last line that has no line ending
    while IFS='=' read -r k v || [ -n "$k" ]; do
      v="${v%$'\r'}"
      case "$k" in
        COURTDELAY_R2_ACCESS_KEY_ID) [ -n "$id" ] || id="$v" ;;
        COURTDELAY_R2_SECRET_ACCESS_KEY) [ -n "$secret" ] || secret="$v" ;;
      esac
    done < "$f"
  fi
  if [ -z "$id" ] || [ -z "$secret" ]; then
    echo "R2 keys missing: set COURTDELAY_R2_ACCESS_KEY_ID and COURTDELAY_R2_SECRET_ACCESS_KEY or create $f"
    exit 2
  fi
  export AWS_ACCESS_KEY_ID="$id" AWS_SECRET_ACCESS_KEY="$secret"
  export AWS_DEFAULT_REGION=auto  # R2 has one region, "auto"
}
uses_s3() { case "$*" in *s3:*) return 0 ;; *) return 1 ;; esac; }

PRIMARY_PW="" OPENDATA_PW=""
primary() {  # restic against the primary
  "$RESTIC" -r "$COURTDELAY_RESTIC_REPOSITORY" --password-file "$PRIMARY_PW" "$@"
}
secondary() {
  "$RESTIC" -r "$COURTDELAY_RESTIC_SECONDARY" --password-file "$PRIMARY_PW" "$@"
}
opendata() {
  "$RESTIC" -r "$COURTDELAY_RESTIC_OPENDATA_REPOSITORY" --password-file "$OPENDATA_PW" "$@"
}

full_backup() {  # full_backup <restic wrapper> [nocheck]
  # the request log sits beside data/raw and is not in git: back it up with the raw files;
  # data/processed is rebuilt from raw but holds the research-only links (encrypted here);
  # data/review holds the practitioner's question list (hand-maintained, gitignored)
  local paths=(data/raw data/manifest.jsonl)
  for p in data/manifest.d data/processed data/review; do [ -e "$p" ] && paths+=("$p"); done
  # --group-by host: the last snapshot from this machine is the parent even when the list of
  # paths changed (otherwise restic re-reads all of data/raw, about 20 minutes)
  "$1" backup "${paths[@]}" --tag bench-time --host bench-time-local --group-by host \
    --exclude "data/raw/**/*.part"
  # the structural check reads the repository's index and trees; weekly, not hourly
  [ "${2:-}" = nocheck ] || "$1" check
  "$1" snapshots --latest 3
}

cmd="${1:-backup}"
case "$cmd" in
  backup|hourly|restore-test|verify|list|init|migrate|secondary)
    need COURTDELAY_RESTIC_REPOSITORY
    PRIMARY_PW="$(password_file RESTIC_PASSWORD_FILE "$HOME_DIR/.restic-courtdelay")"
    if uses_s3 "$COURTDELAY_RESTIC_REPOSITORY" "${COURTDELAY_RESTIC_SECONDARY:-}"; then r2_credentials; fi
    ;;
  opendata|opendata-init)
    need COURTDELAY_RESTIC_OPENDATA_REPOSITORY
    OPENDATA_PW="$(password_file COURTDELAY_RESTIC_OPENDATA_PASSWORD_FILE "$HOME_DIR/.restic-courtdelay-opendata")"
    if uses_s3 "$COURTDELAY_RESTIC_OPENDATA_REPOSITORY"; then r2_credentials; fi
    ;;
esac

case "$cmd" in
  init)
    primary init
    ;;
  opendata-init)
    opendata init
    ;;
  migrate)
    need COURTDELAY_RESTIC_SECONDARY
    # same chunker settings as the old repository, so copied and new snapshots deduplicate
    if ! primary cat config > /dev/null 2>&1; then
      primary init --from-repo "$COURTDELAY_RESTIC_SECONDARY" --from-password-file "$PRIMARY_PW" \
        --copy-chunker-params
    fi
    primary copy --from-repo "$COURTDELAY_RESTIC_SECONDARY" --from-password-file "$PRIMARY_PW"
    primary check
    echo "snapshots: secondary $(secondary snapshots --json | grep -o '"short_id"' | wc -l)," \
      "primary $(primary snapshots --json | grep -o '"short_id"' | wc -l)"
    ;;
  backup|hourly)
    started="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    if [ "$cmd" = hourly ]; then full_backup primary nocheck; else full_backup primary; fi
    printf '%s\n' "$started" > data/.last_backup
    ;;
  restore-test)
    # restore data/raw from the latest snapshot into an empty folder, re-parse every source from
    # it with no requests (--no-fetch), and compare the row counts of each parsed table with
    # data/processed. This checks the backup end to end, not against sidecars on this disk.
    target="${2:-${TEMP:-/tmp}/courtdelay-restore-test}"
    if [ -e "$target" ] && [ -n "$(ls -A "$target" 2>/dev/null)" ]; then
      echo "$target is not empty; remove it or name another folder"; exit 2
    fi
    mkdir -p "$target"
    # MSYS_NO_PATHCONV stops Git Bash rewriting "/data/raw" into a C:\ path (restores nothing)
    MSYS_NO_PATHCONV=1 primary restore latest --target "$target" \
      --include /data/raw --include /data/manifest.jsonl
    n="$(find "$target/data/raw" -type f 2>/dev/null | wc -l)"
    echo "restored $n files under data/raw"
    [ "$n" -gt 0 ] || { echo "nothing restored"; exit 1; }
    # "all" leaves out the Tier 2 docket sources; parse them by name, as the monthly rebuild does
    for s in all s10 s12 s13; do
      COURTDELAY_DATA_DIR="$target/data" uv run --no-sync courtdelay fetch "$s" --no-fetch
    done
    uv run --no-sync python scripts/compare_processed.py data/processed "$target/data/processed"
    echo "restore test passed; delete $target when done"
    ;;
  secondary)
    need COURTDELAY_RESTIC_SECONDARY
    full_backup secondary
    ;;
  opendata)
    paths=()
    for s in $OPENDATA_SOURCES; do [ -d "data/raw/$s" ] && paths+=("data/raw/$s"); done
    [ ${#paths[@]} -gt 0 ] || { echo "no open-data sources under data/raw"; exit 2; }
    opendata backup "${paths[@]}" --tag bench-time-opendata --host bench-time-local \
      --exclude "data/raw/**/*.part"
    opendata snapshots --latest 3
    ;;
  verify)
    primary check --read-data-subset=5%
    # restore-test: dump random cached responses from the latest snapshot and compare SHA-256
    # with the sidecar recorded at fetch time
    ok=0; bad=0
    for meta in $(ls data/raw/s1[02]_*/*.meta.json data/raw/s[5-9]_*/*.meta.json 2>/dev/null | shuf -n 25); do
      file="$(dirname "$meta")/$(grep -o '"file": "[^"]*"' "$meta" | cut -d'"' -f4)"
      want="$(grep -o '"sha256": "[^"]*"' "$meta" | cut -d'"' -f4)"
      # backups run from the repo root with a relative path, so snapshots store /data/raw/...
      # MSYS_NO_PATHCONV stops Git Bash rewriting "/data/raw/..." into a C:\ path
      got="$(MSYS_NO_PATHCONV=1 primary dump latest "/$file" 2>/dev/null | sha256sum | cut -d' ' -f1 || true)"
      if [ "$got" = "$want" ]; then ok=$((ok+1)); else bad=$((bad+1)); echo "MISMATCH $file"; fi
    done
    echo "restore test: $ok ok, $bad mismatched (files newer than the latest snapshot also show as mismatched)"
    ;;
  list)
    primary snapshots
    ;;
  *)
    echo "usage: $0 [backup|hourly|secondary|opendata|verify|restore-test [folder]|list|migrate|init|opendata-init]"; exit 2
    ;;
esac
