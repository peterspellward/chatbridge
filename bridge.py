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

OBSIDIAN_API_BASE = os.environ["OBSIDIAN_API_BASE"]   # e.g. https://127.0.0.1:27124
OBSIDIAN_API_KEY = os.environ["OBSIDIAN_API_KEY"]
# Optional vault-relative path to a sentinel note in the vault you expect writes to land in.
# Create e.g. ChatGPT/.chatbridge-vault.md in that vault; /health warns if it is missing.
OBSIDIAN_VAULT_MARKER = os.environ.get("OBSIDIAN_VAULT_MARKER", "").strip()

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

_OBSIDIAN_TIMEOUT = 10

def obsidian_get(path: str):
    url = f"{OBSIDIAN_API_BASE}/vault/{path}"
    return requests.get(url, headers=auth_headers(), verify=False, timeout=_OBSIDIAN_TIMEOUT)

def obsidian_put(path: str, content: str):
    url = f"{OBSIDIAN_API_BASE}/vault/{path}"
    headers = {
        **auth_headers(),
        "Content-Type": "text/markdown"
    }
    return requests.put(url, headers=headers, data=content.encode("utf-8"), verify=False, timeout=_OBSIDIAN_TIMEOUT)

def obsidian_ping():
    return requests.get(OBSIDIAN_API_BASE + "/", headers=auth_headers(), verify=False, timeout=5)

def obsidian_unreachable_error(exc: requests.RequestException) -> tuple[dict, int]:
    log.error("obsidian unreachable at %s: %s", OBSIDIAN_API_BASE, exc)
    return {
        "ok": False,
        "error": "Cannot reach Obsidian Local REST API",
        "detail": str(exc),
        "hint": (
            "Is Obsidian open with the Local REST API plugin enabled? "
            f"Check {OBSIDIAN_API_BASE} responds (curl -k with your API key). "
            "If you recently closed a second vault window, restart Obsidian or "
            "toggle the Local REST API plugin off and on."
        ),
    }, 503

def log_write_result(action: str, note_path: str, resp: requests.Response):
    log.info(
        "%s note path=%r status=%s ok=%s",
        action, note_path, resp.status_code, resp.ok,
    )
    if not resp.ok and resp.text:
        log.error("obsidian response body: %s", resp.text[:500])

@app.get("/health")
def health():
    status = {"ok": True, "obsidian": None, "vault_marker": None}

    try:
        ping = obsidian_ping()
        status["obsidian"] = {
            "reachable": ping.ok,
            "status_code": ping.status_code,
        }
        if not ping.ok:
            status["ok"] = False
    except requests.RequestException as exc:
        status["ok"] = False
        status["obsidian"] = {"reachable": False, "error": str(exc)}

    if OBSIDIAN_VAULT_MARKER:
        try:
            marker = obsidian_get(OBSIDIAN_VAULT_MARKER)
            found = marker.status_code == 200
            status["vault_marker"] = {
                "path": OBSIDIAN_VAULT_MARKER,
                "found": found,
            }
            if not found:
                status["ok"] = False
                status["vault_marker"]["hint"] = (
                    "Marker missing in the vault currently bound to the REST API. "
                    "You may have the wrong Obsidian vault open, or multiple vaults "
                    "competing for the same port."
                )
        except requests.RequestException as exc:
            status["ok"] = False
            status["vault_marker"] = {"path": OBSIDIAN_VAULT_MARKER, "error": str(exc)}

    return jsonify(status), (200 if status["ok"] else 503)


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

    try:
        existing = obsidian_get(note_path)
    except requests.RequestException as exc:
        body, code = obsidian_unreachable_error(exc)
        return jsonify(body), code

    if existing.status_code == 404:
        content = render_new_note(project, conversation, url, captured_at, prompt, reply)
        try:
            write = obsidian_put(note_path, content)
        except requests.RequestException as exc:
            body, code = obsidian_unreachable_error(exc)
            return jsonify(body), code
        log_write_result("created", note_path, write)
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

    try:
        write = obsidian_put(note_path, content)
    except requests.RequestException as exc:
        body, code = obsidian_unreachable_error(exc)
        return jsonify(body), code
    log_write_result("appended", note_path, write)
    return jsonify({"ok": write.ok, "action": "appended", "path": note_path}), (200 if write.ok else 500)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8765, debug=False)
