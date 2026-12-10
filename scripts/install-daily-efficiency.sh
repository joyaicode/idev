#!/usr/bin/env bash
# Install a daily 09:20 local LaunchAgent that runs the idev efficiency review.
#
# One run does three things, in order:
#   1. measure the last day: what was slow, what was run again and again
#   2. compare it with the previous run's numbers, so the effect of an
#      optimization shows up on the next day's report
#   3. leave a draft of what to optimize next, with the numbers beside it
#
# It does not change any rule or script. A draft is for a person (or a
# conductor session) to take up, and changes still go through proposal,
# grill and a person's confirmation.
set -euo pipefail
IDEV_ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
LABEL="com.idev.daily-efficiency-review"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
LOG_DIR="$IDEV_ROOT/state/reviews"
mkdir -p "$LOG_DIR" "$HOME/Library/LaunchAgents"

cat > "$PLIST" << PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${IDEV_ROOT}/scripts/efficiency-cycle.sh</string>
  </array>
  <key>WorkingDirectory</key><string>${IDEV_ROOT}</string>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key><integer>9</integer>
    <key>Minute</key><integer>20</integer>
  </dict>
  <key>StandardOutPath</key><string>${LOG_DIR}/daily-efficiency.stdout.log</string>
  <key>StandardErrorPath</key><string>${LOG_DIR}/daily-efficiency.stderr.log</string>
</dict>
</plist>
PLIST

launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST" 2>/dev/null || launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed $PLIST (daily 09:20)"
echo "Log: $LOG_DIR/daily-efficiency.stdout.log"
bash "${IDEV_ROOT}/scripts/efficiency-cycle.sh"
ls -la "$LOG_DIR/efficiency-latest.md" "$LOG_DIR/efficiency-status.env" 2>/dev/null || true
