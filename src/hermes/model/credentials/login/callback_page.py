"""The page a browser shows after a sign-in redirects to Hermes, as `main` renders it
(`hermes_cli/oauth_callback_page.py`): one self-contained, script-free card in the Hermes Agent /
Nous Research look (light and dark), with headers that keep the redirect's `code` and `state` from
leaking (no referrer, no store, a strict CSP)."""

from __future__ import annotations

import base64
import functools
import html
from importlib import resources

HEADERS: dict[str, str] = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; "
        "style-src 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; "
        "img-src data:; "
        "base-uri 'none'; "
        "form-action 'none'; "
        "frame-ancestors 'none'"
    ),
}

_FONTS_LINK = (
    '<link rel="stylesheet" referrerpolicy="no-referrer" '
    'href="https://fonts.googleapis.com/css2?'
    'family=Mona+Sans:wght@400;500&amp;family=Oswald:wght@400&amp;display=swap">'
)

_STYLESHEET = """\
:root {
  color-scheme: light dark;
  --bg: #fafafa;
  --card: #ffffff;
  --fg: #0b0b24;
  --muted: #565883;
  --accent: #0000f2;
  --border: rgba(11, 11, 36, 0.10);
  --hairline: rgba(11, 11, 36, 0.20);
  --pill-bg: rgba(0, 0, 242, 0.04);
  --top-line: rgba(0, 0, 242, 0.42);
  --shadow: 0 20px 56px rgba(11, 11, 36, 0.08);
  --dot-success: #0f6d4a;
  --dot-canceled: #b45309;
  --dot-error: #c81e1e;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f0f23;
    --card: #161632;
    --fg: #ffffff;
    --muted: #9ea0c7;
    --accent: #8585ff;
    --border: rgba(133, 133, 255, 0.16);
    --hairline: rgba(133, 133, 255, 0.34);
    --pill-bg: rgba(133, 133, 255, 0.08);
    --top-line: rgba(133, 133, 255, 0.48);
    --shadow: 0 24px 64px rgba(0, 0, 0, 0.48);
    --dot-success: #00f279;
    --dot-canceled: #f59e0b;
    --dot-error: #ff5b6e;
  }
}
*, *::before, *::after { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  min-height: 100%;
  background: var(--bg);
  color: var(--fg);
  font-family: "Mona Sans", ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
}
body {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 24px;
}
.card {
  width: 100%;
  max-width: 440px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 28px 30px 22px;
  box-shadow: var(--shadow);
  position: relative;
  overflow: hidden;
  text-align: center;
}
.card::before {
  content: "";
  position: absolute;
  inset: 0 0 auto 0;
  height: 1px;
  background: linear-gradient(90deg, transparent, var(--top-line), transparent);
}
.hero {
  display: flex;
  flex-direction: column;
  align-items: center;
  margin-bottom: 16px;
}
.hero img {
  width: 84px;
  height: 84px;
  object-fit: contain;
  display: block;
  user-select: none;
}
.hero-line {
  width: 120px;
  height: 1px;
  background: linear-gradient(90deg, transparent, var(--hairline), transparent);
}
h1 {
  margin: 0;
  font-family: "Oswald", "DIN Condensed", "Arial Narrow", ui-sans-serif, system-ui, sans-serif;
  font-weight: 400;
  font-size: clamp(28px, 4vw, 32px);
  line-height: 1.15;
  letter-spacing: -0.02em;
  color: var(--accent);
}
p.subtitle {
  margin: 10px auto 0;
  max-width: 340px;
  font-weight: 500;
  font-size: 14px;
  line-height: 1.5;
  color: var(--muted);
  text-wrap: balance;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  margin-top: 16px;
  padding: 5px 12px;
  border-radius: 999px;
  background: var(--pill-bg);
  border: 1px solid var(--border);
  font-size: 12px;
  font-weight: 500;
  color: var(--fg);
}
.dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  flex: none;
}
.status-success .dot { background: var(--dot-success); }
.status-canceled .dot { background: var(--dot-canceled); }
.status-error .dot { background: var(--dot-error); }
.foot {
  margin-top: 20px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  color: var(--muted);
}
.foot .brand {
  font-family: "Oswald", "DIN Condensed", "Arial Narrow", ui-sans-serif, system-ui, sans-serif;
  font-size: 13.5px;
  letter-spacing: 0.02em;
  color: var(--fg);
}
@media (max-width: 420px) {
  .card { padding: 24px 20px 18px; }
}"""


@functools.cache
def _marks() -> tuple[str | None, str | None]:
    """The light and dark brand marks as data URIs (None when the asset is missing)."""
    uris: list[str | None] = []
    for name in ("nous-girl-black.png", "nous-girl-white.png"):
        try:
            raw = resources.files(__package__).joinpath("assets", name).read_bytes()
        except OSError:
            uris.append(None)
        else:
            uris.append(f"data:image/png;base64,{base64.b64encode(raw).decode('ascii')}")
    return uris[0], uris[1]


def _mark() -> str:
    light, dark = _marks()
    if not light and not dark:
        return ""
    source = f'<source media="(prefers-color-scheme: dark)" srcset="{dark}">' if dark else ""
    return (
        '<div class="hero">'
        f'<picture>{source}'
        f'<img src="{light or dark}" alt="Nous Research" width="84" height="84" draggable="false">'
        "</picture>"
        '<span class="hero-line" aria-hidden="true"></span>'
        "</div>"
    )


def render(heading: str, subtitle: str, status: str, pill: str, title: str) -> str:
    """The card; *status* is `success`, `canceled` or `error`."""
    status = status if status in ("success", "canceled", "error") else "error"
    pill_html = (
        '<div class="pill"><span class="dot" aria-hidden="true"></span>'
        f"<span>{html.escape(pill.strip(), quote=True)}</span></div>"
        if pill.strip()
        else ""
    )
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light dark">\n'
        '<meta name="referrer" content="no-referrer">\n'
        f"<title>{html.escape(title, quote=True)}</title>\n"
        f"{_FONTS_LINK}\n"
        f"<style>{_STYLESHEET}</style>\n"
        "</head>\n"
        "<body>\n"
        f'<main class="card status-{status}" role="status" aria-live="polite">\n'
        f"{_mark()}\n"
        f"<h1>{html.escape(heading, quote=True)}</h1>\n"
        f'<p class="subtitle">{html.escape(subtitle, quote=True)}</p>\n'
        f"{pill_html}\n"
        '<footer class="foot">'
        '<span class="brand">Hermes Agent</span>'
        "<span>Nous Research</span>"
        "</footer>\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def provider_page(display_name: str, error: str | None) -> str:
    """After a provider's loopback redirect: received, canceled (`access_denied`) or failed."""
    label = (display_name or "Provider").strip() or "Provider"
    if error == "access_denied":
        return render("Sign-in canceled.", "You can close this tab and try again from Hermes Agent.", "canceled",
                      label, f"{label} sign-in canceled — Hermes Agent")
    if error:
        return render("Sign-in did not complete.", "Return to Hermes Agent for details and try again.", "error",
                      label, f"{label} authorization failed — Hermes Agent")
    return render("Authorization received.",
                  "Return to Hermes Agent to confirm sign-in completed. You can close this tab.", "success",
                  label, f"{label} authorization received — Hermes Agent")
