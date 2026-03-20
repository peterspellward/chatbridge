from flask import Flask, request, jsonify
import logging
import os
import re
import requests
import hashlib
from pathlib import PurePosixPath
from markdownify import markdownify as _md_convert

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(__name__)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024  # 1 MB request cap

OBSIDIAN_API_BASE = os.environ["OBSIDIAN_API_BASE"]   # e.g. https://127.0.0.1:27123
OBSIDIAN_API_KEY = os.environ["OBSIDIAN_API_KEY"]

MAX_FIELD_LEN      = 200_000   # characters per prompt/reply field (plain text / final markdown)
MAX_HTML_FIELD_LEN = 800_000   # raw HTML is typically ~4× plain text

def _html_to_md(html: str) -> str:
    """Convert ChatGPT reply HTML to clean Markdown for Obsidian."""
    return _md_convert(html, heading_style="ATX", strip=["script", "style"]).strip()

def clean_name(name: str, fallback: str) -> str:
    if not name or not name.strip():
        return fallback
    name = name.strip()
    name = re.sub(r'[/:]+', ' - ', name)
    name = re.sub(r'\s+', ' ', name)
    return name[:180]

def build_note_path(project: str, conversation: str) -> str:
    project_name = clean_name(project, "General")
    conversation_name = clean_name(conversation, "Untitled Conversation")
    return str(PurePosixPath("ChatGPT") / project_name / f"{conversation_name}.md")

def capture_hash(prompt: str, reply: str) -> str:
    data = (prompt or "") + "\n---\n" + (reply or "")
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]

def render_new_note(project: str, conversation: str, url: str, captured_at: str, prompt: str, reply: str) -> str:
    h = capture_hash(prompt, reply)
    return f"""---
source: chatgpt
project: {project}
conversation: {conversation}
created: {captured_at}
updated: {captured_at}
chat_url: {url or ""}
tags:
  - chatgpt
---

# {conversation}

## Context
Imported from ChatGPT conversation.

## Captures

### {captured_at}
<!-- capture_hash: {h} -->

#### Prompt
{prompt.strip() if prompt else "(not captured)"}

#### Reply
{reply.strip() if reply else "(empty)"}

---
"""

def render_capture_block(captured_at: str, prompt: str, reply: str) -> str:
    h = capture_hash(prompt, reply)
    return f"""
### {captured_at}
<!-- capture_hash: {h} -->

#### Prompt
{prompt.strip() if prompt else "(not captured)"}

#### Reply
{reply.strip() if reply else "(empty)"}

---
"""

def update_updated_field(content: str, captured_at: str) -> str:
    if re.search(r"^updated:\s+.*$", content, flags=re.MULTILINE):
        return re.sub(r"^updated:\s+.*$", f"updated: {captured_at}", content, flags=re.MULTILINE)
    return content

def already_present(content: str, prompt: str, reply: str) -> bool:
    h = capture_hash(prompt, reply)
    return f"capture_hash: {h}" in content

def auth_headers():
    return {
        "Authorization": f"Bearer {OBSIDIAN_API_KEY}",
    }

def obsidian_get(path: str):
    url = f"{OBSIDIAN_API_BASE}/vault/{path}"
    return requests.get(url, headers=auth_headers(), verify=False)

def obsidian_put(path: str, content: str):
    url = f"{OBSIDIAN_API_BASE}/vault/{path}"
    headers = {
        **auth_headers(),
        "Content-Type": "text/markdown"
    }
    return requests.put(url, headers=headers, data=content.encode("utf-8"), verify=False)

@app.get("/health")
def health():
    return jsonify({"ok": True})


@app.post("/capture")
def capture():
    payload = request.get_json(force=True, silent=True)
    if payload is None:
        return jsonify({"ok": False, "error": "invalid JSON"}), 400

    project = payload.get("project", "General")
    conversation = payload.get("conversation", "Untitled Conversation")
    prompt     = str(payload.get("prompt", ""))[:MAX_FIELD_LEN]
    reply      = str(payload.get("reply", ""))[:MAX_FIELD_LEN]
    reply_html = str(payload.get("reply_html", ""))[:MAX_HTML_FIELD_LEN]
    url = str(payload.get("url", ""))[:2048]
    captured_at = payload.get("captured_at")

    # Prefer HTML→Markdown for richer formatting; fall back to plain text.
    if reply_html.strip():
        try:
            reply = _html_to_md(reply_html)[:MAX_FIELD_LEN]
            log.info("html_to_md ok chars=%d", len(reply))
        except Exception as exc:
            log.warning("html_to_md failed, using plain text fallback: %s", exc)
            # reply already holds the plain-text value extracted above

    if not captured_at or not reply.strip():
        return jsonify({"ok": False, "error": "captured_at and reply are required"}), 400

    # Basic ISO 8601 sanity check
    if not re.match(r"^\d{4}-\d{2}-\d{2}T[\d:.]+Z?$", str(captured_at)):
        return jsonify({"ok": False, "error": "captured_at must be an ISO 8601 timestamp"}), 400

    note_path = build_note_path(project, conversation)
    log.info("capture project=%r conversation=%r path=%r", project, conversation, note_path)

    existing = obsidian_get(note_path)

    if existing.status_code == 404:
        content = render_new_note(project, conversation, url, captured_at, prompt, reply)
        write = obsidian_put(note_path, content)
        log.info("created note path=%r ok=%s", note_path, write.ok)
        return jsonify({"ok": write.ok, "action": "created", "path": note_path}), (200 if write.ok else 500)

    if not existing.ok:
        log.error("failed to read note path=%r status=%s", note_path, existing.status_code)
        return jsonify({"ok": False, "error": f"Failed to read note: {existing.status_code}"}), 500

    content = existing.text

    if already_present(content, prompt, reply):
        log.info("skipped duplicate path=%r", note_path)
        return jsonify({"ok": True, "action": "skipped-duplicate", "path": note_path})

    content = update_updated_field(content, captured_at)
    content = content.rstrip() + render_capture_block(captured_at, prompt, reply)

    write = obsidian_put(note_path, content)
    log.info("appended to note path=%r ok=%s", note_path, write.ok)
    return jsonify({"ok": write.ok, "action": "appended", "path": note_path}), (200 if write.ok else 500)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8765, debug=False)
