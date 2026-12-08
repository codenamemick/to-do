"""User-editable Qwen preferences stored in the Wiki."""

from pathlib import Path

from flask import current_app

from wiki import WikiError, read_file, save_bytes, wiki_path


PREFERENCES_PATH = "System/Qwen preferences.md"
PREFERENCES_DEFAULT = Path(__file__).with_name("qwen_preferences.md")


def initialize_qwen_preferences():
    try:
        target, _ = wiki_path(PREFERENCES_PATH)
        if not target.exists():
            save_bytes(PREFERENCES_PATH, PREFERENCES_DEFAULT.read_bytes())
    except WikiError as error:
        if error.status != 409:
            current_app.logger.warning("Could not initialize Qwen preferences: %s", error)
    except OSError:
        current_app.logger.warning("Could not initialize Qwen preferences in the Wiki.", exc_info=True)


def load_qwen_preferences():
    try:
        document = read_file(PREFERENCES_PATH)
        if document["editable"]:
            return document["content"].strip()
    except WikiError as error:
        if error.status != 404:
            current_app.logger.warning("Could not read Qwen preferences: %s", error)
    except OSError:
        current_app.logger.warning("Could not read Qwen preferences in the Wiki.", exc_info=True)
    return ""
