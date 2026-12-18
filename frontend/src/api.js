// The FastAPI origin. CORS (api/main.py) is what makes calling it directly
// from the Vite dev server's different origin (:5173) work.
// Trailing slash stripped -- a VITE_API_BASE set with one would otherwise
// double up with the leading slash below (`.../` + `/api/chat`), which
// FastAPI treats as a 404, not a redirect.
const API_BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/+$/, "");

// Native EventSource only supports GET with no custom body, which doesn't
// fit sending {session_id, question, provider} together. So this reads the
// streamed POST response by hand and parses the same "data: ...\n\n" SSE
// framing itself -- the standard pattern once EventSource doesn't fit.
export async function streamChat(sessionId, question, provider, onEvent) {
  const res = await fetch(`${API_BASE}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId, question, provider }),
  });
  if (!res.ok || !res.body) {
    throw new Error(`chat request failed: ${res.status}`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let idx;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      const rawEvent = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      const line = rawEvent.replace(/^data: /, "");
      if (line) onEvent(JSON.parse(line));
    }
  }
}

export async function resetSession(sessionId) {
  await fetch(`${API_BASE}/api/chat/${sessionId}`, { method: "DELETE" });
}
