# ChatGPT to Obsidian Sync

A lightweight local setup that captures the latest ChatGPT prompt/reply from the browser and saves it into an Obsidian vault using one file per conversation.

It is designed for people who want to keep working in the ChatGPT web UI, but persist useful conversations into Obsidian without manual copy and paste.

## What it does

- Captures the latest user prompt and assistant reply from the current ChatGPT page
- Detects the active ChatGPT Project from the sidebar when available
- Mirrors ChatGPT Projects into an Obsidian folder structure
- Uses one Markdown file per conversation
- Appends new captures to the same note
- Skips duplicate captures using a content hash

Example vault path:

```text
ChatGPT/Engineering/OpenClaw Use Cases.md
```

## Architecture

```text
ChatGPT in browser
  -> Chrome extension
  -> local Flask bridge on 127.0.0.1:8765
  -> Obsidian Local REST API plugin
  -> Markdown notes in your vault
```

## How note storage works

- Project name -> folder in `ChatGPT/`
- Conversation title -> Markdown filename
- Each save action -> appended capture block in the same file

Example note structure:

```markdown
---
source: chatgpt
project: Engineering
conversation: OpenClaw Use Cases
created: 2026-03-18T19:00:00Z
updated: 2026-03-18T19:05:00Z
chat_url: https://chatgpt.com/...
tags:
  - chatgpt
---

# OpenClaw Use Cases

## Context
Imported from ChatGPT conversation.

## Captures

### 2026-03-18T19:00:00Z
<!-- capture_hash: ... -->

#### Prompt
What might be good things to do with OpenClaw?

#### Reply
...
```

## Prerequisites

- Obsidian desktop app
- Obsidian Community Plugins enabled
- Chrome or another Chromium-based browser
- Python 3.10+

## Step 1: Install the Obsidian plugin

Install the **Local REST API** community plugin in Obsidian.

In Obsidian:

1. Go to **Settings -> Community plugins**
2. Turn off safe mode if needed
3. Search for **Local REST API**
4. Install and enable it
5. Copy the API key from the plugin settings
6. Note the base URL and port, for example:

```text
https://127.0.0.1:27124
```

Use the **HTTPS** URL from the plugin settings. The insecure HTTP port (27123) is disabled by default in recent plugin versions.

You can validate it with curl:

```bash
curl -k \
  -X PUT "https://127.0.0.1:27124/vault/ChatGPT/Test.md" \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -H "Content-Type: text/markdown" \
  --data "# Test\n\nHello from curl"
```

## Step 2: Run the local bridge

Clone the repo and install dependencies:

```bash
git clone https://github.com/yourname/chatbridge.git
cd chatbridge
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Set environment variables (copy `.env.example` as a reference):

```bash
export OBSIDIAN_API_BASE="https://127.0.0.1:27124"
export OBSIDIAN_API_KEY="YOUR_API_KEY"
# Optional but recommended if you have more than one vault:
export OBSIDIAN_VAULT_MARKER="ChatGPT/.chatbridge-vault.md"
```

Start the bridge:

```bash
python bridge.py
```

The bridge will run on:

```text
http://127.0.0.1:8765
```

Optional health check:

```bash
curl http://127.0.0.1:8765/health
```

## Step 3: Load the browser extension

The extension lives in `chatgpt-to-obsidian-extension/`.

In Chrome:

1. Open `chrome://extensions`
2. Enable **Developer mode**
3. Click **Load unpacked**
4. Select the `chatgpt-to-obsidian-extension/` folder from this repo

The extension adds a toolbar action called **Save to Obsidian**.

## Step 4: Use it

1. Open a ChatGPT conversation
2. Click the extension icon
3. The latest prompt/reply pair will be sent to the local bridge
4. The bridge will create or append a note in Obsidian

If the conversation is inside a ChatGPT Project, the extension tries to detect it from the active sidebar item and create a matching folder.

## Current extraction logic

The extension currently extracts:

- latest user prompt from elements with `data-message-author-role="user"`
- latest assistant reply from elements with `data-message-author-role="assistant"`
- active conversation title from the sidebar item with `data-sidebar-item="true"` and `data-active`
- project name from the active sidebar item's `aria-label`, for example:

```text
OpenClaw Use Cases, chat in project Engineering
```

This worked against the current ChatGPT DOM at the time this project was created, but ChatGPT's HTML may change over time.

## Troubleshooting

### Notes are created but I cannot see them in Obsidian

The Local REST API writes to **whichever vault is currently bound to the API port**, not necessarily the vault window you are looking at.

Common causes:

- **Two vaults open at once** — both have the REST API plugin enabled and compete for port 27124. Captures land in the vault whose window most recently owned the port.
- **Looking in the wrong vault** — search the filesystem for the note path logged by the bridge, e.g. `ChatGPT/Project/Conversation.md`.

Checks:

1. Close extra Obsidian windows so only your main vault is open.
2. Run `curl http://127.0.0.1:8765/health` — if `OBSIDIAN_VAULT_MARKER` is set, it warns when the marker file is missing from the active vault.
3. Create a sentinel file in your main vault: `ChatGPT/.chatbridge-vault.md`
4. Search disk: `find ~/Obsidian-vault -name "Your Conversation Title.md"`

### The bridge cannot reach Obsidian

Check:

- Obsidian is open
- Local REST API plugin is enabled
- `OBSIDIAN_API_BASE` is correct
- `OBSIDIAN_API_KEY` is correct
- curl to the Obsidian API works

### The extension logs `Failed to fetch`

Check:

- the Flask bridge is running on `127.0.0.1:8765`
- the extension was reloaded after code changes
- host permissions include `http://127.0.0.1:8765/*`

### The wrong title or project is used

ChatGPT DOM selectors may have changed. Inspect the current sidebar DOM and adjust the selector logic in `extension/background.js`.

### Duplicate content is appended

The bridge uses a short SHA-256 hash of `(prompt + reply)` and stores it in an HTML comment. Repeated saves of the exact same capture should be skipped.

## Privacy and security

This setup is local-first:

- the extension posts only to `127.0.0.1`
- the bridge binds to `127.0.0.1`
- notes are written to your local Obsidian vault via the Obsidian plugin API

Still, review the code yourself before using it with sensitive conversations.

## Limitations

- It currently saves the latest prompt/reply pair, not the full thread
- It depends on ChatGPT DOM selectors that may change
- Project detection is based on the active sidebar item and may not work in every ChatGPT view
- It is tested for local desktop use, not multi-machine sync

## Good next improvements

- add a popup UI with confirmation and mode selection
- support full-thread capture
- support Firefox
- improve project and title fallback logic
- add note templating and tagging rules
- package the bridge with a `.env` file and startup script

## Repo structure

```text
.
├── bridge.py
├── requirements.txt
├── README.md
├── LICENSE
├── .gitignore
├── .env.example
└── chatgpt-to-obsidian-extension/
    ├── manifest.json
    └── background.js
```

## License

MIT
