# MTWallet SMS Scraper

Automatically sync bank SMS to your MTWallet for AI-powered expense tracking. 

## The Backstory
While building the MT-Wallet project, I initially started with an n8n workflow that scraped financial details through email. However, I soon realized that capturing transactions through SMS is much more effective in India. 

My first approach for SMS was fetching the messages through a macOS desktop app by reading the local `chat.db`. Soon after, I realized I could build automations directly from the iOS Shortcuts app to make API requests straight from the iPhone whenever an SMS is received. I've since shifted primarily to using the Shortcuts approach for its immediacy and reliability.

This repository includes instructions and scripts for **both** approaches.

---

## Approach 1: iOS Shortcuts (Recommended)

This approach runs directly on your iPhone and is split into two independent parts (Producer & Consumer) to ensure no data is lost during network lag or system crashes. I have included the files for the child and master node in this repository.

### The Architecture: Producer & Consumer

#### 1. The Master Node (The Producer)
* **Trigger:** An iOS Personal Automation (e.g., "When I receive a message").
* **Role:** Acts as a high-speed "catcher".
* **Logic:** It extracts the sender and text, cleans the data, and immediately writes a unique file to a local `/Queue/` folder on your iPhone.
* **Why:** By staying offline and local, it finishes in milliseconds, clearing the "execution slot" for the next incoming message.

#### 2. The Worker (The Consumer)
* **Trigger:** Called by the Master Node (or can be run on a schedule / manual tap).
* **Role:** Acts as the "delivery truck".
* **Logic:** It looks for all files in the `/Queue/` folder, sends them to your Azure backend via a POST request, and deletes them *only* after a successful `200 OK` response.
* **Why:** If the internet is down, the Worker fails, but the files stay safely in the folder until the next successful run.

### ⚠️ Important: iOS Automation Limitations

Due to Apple's security model, Personal Automations (the triggers that watch for SMS messages in the background) **cannot be exported or shared as files**. 

To use this project, you must manually recreate the Master Node on your device:

1. **Install Worker:** Download and install the Worker shortcut from this repo on your iPhone.
2. **Create Automation:** Open the Shortcuts app and go to the **Automation** tab. Create a new Message automation (e.g., "When I receive a message from Bank").
3. **Configure Settings:** Set it to **Run Immediately** and turn off **Notify When Run**.
4. **Recreate Master Node:** Inside that automation, manually add the actions (Regex, Text, Save File) exactly as shown in the `MasterNode.png` screenshot provided in this repo.
5. **Call the Worker:** Finally, add the **Run Shortcut** action at the very end of the automation to call the Worker shortcut you installed in Step 1.

---

## Approach 2: macOS Desktop App Sync (Legacy)

If you prefer to sync your messages via your Mac (which syncs with your iPhone via iCloud), you can use the desktop script.

### How It Works
```text
iPhone (SMS)  →  iCloud Sync  →  Mac chat.db  →  MTWallet Backend (AI parsing)
```
1. **iPhone** receives SMS from banks.
2. **iCloud** syncs those SMS to your Mac's Messages app.
3. This script reads the SMS from the local database (`chat.db`) in read-only mode.
4. Sends them to MTWallet's backend where AI classifies transactions.

### Setup (5 minutes)

**Prerequisites:** iPhone with Text Message Forwarding to Mac enabled, macOS, Python 3.

```bash
git clone <repo-url>
cd MTWallet-scraper
chmod +x install.sh
./install.sh
```

The installer will guide you through granting **Full Disk Access** (required to read the Messages database), configuring your API key, and setting up a background sync agent (runs every 60 minutes via `launchd`).

### Commands & Configuration
- **Check sync status:** `python3 sms_sync.py --status`
- **Force sync now:** `python3 sms_sync.py --sync`
- **Config file:** `~/.mtwallet/config.json` (Stores API key, backend URL, batch size).

*Note: The script opens `chat.db` in read-only mode, and all AI parsing happens securely on your server backend.*
