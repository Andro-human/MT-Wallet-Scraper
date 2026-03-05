#!/usr/bin/env python3
"""
MTWallet SMS Sync
-----------------
Reads SMS messages from macOS Messages database and sends to backend for
AI-powered parsing and categorization.

Usage:
    python sms_sync.py              # Normal sync
    python sms_sync.py --status     # Show status
    python sms_sync.py --sync       # Force sync now
    python sms_sync.py --logs       # Tail logs
    python sms_sync.py --reset      # Reset state (re-process all)
    python sms_sync.py --dry-run    # Show SMS that would be sent (no API call)
"""

import argparse
import json
import logging
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
import ssl

# =============================================================================
# CONFIGURATION
# =============================================================================

APP_NAME = "MTWallet"
APP_DIR = Path.home() / ".mtwallet"
CONFIG_FILE = APP_DIR / "config.json"
STATE_FILE = APP_DIR / "state.json"
LOG_FILE = APP_DIR / "sync.log"
DEBUG_LOG_FILE = APP_DIR / "debug_messages.json"

# macOS Messages database
MESSAGES_DB = Path.home() / "Library" / "Messages" / "chat.db"

# Mac Absolute Time epoch (Jan 1, 2001) to Unix epoch offset
MAC_EPOCH_OFFSET = 978307200

# Backend configuration
BACKEND_URL = "https://mtwallet-backend-c6bydgg7gwejd5an.centralindia-01.azurewebsites.net"

# Default configuration
DEFAULT_CONFIG = {
    "api_key": "",  # Your MTWallet API key from Settings page
    "backend_url": BACKEND_URL,  # Override with deployed URL
    "batch_size": 20,  # Max SMS per API call
    "retry_attempts": 3,
    "retry_delay_seconds": 5,
}


# =============================================================================
# LOGGING SETUP
# =============================================================================

def setup_logging():
    """Configure logging to file and console."""
    APP_DIR.mkdir(parents=True, exist_ok=True)
    
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(LOG_FILE),
            logging.StreamHandler(sys.stdout),
        ],
    )
    return logging.getLogger(APP_NAME)


logger = setup_logging()


# =============================================================================
# CONFIGURATION MANAGEMENT
# =============================================================================

def load_config() -> dict:
    """Load configuration from file, or create default."""
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r") as f:
                user_config = json.load(f)
            config = {**DEFAULT_CONFIG, **user_config}
            return config
        except json.JSONDecodeError as e:
            logger.error(f"Invalid config file: {e}")
            logger.info("Using default configuration")
    
    # Create default config file
    APP_DIR.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(DEFAULT_CONFIG, f, indent=2)
    logger.info(f"Created default config at {CONFIG_FILE}")
    logger.info(f"Please add your API key to {CONFIG_FILE}")
    
    return DEFAULT_CONFIG


def load_state() -> dict:
    """Load sync state (last processed ROWID)."""
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except json.JSONDecodeError:
            logger.warning("Corrupted state file, starting fresh")
    
    return {
        "last_rowid": 0,
        "last_sync": None,
        "total_sms_sent": 0,
        "total_transactions": 0,
    }


def save_state(state: dict):
    """Save sync state."""
    APP_DIR.mkdir(parents=True, exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


# =============================================================================
# DATABASE ACCESS
# =============================================================================

def extract_text_from_attributed_body(blob: bytes) -> str:
    """Extract plain text from NSAttributedString blob."""
    if not blob:
        return None
    
    try:
        idx = blob.find(b'NSString')
        if idx == -1:
            return None
        
        remaining = blob[idx + 8:]
        plus_idx = remaining.find(b'+')
        if plus_idx == -1:
            return None
        
        text_start = plus_idx + 2
        text_part = remaining[text_start:]
        
        result = []
        for byte in text_part:
            if byte >= 32 or byte == 10:
                result.append(byte)
            elif len(result) > 5:
                break
        
        if not result:
            return None
        
        decoded = bytes(result).decode('utf-8', errors='replace').strip()
        decoded = re.sub(r'^[\ufffd\x00-\x1f]+', '', decoded)
        decoded = re.sub(r'[\ufffd\x00-\x1f]+$', '', decoded)
        decoded = decoded.strip()
        
        return decoded if decoded else None
        
    except Exception:
        return None


def mac_time_to_datetime(mac_timestamp: int) -> datetime:
    """Convert Mac Absolute Time to datetime."""
    if mac_timestamp is None:
        return None
    
    if mac_timestamp > 1e12:
        mac_timestamp = mac_timestamp / 1e9
    
    unix_timestamp = mac_timestamp + MAC_EPOCH_OFFSET
    return datetime.fromtimestamp(unix_timestamp, tz=timezone.utc)


def check_db_access() -> tuple[bool, str]:
    """Check if we can access the Messages database."""
    if not MESSAGES_DB.exists():
        return False, f"Database not found: {MESSAGES_DB}"
    
    try:
        conn = sqlite3.connect(f"file:{MESSAGES_DB}?mode=ro", uri=True)
        conn.execute("SELECT 1 FROM message LIMIT 1")
        conn.close()
        return True, "Database accessible"
    except sqlite3.OperationalError as e:
        if "unable to open database" in str(e).lower():
            return False, (
                "Permission denied. Grant Full Disk Access to Terminal:\n"
                "  System Preferences → Privacy & Security → Full Disk Access → Add Terminal"
            )
        return False, f"Database error: {e}"


def fetch_messages(since_rowid: int, limit: int = 500) -> list[dict]:
    """
    Fetch SMS messages from chat.db since the given ROWID.
    Returns ALL SMS - backend will determine which are transactions.
    """
    messages = []
    
    try:
        conn = sqlite3.connect(
            f"file:{MESSAGES_DB}?mode=ro",
            uri=True,
            timeout=10.0,
        )
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # Fetch ALL SMS (not iMessage) - let backend AI filter transactions
        query = """
            SELECT 
                m.ROWID as id,
                m.text as body,
                m.attributedBody,
                m.date as timestamp,
                m.is_from_me,
                h.id as sender,
                m.service
            FROM message m
            LEFT JOIN handle h ON m.handle_id = h.ROWID
            WHERE m.ROWID > ?
              AND m.service = 'SMS'
              AND (m.text IS NOT NULL OR m.attributedBody IS NOT NULL)
              AND m.is_from_me = 0
            ORDER BY m.ROWID ASC
            LIMIT ?
        """
        
        cursor.execute(query, (since_rowid, limit))
        rows = cursor.fetchall()
        
        for row in rows:
            body = row["body"]
            if not body and row["attributedBody"]:
                body = extract_text_from_attributed_body(row["attributedBody"])
            
            if not body or not body.strip():
                continue
            
            msg = {
                "id": row["id"],
                "sender": row["sender"] or "Unknown",
                "body": body.strip(),
                "timestamp": None,
            }
            
            if row["timestamp"]:
                dt = mac_time_to_datetime(row["timestamp"])
                if dt:
                    msg["timestamp"] = dt.isoformat()
            
            messages.append(msg)
        
        conn.close()
        logger.info(f"Fetched {len(messages)} SMS messages from database")
        
    except sqlite3.OperationalError as e:
        if "database is locked" in str(e).lower():
            logger.warning("Database is locked, will retry later")
        else:
            logger.error(f"Database error: {e}")
        raise
    
    return messages


# =============================================================================
# SUPABASE API
# =============================================================================

def warmup_backend(config: dict) -> bool:
    """
    Hit the health endpoint to wake up the Azure App Service.
    Azure Free/Basic tier spins down after ~20 min of inactivity.
    The first request wakes it up (cold start takes ~10-30 seconds).
    """
    backend_url = config.get("backend_url", BACKEND_URL)
    url = f"{backend_url}/"
    
    ssl_context = ssl.create_default_context()
    ssl_context.check_hostname = False
    ssl_context.verify_mode = ssl.CERT_NONE
    
    logger.info(f"Warming up backend at {backend_url}...")
    
    for attempt in range(3):
        try:
            req = Request(url, method="GET")
            with urlopen(req, timeout=60, context=ssl_context) as response:
                data = json.loads(response.read().decode())
                if data.get("status") == "running":
                    logger.info(f"Backend is warm: {data.get('name')} v{data.get('version')}")
                    return True
                else:
                    logger.warning(f"Unexpected health response: {data}")
                    return True  # Still reachable, proceed anyway
        except HTTPError as e:
            logger.warning(f"Warmup HTTP error (attempt {attempt + 1}): {e.code}")
        except URLError as e:
            logger.warning(f"Warmup connection error (attempt {attempt + 1}): {e.reason}")
        except Exception as e:
            logger.warning(f"Warmup error (attempt {attempt + 1}): {e}")
        
        if attempt < 2:
            import time
            logger.info("Waiting for backend to spin up...")
            time.sleep(10)  # Give Azure time to cold-start
    
    logger.error("Backend failed to respond after warmup attempts")
    return False


def send_to_backend(messages: list[dict], api_key: str, config: dict) -> dict:
    """
    Send SMS messages to backend API for AI parsing.
    
    Returns response with counts: {inserted: N, skipped: N, errors: N}
    """
    backend_url = config.get("backend_url", BACKEND_URL)
    url = f"{backend_url}/api/sms/ingest"
    
    payload = {
        "messages": messages,
        "api_key": api_key,
    }
    
    retry_attempts = config.get("retry_attempts", 3)
    retry_delay = config.get("retry_delay_seconds", 5)
    
    ssl_context = ssl.create_default_context()
    ssl_context.check_hostname = False
    ssl_context.verify_mode = ssl.CERT_NONE
    
    for attempt in range(retry_attempts):
        try:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req = Request(
                url,
                data=data,
                headers={
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            
            with urlopen(req, timeout=120, context=ssl_context) as response:
                response_data = json.loads(response.read().decode())
                
                if response.status == 200:
                    return response_data
                else:
                    logger.warning(f"Backend returned status {response.status}")
                    
        except HTTPError as e:
            error_body = e.read().decode() if e.fp else ""
            logger.warning(f"Backend HTTP error (attempt {attempt + 1}): {e.code} - {error_body[:200]}")
        except URLError as e:
            logger.warning(f"Backend connection error (attempt {attempt + 1}): {e.reason}")
        except Exception as e:
            logger.warning(f"Backend error (attempt {attempt + 1}): {e}")
        
        if attempt < retry_attempts - 1:
            import time
            time.sleep(retry_delay)
    
    logger.error(f"Failed to send to backend after {retry_attempts} attempts")
    return {"error": "Failed to connect to backend", "inserted": 0, "skipped": 0}


# =============================================================================
# MAIN SYNC LOGIC
# =============================================================================

def sync(force: bool = False, dry_run: bool = False) -> bool:
    """
    Main sync function.
    
    1. Load state (last processed ROWID)
    2. Fetch new SMS messages
    3. Send to backend for AI parsing
    4. Update state
    
    Returns True if successful.
    """
    logger.info("=" * 50)
    logger.info("Starting sync..." + (" (DRY RUN)" if dry_run else ""))
    
    config = load_config()
    state = load_state()
    last_rowid = state.get("last_rowid", 0)
    
    api_key = config.get("api_key", "")
    
    if not api_key and not dry_run:
        logger.error(f"API key not configured. Add your API key to {CONFIG_FILE}")
        logger.info("Get your API key from: MTWallet App → Settings → API Key")
        return False
    
    # Check database access
    accessible, message = check_db_access()
    if not accessible:
        logger.error(message)
        return False
    
    try:
        # Fetch new SMS messages
        batch_size = config.get("batch_size", 50)
        messages = fetch_messages(last_rowid, limit=batch_size)
        
        if not messages:
            logger.info("No new SMS messages")
            state["last_sync"] = datetime.now(timezone.utc).isoformat()
            save_state(state)
            return True
        
        # Track max ROWID
        max_rowid = max(msg["id"] for msg in messages)
        
        # Save debug log
        debug_log = {
            "sync_time": datetime.now(timezone.utc).isoformat(),
            "dry_run": dry_run,
            "total_sms": len(messages),
            "messages": messages,
        }
        APP_DIR.mkdir(parents=True, exist_ok=True)
        with open(DEBUG_LOG_FILE, "w") as f:
            json.dump(debug_log, f, indent=2, ensure_ascii=False)
        logger.info(f"Debug log saved to {DEBUG_LOG_FILE}")
        
        if dry_run:
            # Just print what would be sent
            print(f"\n{'='*60}")
            print(f"  DRY RUN - {len(messages)} SMS would be sent to backend")
            print(f"{'='*60}\n")
            
            for msg in messages[:15]:
                sender = (msg.get('sender') or 'Unknown')[:12].ljust(12)
                body = (msg.get('body') or '')[:55].replace('\n', ' ')
                print(f"  [{msg['id']}] {sender} | {body}...")
            
            if len(messages) > 15:
                print(f"\n  ... and {len(messages) - 15} more\n")
            
            print(f"  Full message log: {DEBUG_LOG_FILE}\n")
            return True
        
        # Warm up backend (Azure cold start)
        if not warmup_backend(config):
            logger.error("Backend is not reachable, aborting sync")
            return False
        
        # Send to backend for AI parsing
        logger.info(f"Sending {len(messages)} SMS to backend for parsing...")
        result = send_to_backend(messages, api_key, config)
        
        if "error" in result and result.get("inserted", 0) == 0:
            logger.error(f"Backend error: {result.get('error')}")
            return False
        
        inserted = result.get("inserted", 0)
        skipped = result.get("skipped", 0)
        errors = result.get("errors", 0)
        
        logger.info(f"Backend response: {inserted} transactions inserted, {skipped} skipped, {errors} errors")
        
        # Update state
        state["last_rowid"] = max_rowid
        state["last_sync"] = datetime.now(timezone.utc).isoformat()
        state["total_sms_sent"] = state.get("total_sms_sent", 0) + len(messages)
        state["total_transactions"] = state.get("total_transactions", 0) + inserted
        save_state(state)
        
        logger.info(f"Sync complete. Processed up to ROWID {max_rowid}")
        return True
        
    except Exception as e:
        logger.error(f"Sync failed: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return False


# =============================================================================
# CLI COMMANDS
# =============================================================================

def cmd_status():
    """Show current sync status."""
    state = load_state()
    config = load_config()
    
    accessible, db_message = check_db_access()
    
    print(f"\n{'='*50}")
    print(f"  {APP_NAME} Status")
    print(f"{'='*50}\n")
    
    print(f"  Database:          {'✓ Accessible' if accessible else '✗ ' + db_message}")
    print(f"  API Key:           {'✓ Configured' if config.get('api_key') else '✗ Not configured'}")
    print(f"  Last ROWID:        {state.get('last_rowid', 0)}")
    print(f"  Last Sync:         {state.get('last_sync', 'Never')}")
    print(f"  Total SMS Sent:    {state.get('total_sms_sent', 0)}")
    print(f"  Total Transactions: {state.get('total_transactions', 0)}")
    print(f"\n  Config:            {CONFIG_FILE}")
    print(f"  State:             {STATE_FILE}")
    print(f"  Debug Log:         {DEBUG_LOG_FILE}")
    print(f"  Logs:              {LOG_FILE}")
    print()
    
    if not config.get('api_key'):
        print("  ⚠️  To start syncing:")
        print(f"     1. Get your API key from MTWallet App → Settings")
        print(f"     2. Add it to {CONFIG_FILE}")
        print()


def cmd_logs():
    """Tail the log file."""
    if not LOG_FILE.exists():
        print(f"No log file found at {LOG_FILE}")
        return
    
    try:
        subprocess.run(["tail", "-f", "-n", "50", str(LOG_FILE)])
    except KeyboardInterrupt:
        pass


def cmd_reset():
    """Reset state to reprocess all messages."""
    confirm = input("This will reset state and reprocess all messages. Continue? [y/N] ")
    if confirm.lower() != "y":
        print("Cancelled.")
        return
    
    if STATE_FILE.exists():
        STATE_FILE.unlink()
    
    print("State reset. Next sync will process all messages.")


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description=f"{APP_NAME} - SMS Sync for Finance Tracking",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python sms_sync.py              # Run normal sync
  python sms_sync.py --dry-run    # Show SMS without sending
  python sms_sync.py --status     # Show sync status
  python sms_sync.py --sync       # Force sync now
  python sms_sync.py --logs       # Tail log file
  python sms_sync.py --reset      # Reset state
        """,
    )
    
    parser.add_argument("--status", action="store_true", help="Show sync status")
    parser.add_argument("--sync", action="store_true", help="Force sync now")
    parser.add_argument("--dry-run", action="store_true", help="Show SMS without sending to backend")
    parser.add_argument("--logs", action="store_true", help="Tail log file")
    parser.add_argument("--reset", action="store_true", help="Reset state")
    parser.add_argument("--quiet", "-q", action="store_true", help="Suppress output")
    
    args = parser.parse_args()
    
    if args.quiet:
        logging.getLogger(APP_NAME).setLevel(logging.WARNING)
    
    if args.status:
        cmd_status()
    elif args.logs:
        cmd_logs()
    elif args.reset:
        cmd_reset()
    else:
        success = sync(force=args.sync, dry_run=args.dry_run)
        sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
