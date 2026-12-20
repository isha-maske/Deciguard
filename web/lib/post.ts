/**
 * POST to the API with the CSRF token attached.
 *
 * The server guards every unsafe request under `/api/web/` with a
 * double-submit check: a `csrf_token` cookie must match an `X-CSRF-Token`
 * header. The cookie is deliberately not HttpOnly so the browser can read it
 * back — which only works if something actually reads it back, and nothing in
 * the decision screens did. Every Sign, Review and Link button would have
 * returned 403 `csrf_token_missing` on the first click.
 *
 * One helper rather than the header inlined at each call site, so the next
 * button that posts cannot forget.
 */

export interface PostResult {
  ok: boolean;
  status: number;
  message: string;
  data: unknown;
}

function csrfToken(): string | null {
  const match = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : null;
}

export async function apiPost(path: string, body?: unknown): Promise<PostResult> {
  const token = csrfToken();
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers["X-CSRF-Token"] = token;

  const res = await fetch(path, {
    method: "POST",
    headers,
    credentials: "same-origin",
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  let data: unknown = null;
  try {
    data = await res.json();
  } catch {
    /* empty or non-JSON body is fine */
  }

  if (res.ok) return { ok: true, status: res.status, message: "", data };

  // Surface the server's own refusal. The interesting failures here are
  // governance ones — "your role lacks team.sign_decision", "that candidate
  // has expired" — and flattening them to "something went wrong" teaches the
  // user the app is flaky rather than that they lack an authority.
  let message = `Request failed (${res.status})`;
  const d = data as { detail?: unknown; error?: unknown } | null;
  const detail = d?.detail;
  if (typeof detail === "string") message = detail;
  else if (detail && typeof detail === "object" && "message" in detail) {
    message = String((detail as { message: unknown }).message);
  } else if (typeof d?.error === "string") {
    message =
      d.error === "csrf_token_missing"
        ? "Missing CSRF token — reload the page and try again."
        : d.error;
  }
  return { ok: false, status: res.status, message, data };
}
