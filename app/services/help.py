"""Golestan help page: Markdown written by the admin, rendered safely."""

from pathlib import Path

from markdown_it import MarkdownIt

from .charts import HELP_KEY, get_setting

_DEFAULT_PATH = Path(__file__).resolve().parent.parent / "help" / "golestan.md"
MAX_HELP_BYTES = 200 * 1024

# Raw HTML in the Markdown is escaped, so the help text cannot inject markup.
_renderer = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")


def default_help_markdown():
    return _DEFAULT_PATH.read_text(encoding="utf-8")


def current_help_markdown():
    return get_setting(HELP_KEY, "") or default_help_markdown()


def render_markdown(text):
    return _renderer.render(text or "")
