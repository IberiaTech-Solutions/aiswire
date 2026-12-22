#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# AISWire: the backup outside Supabase (docs/BACKUPS.md).
#
# A logical, data-only dump of AISWire's tables, encrypted, written outside
# Supabase. Runs on the operator's Mac, never on the Fly machine.
#
#   scripts/backup_db.sh dump      dump, encrypt, write <dest>/aiswire-<UTC stamp>.sql.gz.gpg
#                                  plus its manifest (row counts, sha256), then prune
#   scripts/backup_db.sh prune     apply the retention to AISWIRE_BACKUP_DIR alone
#   scripts/backup_db.sh restore-test <file.sql.gz.gpg>
#                                  restore it into a throwaway local Supabase stack of its own
#                                  (project aiswire_restore, ports 563xx, built from this repo's
#                                  migrations), compare every table's restored row count with
#                                  the manifest, then stop the stack and delete its volumes
#   scripts/backup_db.sh list      the public tables in the project and their row counts
#
# Credentials: none stored. The Supabase CLI (logged in, this repository linked to the
# AISWire project: docs/DEPLOY.md) opens its short-lived login role for each run
# (`supabase db dump --linked --dry-run`), and the local pg_dump/psql use it. Encryption:
# gpg, symmetric AES-256; the passphrase comes from AISWIRE_BACKUP_PASSPHRASE_CMD
# (default: the macOS Keychain item "aiswire-backup"). Destination and retention:
# AISWIRE_BACKUP_DIR, AISWIRE_BACKUP_KEEP_NIGHTLY and AISWIRE_BACKUP_KEEP_MONTHLY, all
# required (the nightly job, scripts/backup_nightly.sh, sets them: a folder on
# the Mac, copied to iCloud Drive, 30 nightly and 12 monthly).
set -euo pipefail
cd "$(dirname "$0")/.."

# Every table AISWire has. The schema itself is this repository's migrations.
TABLES=(
  public.stations
  public.stream_keys
  public.key_usage
  public.station_minutes
  public.waitlist
  public.station_hours
  public.station_days
  public.host_applications
  public.host_invites
  public.key_invites
  public.station_acceptances
  public.stripe_subscriptions
)

PG_BIN="${PG_BIN:-/opt/homebrew/opt/libpq/bin}"
RESTORE_PORT=56322

die() { echo "backup_db: $*" >&2; exit 1; }

# Export PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE for the CLI's login role, never printed.
# The CLI's call for the login role can fail now and then: three tries, 20 s apart, and
# the CLI's own words in the log, with anything that looks like a credential filtered out.
remote_env() {
  local script="" err try
  err="$(mktemp "${TMPDIR:-/tmp}/aiswire-cli.XXXXXX")"
  for try in 1 2 3; do
    if script="$(supabase db dump --linked --data-only --dry-run 2>"$err")"; then break; fi
    script=""
    echo "backup_db: the supabase CLI could not open its login role (try $try of 3):" >&2
    grep -viE 'pass|token|secret|key|authori' "$err" | tail -n 5 | sed 's/^/  /' >&2
    [ "$try" -lt 3 ] && sleep "${AISWIRE_BACKUP_RETRY_S:-20}"
  done
  rm -f "$err"
  [ -n "$script" ] || die "supabase CLI could not open its login role (logged in? this repository linked to the AISWire project?)"
  eval "$(printf '%s\n' "$script" | grep -E '^export PG(HOST|PORT|USER|PASSWORD|DATABASE)=')"
  [ -n "${PGPASSWORD:-}" ] || die "no login role in the CLI's dump script"
}

passphrase() {
  local cmd="${AISWIRE_BACKUP_PASSPHRASE_CMD:-security find-generic-password -s aiswire-backup -w}"
  local p
  p="$(eval "$cmd")" || die "no passphrase (the Keychain item aiswire-backup is missing: docs/BACKUPS.md)"
  [ ${#p} -ge 20 ] || die "passphrase shorter than 20 characters"
  printf '%s' "$p"
}

count_sql() {
  local t sep="" q=""
  for t in "${TABLES[@]}"; do
    q+="${sep}select '${t}' as tbl, count(*) as n from ${t}"
    sep=" union all "
  done
  printf '%s order by 1;' "$q"
}

cmd_list() {
  remote_env
  # The CLI's login role reads through postgres's, as pg_dump does (--role postgres).
  "$PG_BIN/psql" -X -q -At -F $'\t' --set ON_ERROR_STOP=1 -c "set role postgres; $(count_sql)"
}

cmd_dump() {
  local dest="${AISWIRE_BACKUP_DIR:?set AISWIRE_BACKUP_DIR (the operator chooses where)}"
  retention_set
  mkdir -p "$dest"; chmod 700 "$dest"
  local stamp base pass args=() t
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  base="$dest/aiswire-$stamp"
  remote_env
  pass="$(passphrase)"
  for t in "${TABLES[@]}"; do args+=(--table "$t"); done

  # One pg_dump = one snapshot. COPY format: the manifest counts each table's rows
  # straight from the dump, so the restore test compares against exactly what was saved.
  {
    echo "SET session_replication_role = replica;"
    "$PG_BIN/pg_dump" --data-only --no-owner --no-privileges --quote-all-identifiers --role postgres "${args[@]}"
    echo "RESET ALL;"
  } | gzip -9 \
    | gpg --batch --yes --quiet --symmetric --cipher-algo AES256 --pinentry-mode loopback \
          --passphrase-fd 3 -o "$base.sql.gz.gpg.part" 3<<<"$pass"
  mv "$base.sql.gz.gpg.part" "$base.sql.gz.gpg"

  # Manifest: rows per table as dumped (from the file itself), sha256 of the encrypted file.
  {
    echo "file: $(basename "$base.sql.gz.gpg")"
    echo "taken_utc: $stamp"
    echo "sha256: $(shasum -a 256 "$base.sql.gz.gpg" | cut -d' ' -f1)"
    echo "rows:"
    gpg --batch --quiet --decrypt --pinentry-mode loopback --passphrase-fd 3 "$base.sql.gz.gpg" 3<<<"$pass" \
      | gunzip | awk '/^COPY /{t=$2; n=0; inside=1; next} inside && /^\\\.$/{print "  " t ": " n; inside=0; next} inside{n++}' \
      | tr -d '"'
  } > "$base.manifest"
  chmod 600 "$base.sql.gz.gpg" "$base.manifest"

  # Every table must be in the dump: a project without them is not AISWire's.
  for t in "${TABLES[@]}"; do
    grep -qE "^  ${t}: [0-9]+$" "$base.manifest" || die "$t is missing from the dump (is this repository linked to the AISWire project?)"
  done

  echo "backup_db: wrote $base.sql.gz.gpg"
  cat "$base.manifest"
  prune "$dest"
}

retention_set() {
  : "${AISWIRE_BACKUP_KEEP_NIGHTLY:?set AISWIRE_BACKUP_KEEP_NIGHTLY (the operator chooses the retention)}"
  : "${AISWIRE_BACKUP_KEEP_MONTHLY:?set AISWIRE_BACKUP_KEEP_MONTHLY (the operator chooses the retention)}"
  case "$AISWIRE_BACKUP_KEEP_NIGHTLY$AISWIRE_BACKUP_KEEP_MONTHLY" in *[!0-9]*) die "retention counts must be whole numbers" ;; esac
  [ "$AISWIRE_BACKUP_KEEP_NIGHTLY" -ge 1 ] || die "keep at least one nightly dump"
}

# Retention, read from the UTC stamp in each file's name (never mtime, which a sync can
# change): keep the newest KEEP_NIGHTLY dumps, plus the first dump of each calendar month
# (UTC) for the newest KEEP_MONTHLY months. A dump goes with its manifest. Only this
# script's own files are ever touched.
prune() {
  local dest="$1" stamps keep s
  retention_set
  stamps="$(ls -1 "$dest" | sed -nE 's/^aiswire-([0-9]{8}T[0-9]{6}Z)\.sql\.gz\.gpg$/\1/p' | sort -r)"
  [ -n "$stamps" ] || return 0
  keep="$( {
    printf '%s\n' "$stamps" | head -n "$AISWIRE_BACKUP_KEEP_NIGHTLY"
    if [ "$AISWIRE_BACKUP_KEEP_MONTHLY" -gt 0 ]; then
      printf '%s\n' "$stamps" | sort | awk '{m = substr($0, 1, 6)} m != prev {print; prev = m}' \
        | sort -r | head -n "$AISWIRE_BACKUP_KEEP_MONTHLY"
    fi
  } | sort -u)"
  for s in $stamps; do
    printf '%s\n' "$keep" | grep -qx "$s" && continue
    rm -f "$dest/aiswire-$s.sql.gz.gpg" "$dest/aiswire-$s.manifest"
    echo "backup_db: pruned aiswire-$s"
  done
}

scratch_psql() {
  PGPASSWORD=postgres "$PG_BIN/psql" -h 127.0.0.1 -p "$RESTORE_PORT" -U postgres -d postgres -X -q "$@"
}

# A scratch stack of its own: a fresh Supabase config with its own project id and every
# port moved from 543xx to 563xx, and this repository's migrations. Removed again on exit.
scratch_stack() {
  RESTORE_WORKDIR="$(mktemp -d "${TMPDIR:-/tmp}/aiswire-restore.XXXXXX")"
  trap 'supabase stop --no-backup --workdir "$RESTORE_WORKDIR" >/dev/null 2>&1 || true; rm -rf "$RESTORE_WORKDIR"' EXIT
  (cd "$RESTORE_WORKDIR" && supabase init --workdir "$RESTORE_WORKDIR" </dev/null >/dev/null)
  sed -i.orig -E -e 's/^project_id = .*/project_id = "aiswire_restore"/' -e 's/(port = )54([0-9]{3})/\156\2/' \
    "$RESTORE_WORKDIR/supabase/config.toml"
  cp -R supabase/migrations "$RESTORE_WORKDIR/supabase/migrations"
  echo "backup_db: starting the scratch stack (db only) from the migrations"
  supabase start --workdir "$RESTORE_WORKDIR" \
    -x gotrue,studio,imgproxy,edge-runtime,logflare,vector,mailpit,realtime,storage-api,supavisor,postgres-meta,kong,postgrest >/dev/null
}

cmd_restore_test() {
  local file="${1:?usage: backup_db.sh restore-test <file.sql.gz.gpg>}" manifest pass
  manifest="${file%.sql.gz.gpg}.manifest"
  [ -f "$file" ] && [ -f "$manifest" ] || die "need $file and $manifest"
  local have want_sha
  have="$(shasum -a 256 "$file" | cut -d' ' -f1)" || die "cannot read $file"
  want_sha="$(awk '/^sha256:/{print $2}' "$manifest")" || die "cannot read $manifest"
  # Both must be real hashes: two empty strings (an unreadable file) would compare equal.
  [ ${#have} -eq 64 ] && [ "$have" = "$want_sha" ] || die "sha256 does not match the manifest"
  pass="$(passphrase)"
  scratch_stack
  scratch_psql -At -c 'select 1' >/dev/null || die "the scratch stack's database did not answer"
  scratch_psql --set ON_ERROR_STOP=1 \
    -c "SET session_replication_role = replica; truncate $(IFS=,; echo "${TABLES[*]}") cascade;"
  gpg --batch --quiet --decrypt --pinentry-mode loopback --passphrase-fd 3 "$file" 3<<<"$pass" \
    | gunzip | scratch_psql --set ON_ERROR_STOP=1 >/dev/null
  echo "backup_db: restored; comparing row counts with the manifest"
  local fail=0 t n want
  while IFS=$'\t' read -r t n; do
    want="$(grep -E "^  ${t}: " "$manifest" | awk '{print $2}')"
    if [ "$n" = "${want:-missing}" ]; then echo "  ok   $t $n"; else echo "  FAIL $t restored $n, manifest ${want:-missing}"; fail=1; fi
  done < <(scratch_psql -At -F $'\t' -c "$(count_sql)")
  [ $fail -eq 0 ] && echo "backup_db: restore test PASSED" || die "restore test FAILED"
}

case "${1:-}" in
  dump) cmd_dump ;;
  restore-test) shift; cmd_restore_test "$@" ;;
  list) cmd_list ;;
  prune) prune "${AISWIRE_BACKUP_DIR:?set AISWIRE_BACKUP_DIR}" ;;
  *) sed -n '3,25p' "$0"; exit 2 ;;
esac
