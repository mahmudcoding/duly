#!/bin/zsh
# Runs Duly in the background, from login on: it reads every source every 30 minutes and sends the
# Telegram reminders whether or not the Duly window is open. Duly.app then only shows it.
#   ./macos/agent.sh install     start now and at every login (a macOS LaunchAgent)
#   ./macos/agent.sh restart     after changing the code
#   ./macos/agent.sh uninstall   stop, and no longer start at login
#   ./macos/agent.sh status
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"
LABEL=app.duly.server
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/Duly/server.log"
DOMAIN="gui/$(id -u)"

case "${1:-status}" in
  install)
    [ -x "$ROOT/.venv/bin/python" ] || { echo "No Python environment in $ROOT: run  uv sync  there first"; exit 1; }
    mkdir -p "$(dirname "$PLIST")" "$(dirname "$LOG")"
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>AssociatedBundleIdentifiers</key><array><string>app.duly.Duly</string></array>
  <key>ProgramArguments</key>
  <array><string>$ROOT/.venv/bin/python</string><string>-u</string><string>-m</string><string>duly</string></array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PYTHONUNBUFFERED</key><string>1</string>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF
    plutil -lint "$PLIST" >/dev/null
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "Duly runs in the background now, and from every login on ($PLIST)"
    ;;
  restart)
    launchctl kickstart -k "$DOMAIN/$LABEL" && echo "Duly restarted"
    ;;
  uninstall)
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    echo "Duly no longer runs in the background"
    ;;
  status)
    if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
      launchctl print "$DOMAIN/$LABEL" | grep -E "^\s+(state|pid|last exit code) =" | sed 's/^\s*//'
    else
      echo "not installed"
    fi
    ;;
  *) echo "usage: $0 install | restart | uninstall | status"; exit 1 ;;
esac
