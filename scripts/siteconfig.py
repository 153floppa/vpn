import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent if HERE.name == "scripts" else HERE
PROFILES = ROOT / "profiles"
CONFIG = ROOT / "config"


def settings():
    return json.loads((ROOT / "local.json").read_text())


def render(data, values):
    for key, value in values.items():
        data = data.replace(("{{" + key + "}}").encode(), value.encode())
    if b"{{" in data:
        raise ValueError("Missing local setting")
    return data
