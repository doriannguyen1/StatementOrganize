"""Load and save the user's settings (categories, card names, Ally rules).

Defaults ship in statements/default_settings.json. The user's own copy lives in
settings.json at the project root (git-ignored) and is created the first
time they save from the app.
"""

import copy
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULTS_PATH = Path(__file__).with_name("default_settings.json")
SETTINGS_PATH = ROOT / "settings.json"


def default_settings():
    with open(DEFAULTS_PATH, encoding="utf-8") as f:
        return json.load(f)


def _merge_defaults(data, defaults):
    """Fill in any keys missing from older or hand-edited settings files."""
    merged = copy.deepcopy(data)
    for key, value in defaults.items():
        if key not in merged:
            merged[key] = copy.deepcopy(value)
        elif isinstance(value, dict) and isinstance(merged[key], dict) and key != "cards_by_last4":
            for sub_key, sub_value in value.items():
                merged[key].setdefault(sub_key, copy.deepcopy(sub_value))
    return merged


def load_settings(path=SETTINGS_PATH):
    defaults = default_settings()
    path = Path(path)
    if not path.exists():
        return defaults
    with open(path, encoding="utf-8") as f:
        return _merge_defaults(json.load(f), defaults)


def parse_settings_json(text):
    """Parse settings from an imported JSON string, filling missing keys."""
    data = json.loads(text)
    if not isinstance(data, dict) or "categories" not in data:
        raise ValueError("This file doesn't look like a StatementOrganize settings file.")
    return _merge_defaults(data, default_settings())


def save_settings(settings, path=SETTINGS_PATH):
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
        f.write("\n")
    tmp.replace(path)


def settings_hash(settings):
    return hashlib.sha1(json.dumps(settings, sort_keys=True).encode("utf-8")).hexdigest()[:10]
