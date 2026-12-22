#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# AISWire: the nightly backup outside Supabase, as a launchd job on the operator's Mac
# (docs/BACKUPS.md): every night at 23:45 local, 30 nightly dumps plus 12 monthly keepers.
# The dump itself is scripts/backup_db.sh dump. It is made and pruned in a folder on the
# Mac, then copied to iCloud Drive: macOS lets a background job add files there, but not
# list, read or prune what is there already.
#
#   scripts/backup_nightly.sh install    write ~/Library/LaunchAgents/com.aiswire.backup.plist
#                                        and load it: 23:45, and a check at login and every
#                                        hour, so a night the Mac was off is made up
#   scripts/backup_nightly.sh uninstall  unload it and remove the plist
#   scripts/backup_nightly.sh status     the job, the last success, the end of the log
#   scripts/backup_nightly.sh due        is a backup due? (none has succeeded since the last
#                                        23:45) exit 0 if so, 1 if not
#   scripts/backup_nightly.sh catchup    what launchd runs: "run" if one is due, else nothing
#   scripts/backup_nightly.sh run        now, due or not: wait for the network, dump, prune,
#                                        copy; a macOS notification if it fails (one a day)
#   scripts/backup_nightly.sh copy       copy the newest dump to iCloud Drive again, and prune
#                                        there (pruning there works only from a terminal)
#
# The passphrase is the operator's: the Keychain item "aiswire-backup", created by them
# (security add-generic-password -s aiswire-backup -a "$USER" -w), with a copy kept off
# the Mac. Until it exists every run fails at that step, and says so.
# Runs under /bin/bash 3.2.
set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.aiswire.backup"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs/aiswire"
LOG="$LOG_DIR/backup.log"
LAST_OK="$LOG_DIR/backup.last-success"
LAST_NOTE="$LOG_DIR/backup.last-notice"
HOUR=23
MINUTE=45

export PATH="/opt/homebrew/bin:/opt/homebrew/opt/libpq/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export AISWIRE_BACKUP_DIR="${AISWIRE_BACKUP_DIR:-$HOME/Library/Application Support/AISWire/backups}"
OFFSITE_DIR="${AISWIRE_BACKUP_OFFSITE_DIR:-$HOME/Library/Mobile Documents/com~apple~CloudDocs/AISWire backups}"
export AISWIRE_BACKUP_KEEP_NIGHTLY="${AISWIRE_BACKUP_KEEP_NIGHTLY:-30}"
export AISWIRE_BACKUP_KEEP_MONTHLY="${AISWIRE_BACKUP_KEEP_MONTHLY:-12}"

# The latest 23:45 that has passed, local, in the last-success file's own format.
last_slot() {
  local day
  if [ "$(date +%H%M)" -ge "$HOUR$MINUTE" ]; then
    day="$(date +%Y-%m-%d)"
  else
    day="$(date -v-1d +%Y-%m-%d 2>/dev/null || date -d yesterday +%Y-%m-%d)"
  fi
  echo "$day $HOUR:$MINUTE:00"
}

# Due when no backup has succeeded since the last slot. Dates in this format sort as text.
is_due() {
  local last=""
  [ -f "$LAST_OK" ] && last="$(head -n 1 "$LAST_OK" | cut -c1-19)"
  [[ "$last" < "$(last_slot)" ]]
}

# One notification a day: a failing night is tried again every hour.
notify() {
  [ "$(cat "$LAST_NOTE" 2>/dev/null)" = "$(date +%Y-%m-%d)" ] && return 0
  date +%Y-%m-%d > "$LAST_NOTE"
  /usr/bin/osascript -e "display notification \"$1\" with title \"AISWire backup\"" >/dev/null 2>&1 || true
}

# The newest dump and its manifest, copied to iCloud Drive and compared byte for byte.
cmd_copy() {
  local base f
  base="$(ls -1 "$AISWIRE_BACKUP_DIR" | sed -nE 's/^(aiswire-[0-9]{8}T[0-9]{6}Z)\.sql\.gz\.gpg$/\1/p' | sort | tail -n 1)"
  [ -n "$base" ] || { echo "backup_nightly: no dump to copy in $AISWIRE_BACKUP_DIR"; return 1; }
  mkdir -p "$OFFSITE_DIR" || return 1
  for f in "$base.sql.gz.gpg" "$base.manifest"; do
    if ! { cp "$AISWIRE_BACKUP_DIR/$f" "$OFFSITE_DIR/$f" && cmp "$AISWIRE_BACKUP_DIR/$f" "$OFFSITE_DIR/$f"; }; then
      echo "backup_nightly: could not copy $f to $OFFSITE_DIR"
      return 1
    fi
  done
  echo "backup_nightly: copied $base to $OFFSITE_DIR"
  if ls "$OFFSITE_DIR" >/dev/null 2>&1; then
    AISWIRE_BACKUP_DIR="$OFFSITE_DIR" "$REPO/scripts/backup_db.sh" prune || echo "backup_nightly: could not prune $OFFSITE_DIR"
  fi
  return 0
}

cmd_run() {
  mkdir -p "$LOG_DIR"
  # Keep the log short: the last 2000 lines.
  if [ -f "$LOG" ]; then tail -n 2000 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"; fi
  exec >>"$LOG" 2>&1
  echo "== $(date '+%Y-%m-%d %H:%M:%S %Z') nightly backup"

  # After a wake the network can take a moment: wait up to ten minutes for it.
  local tries=0
  until /usr/bin/curl -s -o /dev/null --max-time 10 https://supabase.com; do
    tries=$((tries + 1))
    if [ $tries -ge 20 ]; then
      echo "backup_nightly: no network after ten minutes; not run"
      notify "Not run: no network. See ~/Library/Logs/aiswire/backup.log"
      return 1
    fi
    sleep 30
  done

  if "$REPO/scripts/backup_db.sh" dump && cmd_copy; then
    date '+%Y-%m-%d %H:%M:%S %Z' > "$LAST_OK"
    echo "backup_nightly: done"
  else
    echo "backup_nightly: FAILED"
    notify "Failed. See ~/Library/Logs/aiswire/backup.log"
    return 1
  fi
}

cmd_install() {
  mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"
  cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$REPO/scripts/backup_nightly.sh</string>
    <string>catchup</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>$HOUR</integer><key>Minute</key><integer>$MINUTE</integer></dict>
  <key>RunAtLoad</key><true/>
  <key>StartInterval</key><integer>3600</integer>
  <key>StandardOutPath</key><string>$LOG_DIR/launchd.log</string>
  <key>StandardErrorPath</key><string>$LOG_DIR/launchd.log</string>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
EOF
  /usr/bin/plutil -lint "$PLIST" >/dev/null || { echo "backup_nightly: the plist does not parse"; exit 1; }
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
  echo "backup_nightly: installed $LABEL, nightly at $HOUR:$MINUTE local (made up within the hour if missed), to $AISWIRE_BACKUP_DIR, copied to $OFFSITE_DIR"
}

cmd_uninstall() {
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "backup_nightly: uninstalled $LABEL"
}

cmd_status() {
  if launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then
    echo "job: loaded ($PLIST)"
    launchctl print "gui/$(id -u)/$LABEL" | grep -E $'^\t(state|last exit code|runs) =' | sed $'s/^\t/  /'
  else
    echo "job: not loaded"
  fi
  if security find-generic-password -s aiswire-backup >/dev/null 2>&1; then
    echo "passphrase: Keychain item aiswire-backup present"
  else
    echo "passphrase: Keychain item aiswire-backup MISSING (the operator creates it: docs/BACKUPS.md)"
  fi
  echo "last success: $(cat "$LAST_OK" 2>/dev/null || echo never)"
  if is_due; then echo "due: yes (nothing since $(last_slot))"; else echo "due: no"; fi
  echo "destination: $AISWIRE_BACKUP_DIR ($(ls "$AISWIRE_BACKUP_DIR" 2>/dev/null | grep -c '\.sql\.gz\.gpg$') dumps)"
  echo "copies: $OFFSITE_DIR ($(ls "$OFFSITE_DIR" 2>/dev/null | grep -c '\.sql\.gz\.gpg$') dumps)"
  echo "-- end of $LOG"
  tail -n 12 "$LOG" 2>/dev/null
}

case "${1:-}" in
  run) cmd_run ;;
  copy) cmd_copy ;;
  due) is_due ;;
  catchup) if is_due; then cmd_run; fi ;;
  install) cmd_install ;;
  uninstall) cmd_uninstall ;;
  status) cmd_status ;;
  *) sed -n '3,26p' "$0"; exit 2 ;;
esac
