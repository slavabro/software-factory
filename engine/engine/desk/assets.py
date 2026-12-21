"""The one stylesheet and the one script the Desk serves, and its preview too (desk/preview.py): what a look shows is
what the Desk draws."""

from __future__ import annotations

from engine.desk import backlog_pages, pages
from engine.factory import ui

STYLE: str = pages.STYLE + backlog_pages.STYLE
SCRIPT: str = str(ui.JS) + pages.SCRIPT + backlog_pages.SCRIPT
