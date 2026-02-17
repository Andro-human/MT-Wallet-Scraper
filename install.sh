#!/bin/bash
#
# MTWallet SMS Sync — One-Step Installer
# =======================================
# Sets up automatic SMS sync from your Mac to MTWallet.
#
# What this does:
#   1. Checks prerequisites (Python, iMessage database)
#   2. Asks for your API key (from MTWallet app → Settings)
#   3. Grants Full Disk Access (guides you through it)
#   4. Installs launchd agent (runs every 60 minutes)
#   5. Runs a test sync
#
# Usage:
#   ./install.sh             # Interactive setup
#   ./install.sh uninstall   # Remove everything
#   ./install.sh status      # Check if running
#   ./install.sh update      # Update script (keep config)

set -e

# =============================================================================
# Configuration
# =============================================================================

APP_NAME="MTWallet SMS Sync"
DATA_DIR="$HOME/.mtwallet"
CONFIG_FILE="$DATA_DIR/config.json"
STATE_FILE="$DATA_DIR/state.json"
LOG_DIR="$DATA_DIR"

LABEL="com.mtwallet.sms-sync"
PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST_FILE="$PLIST_DIR/$LABEL.plist"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_BUNDLE="$SCRIPT_DIR/MTWalletSync.app"
SYNC_SCRIPT="$SCRIPT_DIR/sms_sync.py"

BACKEND_URL="https://mtwallet-backend-c6bydgg7gwejd5an.centralindia-01.azurewebsites.net"
SYNC_INTERVAL=3600  # 60 minutes

# =============================================================================
# Colors & Helpers
# =============================================================================

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
BOLD='\033[1m'
DIM='\033[2m'
NC='\033[0m'

ok()   { echo -e "  ${GREEN}✓${NC} $1"; }
warn() { echo -e "  ${YELLOW}⚠${NC} $1"; }
err()  { echo -e "  ${RED}✗${NC} $1"; }
step() { echo -e "\n${BLUE}${BOLD}[$1/$TOTAL_STEPS]${NC} ${BOLD}$2${NC}"; }
info() { echo -e "  ${DIM}$1${NC}"; }

TOTAL_STEPS=6

# =============================================================================
# Step 1: Prerequisites
# =============================================================================

check_prerequisites() {
    step 1 "Checking prerequisites"

    # Python 3
    if command -v python3 &>/dev/null; then
        PYTHON_VERSION=$(python3 --version 2>&1 | cut -d' ' -f2)
        ok "Python 3 installed ($PYTHON_VERSION)"
    else
        err "Python 3 is not installed"
        echo "    Install via: brew install python3"
        exit 1
    fi

    # macOS
    if [[ "$(uname)" != "Darwin" ]]; then
        err "This tool only works on macOS"
        exit 1
    fi
    ok "Running on macOS"

    # Messages database exists
    DB_PATH="$HOME/Library/Messages/chat.db"
    if [ -f "$DB_PATH" ]; then
        ok "Messages database found"
    else
        err "Messages database not found at $DB_PATH"
        echo ""
        echo "    This means iMessage is not set up on this Mac."
        echo "    Open the Messages app and sign in with your Apple ID first."
        exit 1
    fi

    # sms_sync.py exists
    if [ -f "$SYNC_SCRIPT" ]; then
        ok "sms_sync.py found"
    else
        err "sms_sync.py not found at $SYNC_SCRIPT"
        exit 1
    fi

    # .app bundle exists
    if [ -d "$APP_BUNDLE" ]; then
        ok "MTWalletSync.app found"
    else
        err "MTWalletSync.app not found at $APP_BUNDLE"
        echo "    The .app bundle should be in the same directory as this script."
        exit 1
    fi
}

# =============================================================================
# Step 2: iPhone Text Message Forwarding
# =============================================================================

check_iphone_forwarding() {
    step 2 "iPhone Text Message Forwarding"

    echo ""
    echo "    Bank SMS comes to your iPhone. For it to appear on your Mac,"
    echo "    you need to enable Text Message Forwarding."
    echo ""
    echo "    ${BOLD}On your iPhone:${NC}"
    echo "      1. Go to Settings → Messages → Text Message Forwarding"
    echo "      2. Enable your Mac in the list"
    echo ""
    echo "    ${DIM}If you've already done this, just press Enter.${NC}"
    echo ""
    read -p "    Press Enter to continue..."
    ok "iPhone forwarding configured"
}

# =============================================================================
# Step 3: Full Disk Access
# =============================================================================

setup_full_disk_access() {
    step 3 "Full Disk Access"

    # Test if we already have access
    DB_PATH="$HOME/Library/Messages/chat.db"
    if python3 -c "
import sqlite3
try:
    conn = sqlite3.connect('file:$DB_PATH?mode=ro', uri=True)
    conn.execute('SELECT 1 FROM message LIMIT 1')
    conn.close()
    exit(0)
except:
    exit(1)
" 2>/dev/null; then
        ok "Full Disk Access already granted"
        return
    fi

    echo ""
    echo "    The app needs permission to read the Messages database."
    echo "    macOS requires you to add ${BOLD}MTWalletSync.app${NC} to Full Disk Access."
    echo ""
    echo "    ${BOLD}Steps:${NC}"
    echo "      1. System Settings will open to Privacy & Security"
    echo "      2. Scroll down and click ${BOLD}Full Disk Access${NC}"
    echo "      3. Click the ${BOLD}+${NC} button"
    echo "      4. Navigate to:"
    echo "         ${BOLD}$APP_BUNDLE${NC}"
    echo "      5. Click Open"
    echo ""

    read -p "    Press Enter to open System Settings..."
    open "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"

    echo ""
    echo "    ${YELLOW}After adding MTWalletSync.app, come back here.${NC}"
    echo ""
    read -p "    Press Enter when done..."

    # Verify
    if python3 -c "
import sqlite3
try:
    conn = sqlite3.connect('file:$DB_PATH?mode=ro', uri=True)
    conn.execute('SELECT 1 FROM message LIMIT 1')
    conn.close()
    exit(0)
except:
    exit(1)
" 2>/dev/null; then
        ok "Full Disk Access verified!"
    else
        warn "Full Disk Access may not be working yet"
        echo "    You might need to restart your terminal and run this installer again."
        echo "    Or grant access to Terminal.app as well for manual testing."
        echo ""
        read -p "    Press Enter to continue anyway..."
    fi
}

# =============================================================================
# Step 4: API Key
# =============================================================================

setup_api_key() {
    step 4 "API Key Configuration"

    # Check if config already exists with a key
    if [ -f "$CONFIG_FILE" ]; then
        EXISTING_KEY=$(python3 -c "
import json
try:
    with open('$CONFIG_FILE') as f:
        print(json.load(f).get('api_key', ''))
except:
    print('')
" 2>/dev/null)

        if [ -n "$EXISTING_KEY" ] && [ "$EXISTING_KEY" != "" ]; then
            MASKED_KEY="${EXISTING_KEY:0:8}...${EXISTING_KEY: -4}"
            ok "API key already configured ($MASKED_KEY)"
            echo ""
            read -p "    Keep existing key? [Y/n] " -n 1 -r
            echo
            if [[ ! $REPLY =~ ^[Nn]$ ]]; then
                return
            fi
        fi
    fi

    echo ""
    echo "    You need an API key to sync SMS to your MTWallet account."
    echo ""
    echo "    ${BOLD}To get your API key:${NC}"
    echo "      1. Open the MTWallet app in your browser"
    echo "      2. Go to ${BOLD}Settings${NC} → ${BOLD}API Key${NC}"
    echo "      3. Click ${BOLD}Show${NC} and ${BOLD}Copy${NC}"
    echo ""

    while true; do
        read -p "    Paste your API key: " API_KEY

        if [ -z "$API_KEY" ]; then
            warn "API key cannot be empty"
            continue
        fi

        if [ ${#API_KEY} -lt 20 ]; then
            warn "That doesn't look like a valid API key (too short)"
            continue
        fi

        break
    done

    # Save config
    mkdir -p "$DATA_DIR"
    cat > "$CONFIG_FILE" << EOF
{
  "api_key": "$API_KEY",
  "backend_url": "$BACKEND_URL",
  "batch_size": 20,
  "retry_attempts": 3,
  "retry_delay_seconds": 5
}
EOF

    ok "API key saved to $CONFIG_FILE"
}

# =============================================================================
# Step 5: Install launchd Agent
# =============================================================================

install_launchd() {
    step 5 "Installing background sync"

    mkdir -p "$DATA_DIR"
    mkdir -p "$PLIST_DIR"

    # Unload existing if present
    if launchctl list 2>/dev/null | grep -q "$LABEL"; then
        launchctl unload "$PLIST_FILE" 2>/dev/null || true
        info "Unloaded existing agent"
    fi

    # Generate plist
    cat > "$PLIST_FILE" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$LABEL</string>

    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/open</string>
        <string>-a</string>
        <string>$APP_BUNDLE</string>
        <string>--args</string>
        <string>--sync</string>
        <string>-q</string>
    </array>

    <key>StartInterval</key>
    <integer>$SYNC_INTERVAL</integer>

    <key>StandardOutPath</key>
    <string>$LOG_DIR/launchd-stdout.log</string>

    <key>StandardErrorPath</key>
    <string>$LOG_DIR/launchd-stderr.log</string>

    <key>RunAtLoad</key>
    <true/>

    <key>KeepAlive</key>
    <false/>

    <key>Nice</key>
    <integer>10</integer>
</dict>
</plist>
EOF

    # Load the agent
    launchctl load "$PLIST_FILE"
    ok "Background sync installed (runs every 60 minutes)"
    ok "Will also run immediately on login"
}

# =============================================================================
# Step 6: Test Sync
# =============================================================================

test_sync() {
    step 6 "Testing sync"

    echo ""
    info "Running a dry-run to check if SMS can be read..."
    echo ""

    python3 "$SYNC_SCRIPT" --dry-run 2>/dev/null

    if [ $? -eq 0 ]; then
        ok "Dry run successful!"
    else
        warn "Dry run had issues — check logs at $LOG_DIR/sync.log"
    fi

    echo ""
    read -p "    Run a real sync now to send SMS to MTWallet? [Y/n] " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Nn]$ ]]; then
        echo ""
        python3 "$SYNC_SCRIPT" --sync
        echo ""
    fi
}

# =============================================================================
# Print Summary
# =============================================================================

print_summary() {
    echo ""
    echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo -e "${GREEN}  ✓ MTWallet SMS Sync is installed and running!${NC}"
    echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo ""
    echo "  Your SMS will be synced every 60 minutes automatically."
    echo "  New bank transactions will appear in your MTWallet app."
    echo ""
    echo -e "  ${BOLD}Useful commands:${NC}"
    echo "    python3 $SYNC_SCRIPT --status    # Check sync status"
    echo "    python3 $SYNC_SCRIPT --sync      # Sync now"
    echo "    python3 $SYNC_SCRIPT --dry-run   # Preview without sending"
    echo "    python3 $SYNC_SCRIPT --logs      # Watch live logs"
    echo "    python3 $SYNC_SCRIPT --reset     # Re-process all SMS"
    echo ""
    echo -e "  ${BOLD}Files:${NC}"
    echo "    Config:   $CONFIG_FILE"
    echo "    Logs:     $LOG_DIR/sync.log"
    echo "    State:    $DATA_DIR/state.json"
    echo ""
    echo -e "  ${BOLD}Manage:${NC}"
    echo "    ./install.sh status     # Check if agent is running"
    echo "    ./install.sh uninstall  # Remove everything"
    echo "    ./install.sh update     # Update script (keep config)"
    echo ""
}

# =============================================================================
# Uninstall
# =============================================================================

do_uninstall() {
    echo ""
    echo -e "${BOLD}Uninstalling MTWallet SMS Sync...${NC}"
    echo ""

    # Stop launchd agent
    if launchctl list 2>/dev/null | grep -q "$LABEL"; then
        launchctl unload "$PLIST_FILE" 2>/dev/null || true
        ok "Stopped background sync"
    else
        info "Background sync was not running"
    fi

    # Remove plist
    if [ -f "$PLIST_FILE" ]; then
        rm -f "$PLIST_FILE"
        ok "Removed launchd agent"
    fi

    echo ""
    read -p "  Remove all data (config, logs, state)? [y/N] " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        rm -rf "$DATA_DIR"
        ok "Removed $DATA_DIR"
    else
        info "Kept data in $DATA_DIR"
    fi

    echo ""
    echo -e "${GREEN}  ✓ Uninstall complete${NC}"
    echo ""
}

# =============================================================================
# Status
# =============================================================================

do_status() {
    echo ""
    echo -e "${BOLD}MTWallet SMS Sync — Status${NC}"
    echo ""

    # Agent status
    if launchctl list 2>/dev/null | grep -q "$LABEL"; then
        ok "Background sync is running"
        launchctl list 2>/dev/null | grep "$LABEL" | sed 's/^/    /'
    else
        err "Background sync is NOT running"
        echo "    Run: ./install.sh  to set it up"
    fi

    echo ""

    # Config
    if [ -f "$CONFIG_FILE" ]; then
        ok "Config exists at $CONFIG_FILE"
        HAS_KEY=$(python3 -c "
import json
with open('$CONFIG_FILE') as f:
    k = json.load(f).get('api_key','')
print('yes' if k else 'no')
" 2>/dev/null)
        if [ "$HAS_KEY" = "yes" ]; then
            ok "API key is configured"
        else
            err "API key is NOT configured"
        fi
    else
        err "Config not found"
    fi

    # Run script status
    echo ""
    python3 "$SYNC_SCRIPT" --status 2>/dev/null

    # Last log lines
    if [ -f "$LOG_DIR/sync.log" ]; then
        echo "  Last 5 log entries:"
        tail -5 "$LOG_DIR/sync.log" | sed 's/^/    /'
        echo ""
    fi
}

# =============================================================================
# Update (re-copy script, keep config)
# =============================================================================

do_update() {
    echo ""
    echo -e "${BOLD}Updating MTWallet SMS Sync...${NC}"
    echo ""

    # Unload agent
    if launchctl list 2>/dev/null | grep -q "$LABEL"; then
        launchctl unload "$PLIST_FILE" 2>/dev/null || true
        info "Stopped agent"
    fi

    # Reinstall launchd (picks up any plist changes)
    install_launchd

    ok "Update complete — config and state preserved"
    echo ""
}

# =============================================================================
# Main
# =============================================================================

main() {
    echo ""
    echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo -e "${BOLD}  MTWallet SMS Sync — Setup${NC}"
    echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo ""
    echo "  This will set up automatic SMS sync from your Mac to MTWallet."
    echo "  Your bank transaction SMS will be parsed and tracked automatically."
    echo ""

    check_prerequisites
    check_iphone_forwarding
    setup_full_disk_access
    setup_api_key
    install_launchd
    test_sync
    print_summary
}

case "${1:-}" in
    uninstall) do_uninstall ;;
    status)    do_status    ;;
    update)    do_update    ;;
    *)         main         ;;
esac
