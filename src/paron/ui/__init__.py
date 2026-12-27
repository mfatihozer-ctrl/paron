"""Paron GTK 4 / Libadwaita 1.7 arayüz paketi."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from paron.ui.app import ParonApplication

__all__ = ["ParonApplication"]


def __getattr__(name: str) -> Any:
    if name == "ParonApplication":
        from paron.ui.app import ParonApplication

        return ParonApplication
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
