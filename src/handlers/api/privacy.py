"""Public GET /privacy and GET /bin-help endpoints.

Serve the privacy statement (src/handlers/api/resources/privacy_statement.md) and the BIN help page
(resources/bin_help.md) as rendered HTML, so customers can open them from a link in Telegram. The page is picked
by the request path from a fixed table: nothing in the request becomes a file path. The Markdown is converted with
the `markdown` library (tables + sane lists) and wrapped in a small styled page.
"""

import base64
import logging
import os
from dataclasses import dataclass
from typing import Any

import markdown

from utils.log_redaction import configure_logging

logger = logging.getLogger()
configure_logging()

_BASE_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "resources")
_STATEMENT_PATH = os.path.join(_BASE_DIR, "privacy_statement.md")
_BIN_HELP_PATH = os.path.join(_BASE_DIR, "bin_help.md")
_LOGO_PATH = os.path.join(_BASE_DIR, "ubbc_logo.jpg")
_CACHE_TTL = 3600  # seconds; the pages change rarely


@dataclass(frozen=True)
class _Page:
    path: str
    title: str
    unavailable: str  # the text of the error page


PRIVACY = "/privacy"
BIN_HELP = "/bin-help"
_PAGES = {
    PRIVACY: _Page(_STATEMENT_PATH, "Privacyverklaring UBBC Bot", "Privacyverklaring is tijdelijk niet beschikbaar."),
    BIN_HELP: _Page(
        _BIN_HELP_PATH, "BIN: automatisch bestellen | UBBC Bot", "De BIN-uitleg is tijdelijk niet beschikbaar."
    ),
}

_PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="nl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{title}</title>
<style>
  body {{ font-family: -apple-system, system-ui, sans-serif; line-height: 1.6;
         max-width: 780px; margin: 2rem auto; padding: 0 1rem; color: #1a1a1a; }}
  h1, h2 {{ line-height: 1.25; }}
  h1 {{ font-size: 1.8rem; }}
  h2 {{ font-size: 1.3rem; margin-top: 2rem; }}
  table {{ border-collapse: collapse; width: 100%; margin: 1rem 0; }}
  th, td {{ border: 1px solid #ccc; padding: 0.4rem 0.6rem; text-align: left;
           vertical-align: top; }}
  th {{ background: #f4f4f4; }}
  code {{ background: #f0f0f0; padding: 0.1rem 0.3rem; border-radius: 3px;
          font-size: 0.9em; }}
  hr {{ border: none; border-top: 1px solid #ddd; margin: 2rem 0; }}
  em {{ color: #555; }}
  .logo {{ position: fixed; top: 1rem; right: 1rem; width: 72px; height: auto;
           border-radius: 8px; }}
  @media (max-width: 900px) {{ .logo {{ position: static; display: block;
           margin: 0 0 1rem auto; }} }}
</style>
</head>
<body>
{logo}
{content}
</body>
</html>
"""


def _safe_open(path: str, mode: str):
    """Open a file only if it resolves to within this handler's directory.

    Defense in depth: the asset paths are fixed constants today, but this guard
    ensures that even a future change introducing a request-derived path cannot
    be used to read arbitrary files (path traversal) outside _BASE_DIR.
    """
    resolved = os.path.realpath(path)
    if resolved != _BASE_DIR and not resolved.startswith(_BASE_DIR + os.sep):
        raise PermissionError(f"Refusing to read path outside the privacy asset directory: {path}")
    return open(resolved, mode, encoding=None if "b" in mode else "utf-8")


def _render(md_text: str) -> str:
    return markdown.markdown(md_text, extensions=["tables", "sane_lists"])


def _logo_img() -> str:
    """Return an <img> tag with the logo inlined as a data URI, or '' if missing."""
    try:
        with _safe_open(_LOGO_PATH, "rb") as f:
            data = base64.b64encode(f.read()).decode("ascii")
        return f'<img class="logo" src="data:image/jpeg;base64,{data}" alt="UBBC logo">'
    except OSError as e:
        logger.error(f"Could not load privacy logo: {e}")
        return ""


# Built once per warm Lambda container and page: the pages do not change during a container's life, so render them
# lazily and reuse the HTML across invocations.
_cached_pages: dict[str, str] = {}


def _get_page(resource: str = PRIVACY) -> str:
    if resource not in _cached_pages:
        page = _PAGES[resource]
        with _safe_open(page.path, "r") as f:
            _cached_pages[resource] = _PAGE_TEMPLATE.format(
                title=page.title, logo=_logo_img(), content=_render(f.read())
            )
    return _cached_pages[resource]


def _error_page(text: str) -> str:
    return f"<!DOCTYPE html><html><body><p>{text}</p></body></html>"


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    # The API Gateway resource of the route (/privacy or /bin-help); without one, the privacy statement
    resource = (event or {}).get("resource") or PRIVACY
    if resource not in _PAGES:
        return {
            "statusCode": 404,
            "headers": {"Content-Type": "text/html; charset=utf-8"},
            "body": _error_page("Niet gevonden."),
        }
    try:
        return {
            "statusCode": 200,
            "headers": {
                "Content-Type": "text/html; charset=utf-8",
                "Cache-Control": f"max-age={_CACHE_TTL}",
            },
            "body": _get_page(resource),
        }
    except Exception as e:
        logger.error(f"Error in page API ({resource}): {e}")
        return {
            "statusCode": 500,
            "headers": {"Content-Type": "text/html; charset=utf-8"},
            "body": _error_page(_PAGES[resource].unavailable),
        }
