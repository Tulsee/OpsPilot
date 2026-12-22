"""Writes the API description that the dashboard's types are generated from."""

import json
from pathlib import Path

from opspilot.api.app import create_app
from opspilot.settings import Settings

if __name__ == "__main__":
    doc = create_app(Settings(_env_file=None)).openapi()  # type: ignore[call-arg]
    target = Path("frontend/openapi.json")
    target.write_text(json.dumps(doc, indent=1), encoding="utf-8", newline="\n")
    print(target)
