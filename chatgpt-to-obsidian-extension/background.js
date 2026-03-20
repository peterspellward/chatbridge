const BRIDGE_URL = "http://127.0.0.1:8765/capture";
const MAX_TEXT_LEN = 200_000; // characters — matches bridge-side limit
const MAX_HTML_LEN  = 800_000; // raw HTML can be ~4× larger than plain text

chrome.action.onClicked.addListener(async (tab) => {
  if (!tab.id) return;

  // Only run on ChatGPT pages.
  if (!tab.url?.startsWith("https://chatgpt.com/")) {
    await setBadge("✕", "#e74c3c");
    console.warn("ChatBridge: not a ChatGPT tab, skipping.");
    return;
  }

  try {
    const results = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: extractConversationData,
      args: [MAX_TEXT_LEN, MAX_HTML_LEN],
    });

    const payload = results?.[0]?.result;
    if (!payload) {
      await setBadge("✕", "#e74c3c");
      console.error("ChatBridge: no payload extracted from page.");
      return;
    }

    const response = await fetch(BRIDGE_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    const body = await response.json();
    console.log("ChatBridge response:", body);

    if (body.ok) {
      const label = body.action === "skipped-duplicate" ? "=" : "✓";
      await setBadge(label, "#27ae60");
    } else {
      await setBadge("✕", "#e74c3c");
    }
  } catch (err) {
    await setBadge("✕", "#e74c3c");
    console.error("ChatBridge error:", err);
  }
});

/**
 * Show a short badge on the extension icon, then clear it after 3 seconds.
 * @param {string} text
 * @param {string} color  hex background colour
 */
async function setBadge(text, color) {
  await chrome.action.setBadgeText({ text });
  await chrome.action.setBadgeBackgroundColor({ color });
  setTimeout(() => chrome.action.setBadgeText({ text: "" }), 3000);
}

/**
 * Injected into the ChatGPT page. Returns the latest prompt/reply and
 * conversation metadata, with field lengths capped at maxLen characters.
 * @param {number} maxLen      plain-text character cap
 * @param {number} maxHtmlLen  raw HTML character cap
 */
function extractConversationData(maxLen, maxHtmlLen) {
  const truncate     = (s) => (s.length > maxLen     ? s.slice(0, maxLen)     : s);
  const truncateHtml = (s) => (s.length > maxHtmlLen ? s.slice(0, maxHtmlLen) : s);

  const userMessages = [
    ...document.querySelectorAll('[data-message-author-role="user"]'),
  ];
  const assistantMessages = [
    ...document.querySelectorAll('[data-message-author-role="assistant"]'),
  ];

  const latestUser = userMessages.length
    ? truncate(userMessages[userMessages.length - 1].innerText.trim())
    : "";

  const lastAssistantEl = assistantMessages.length
    ? assistantMessages[assistantMessages.length - 1]
    : null;

  const latestAssistant    = lastAssistantEl ? truncate(lastAssistantEl.innerText.trim()) : "";
  const latestAssistantHtml = lastAssistantEl ? truncateHtml(lastAssistantEl.innerHTML)   : "";

  const activeConversationEl = document.querySelector(
    'a[data-sidebar-item="true"][data-active]'
  );

  let conversation = "Untitled Conversation";
  let project = "General";

  if (activeConversationEl) {
    const visibleTitle = activeConversationEl.querySelector("span")?.innerText?.trim();
    if (visibleTitle) {
      conversation = visibleTitle;
    }

    const ariaLabel = activeConversationEl.getAttribute("aria-label") || "";
    const match = ariaLabel.match(/chat in project (.+)$/i);
    if (match?.[1]) {
      project = match[1].trim();
    }
  }

  return {
    project,
    conversation,
    prompt: latestUser,
    reply: latestAssistant,
    reply_html: latestAssistantHtml,
    url: window.location.href,
    captured_at: new Date().toISOString(),
  };
}
