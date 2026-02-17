# MTWallet SMS Sync (macOS)

Automatically syncs bank SMS from your iPhone → Mac → MTWallet for AI-powered expense tracking.

## How It Works

```
iPhone (SMS)  →  iCloud Sync  →  Mac chat.db  →  MTWallet Backend (AI parsing)
                                                        ↓
                                                  Transactions appear
                                                  in your MTWallet app
```

1. Your **iPhone** receives SMS from banks (HDFC, ICICI, Kotak, etc.)
2. **iCloud** syncs those SMS to your Mac's Messages app
3. This script reads the SMS from the local database (read-only, safe)
4. Sends them to MTWallet's backend where AI classifies transactions
5. Transactions appear in your MTWallet dashboard

## Prerequisites

- **macOS** (any recent version)
- **Python 3** (pre-installed on macOS)
- **iPhone** with Text Message Forwarding enabled
- **MTWallet account** with an API key

## Setup (5 minutes)

```bash
git clone <repo-url>
cd MTWallet/scaper
chmod +x install.sh
./install.sh
```

The installer will walk you through:

1. ✅ Check prerequisites
2. ✅ Guide you to enable iPhone Text Message Forwarding
3. ✅ Set up Full Disk Access (needed to read Messages database)
4. ✅ Ask for your API key (from MTWallet app → Settings)
5. ✅ Install background sync (runs every 60 minutes via launchd)
6. ✅ Run a test sync

That's it. Once installed, it runs silently in the background.

## Commands

```bash
# Check sync status
python3 sms_sync.py --status

# Force sync now
python3 sms_sync.py --sync

# Preview SMS without sending
python3 sms_sync.py --dry-run

# Watch live logs
python3 sms_sync.py --logs

# Re-process all SMS from scratch
python3 sms_sync.py --reset

# Check if background agent is running
./install.sh status

# Update script (keeps your config)
./install.sh update

# Uninstall
./install.sh uninstall
```

## Configuration

Config file: `~/.mtwallet/config.json`

```json
{
  "api_key": "your-api-key-here",
  "backend_url": "https://mtwallet-backend-....azurewebsites.net",
  "batch_size": 20,
  "retry_attempts": 3,
  "retry_delay_seconds": 5
}
```

| Setting | Description | Default |
|---------|-------------|---------|
| `api_key` | Your MTWallet API key (from Settings page) | Required |
| `backend_url` | Backend URL (pre-configured) | MTWallet server |
| `batch_size` | Max SMS per sync | `20` |
| `retry_attempts` | Retries on failure | `3` |

### Changing your API key

Edit the config file:

```bash
nano ~/.mtwallet/config.json
```

No restart needed — the script reads config fresh on every run.

## Files

| File | Purpose |
|------|---------|
| `~/.mtwallet/config.json` | Your configuration (API key, etc.) |
| `~/.mtwallet/state.json` | Sync state (last processed message ID) |
| `~/.mtwallet/sync.log` | Sync history and debug logs |
| `~/.mtwallet/debug_messages.json` | Last batch of SMS (for debugging) |

## Troubleshooting

### "Permission denied" reading Messages database

Grant Full Disk Access to `MTWalletSync.app`:
1. System Settings → Privacy & Security → Full Disk Access
2. Click + → Navigate to `MTWalletSync.app` in this folder
3. Restart terminal

### SMS not appearing on Mac

Enable Text Message Forwarding on your iPhone:
1. Settings → Messages → Text Message Forwarding
2. Enable your Mac

### "API key not configured"

1. Open MTWallet app → Settings → API Key → Copy
2. Run `./install.sh` again, or edit `~/.mtwallet/config.json`

### Background sync not running

```bash
# Check status
./install.sh status

# Reinstall
./install.sh update
```

## How the .app bundle works

macOS only allows `.app` bundles in the Full Disk Access list (not raw scripts). `MTWalletSync.app` is a thin wrapper that:
1. Gets granted Full Disk Access by macOS
2. Runs `sms_sync.py` with that permission
3. launchd launches it every 60 minutes

## Security

- The script opens `chat.db` in **read-only mode** — it cannot modify your messages
- SMS is sent over **HTTPS** to the MTWallet backend
- Your API key is stored locally in `~/.mtwallet/config.json`
- The AI parsing happens server-side; only transaction data is stored
- Non-financial SMS (personal messages, OTPs) are discarded by the AI

## Uninstall

```bash
./install.sh uninstall
```

This stops the background sync and optionally removes all data.
