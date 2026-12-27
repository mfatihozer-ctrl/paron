"""Türkçe-öncelikli gettext yerelleştirme yardımcısı."""

from __future__ import annotations

import gettext
import os
from pathlib import Path

DOMAIN = "paron"

_DEFAULT_LOCALE_DIRS: tuple[Path, ...] = (
    Path(__file__).resolve().parent.parent.parent / "data" / "locale",
    Path("/usr/share/locale"),
)

_translator: gettext.NullTranslations = gettext.NullTranslations()
_active_language: str = "tr"


def _resolve_locale_dir(locale_dir: Path | None) -> Path | None:
    if locale_dir is not None:
        return locale_dir
    for candidate in _DEFAULT_LOCALE_DIRS:
        if candidate.is_dir():
            return candidate
    return None


def _detect_system_language() -> str:
    for env_key in ("PARON_LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            lang = raw.split(":")[0].split(".")[0].split("_")[0].lower()
            if lang in ("tr", "en"):
                return lang
    return "tr"


def setup_i18n(
    language: str | None = None,
    locale_dir: Path | None = None,
) -> gettext.NullTranslations:
    """`paron` domain'i için gettext çeviricisini yapılandırır.

    Kaynak metinler Türkçe olduğu için `tr` dilinde veya uygun `.mo` dosyası
    bulunmadığında kaynak metni doğrudan döndüren `NullTranslations` / fallback
    kullanılır.
    """
    global _translator, _active_language

    target_lang = (language or _detect_system_language()).strip().lower()
    if not target_lang:
        target_lang = "tr"
    _active_language = target_lang

    resolved_dir = _resolve_locale_dir(locale_dir)
    if target_lang == "tr" or resolved_dir is None:
        _translator = gettext.NullTranslations()
        return _translator

    _translator = gettext.translation(
        domain=DOMAIN,
        localedir=str(resolved_dir),
        languages=[target_lang],
        fallback=True,
    )
    return _translator


def get_active_language() -> str:
    """Etkin yerelleştirme dil kodunu döndürür."""
    return _active_language


def _(text: str) -> str:
    """Verilen metni etkin çevirici üzerinden yerelleştirir."""
    return _translator.gettext(text)


__all__ = ["DOMAIN", "setup_i18n", "get_active_language", "_"]
