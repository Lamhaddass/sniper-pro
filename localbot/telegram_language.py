"""Localized Telegram templates shared by the signal and reporting paths."""
import json
from pathlib import Path

from .ui_preferences import LANGUAGES

DEFAULT_LANGUAGE = 'ar'
_TEMPLATES = json.loads((Path(__file__).parent / 'assets' / 'telegram-locales.json').read_text(encoding='utf-8'))


def telegram_language(language):
    return language if language in LANGUAGES else DEFAULT_LANGUAGE


def telegram_words(language=DEFAULT_LANGUAGE):
    return _TEMPLATES[telegram_language(language)]
