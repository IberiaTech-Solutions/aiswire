#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# AISWire: the nightly backup outside Supabase, as a launchd job on the operator's Mac
# (docs/BACKUPS.md): every night at 23:45 local, iCloud Drive, 30 nightly dumps plus 12
# monthly keepers. The dump itself is scripts/backup_db.sh dump.
#
#   scripts/backup_nightly.sh install    write ~/Library/LaunchAgents/com.aiswire.backup.plist
#                                        and load it (a run missed while the Mac slept happens
#                                        at wake)
#   scripts/backup_nightly.sh uninstall  unload it and remove the plist
#   scripts/backup_nightly.sh status     the job, the last success, the end of the log
#   scripts/backup_nightly.sh run        what launchd runs: wait for the network, dump,
#                                        prune; a macOS notification if it fails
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
HOUR=23
MINUTE=45

export PATH="/opt/homebrew/bin:/opt/homebrew/opt/libpq/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export AISWIRE_BACKUP_DIR="${AISWIRE_BACKUP_DIR:-$HOME/Library/Mobile Documents/com~apple~CloudDocs/AISWire backups}"
export AISWIRE_BACKUP_KEEP_NIGHTLY="${AISWIRE_BACKUP_KEEP_NIGHTLY:-30}"
export AISWIRE_BACKUP_KEEP_MONTHLY="${AISWIRE_BACKUP_KEEP_MONTHLY:-12}"

notify() {
  /usr/bin/osascript -e "display notification \"$1\" with title \"AISWire backup\"" >/dev/null 2>&1 || true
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

  if "$REPO/scripts/backup_db.sh" dump; then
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
    <string>run</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>$HOUR</integer><key>Minute</key><integer>$MINUTE</integer></dict>
  <key>StandardOutPath</key><string>$LOG_DIR/launchd.log</string>
  <key>StandardErrorPath</key><string>$LOG_DIR/launchd.log</string>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
EOF
  /usr/bin/plutil -lint "$PLIST" >/dev/null || { echo "backup_nightly: the plist does not parse"; exit 1; }
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
  echo "backup_nightly: installed $LABEL, nightly at $HOUR:$MINUTE local, to $AISWIRE_BACKUP_DIR"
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
  echo "destination: $AISWIRE_BACKUP_DIR ($(ls "$AISWIRE_BACKUP_DIR" 2>/dev/null | grep -c '\.sql\.gz\.gpg$') dumps)"
  echo "-- end of $LOG"
  tail -n 12 "$LOG" 2>/dev/null
}

case "${1:-}" in
  run) cmd_run ;;
  install) cmd_install ;;
  uninstall) cmd_uninstall ;;
  status) cmd_status ;;
  *) sed -n '3,18p' "$0"; exit 2 ;;
esac
