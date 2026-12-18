#!/usr/bin/env bash
# The open-data cache for the GitHub workflows (owner decision 2026-12-18).
#
#   scripts/ci_opendata_cache.sh install   download restic (pinned, checksum-verified)
#   scripts/ci_opendata_cache.sh restore   restore the latest open-data snapshot into $CACHE_ROOT
#   scripts/ci_opendata_cache.sh save      move this run's request log to data/manifest.d/ and back
#                                          up the open-data sources to the repository
#
# The repository is the private R2 bucket bench-time-opendata. It holds the six Tier 1 open-data
# sources only (Statistics Canada, the courts' statistics pages, judicial vacancies), never docket
# files or decision texts, and has its own password, so these secrets cannot open the full backup.
# The owner's machine adds a snapshot after each Sunday refresh (scripts/backup.sh opendata).
#
# Environment: CACHE_ROOT (the data folder is $CACHE_ROOT/data; set COURTDELAY_DATA_DIR to it),
# RESTIC_REPOSITORY, RESTIC_PASSWORD, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY (repository secrets).
#
# Every snapshot holds all six sources, so restoring "latest" always gives the whole cache. The
# request log of each run is kept as data/manifest.d/gha-<run id>-<attempt>.jsonl in the snapshot
# that run saved; the owner's machine keeps its own log in data/manifest.jsonl.
set -euo pipefail

RESTIC_VERSION=0.19.1
OPENDATA_SOURCES="s1_statcan_iccs s2_statcan_civil s5_scc_statistics s7_ocj_statistics s8_federal_workload s9_fja_vacancies"
export AWS_DEFAULT_REGION=auto  # R2 has one region, "auto"

case "${1:-}" in
  install)
    tmp="$(mktemp -d)"
    base="https://github.com/restic/restic/releases/download/v${RESTIC_VERSION}"
    name="restic_${RESTIC_VERSION}_linux_amd64.bz2"
    curl -fsSL -o "$tmp/$name" "$base/$name"
    curl -fsSL -o "$tmp/SHA256SUMS" "$base/SHA256SUMS"
    (cd "$tmp" && grep " $name\$" SHA256SUMS | sha256sum -c -)
    bunzip2 -c "$tmp/$name" > "$tmp/restic"
    sudo install -m 0755 "$tmp/restic" /usr/local/bin/restic
    restic version
    ;;
  restore)
    : "${CACHE_ROOT:?}"
    mkdir -p "$CACHE_ROOT/data"
    # a restic error (bad key, wrong password, unreachable bucket) stops the run here; only an
    # empty repository starts from an empty cache
    snaps="$(restic snapshots --latest 1 --json)"
    if printf '%s' "$snaps" | grep -q '"short_id"'; then
      restic restore latest --target "$CACHE_ROOT"
      for s in $OPENDATA_SOURCES; do
        n=$(find "$CACHE_ROOT/data/raw/$s" -type f 2>/dev/null | wc -l)
        echo "restored $s: $n files"
      done
    else
      echo "the repository has no snapshot yet: starting from an empty cache"
    fi
    ;;
  save)
    : "${CACHE_ROOT:?}" "${GITHUB_RUN_ID:?}"
    cd "$CACHE_ROOT"
    if [ -f data/manifest.jsonl ]; then
      mkdir -p data/manifest.d
      mv data/manifest.jsonl "data/manifest.d/gha-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT:-1}.jsonl"
    fi
    paths=()
    for s in $OPENDATA_SOURCES; do [ -d "data/raw/$s" ] && paths+=("data/raw/$s"); done
    [ -d data/manifest.d ] && paths+=(data/manifest.d)
    [ ${#paths[@]} -gt 0 ] || { echo "nothing to save"; exit 0; }
    restic backup "${paths[@]}" --tag bench-time-opendata --host github-actions \
      --exclude "data/raw/**/*.part"
    restic snapshots --latest 3
    ;;
  *)
    echo "usage: $0 install|restore|save"; exit 2
    ;;
esac
