"""Writes the OpenAPI document to docs/api/openapi.fastapi.json (no database needed).

    cd apps/api && .venv/Scripts/python scripts/export_openapi.py

Run it after changing routes or response models: tests/test_openapi.py fails while the committed
file differs from what the code generates.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cofoundry_api.config import REPO_ROOT  # noqa: E402
from cofoundry_api.core.logs import configure_logging  # noqa: E402
from cofoundry_api.main import build_openapi_document  # noqa: E402

OUTPUT = REPO_ROOT / "docs" / "api" / "openapi.fastapi.json"


def render(doc: dict) -> str:
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    configure_logging("silent")  # module start-up warnings are not part of the export
    doc = asyncio.run(build_openapi_document())
    OUTPUT.write_text(render(doc), "utf-8", newline="\n")
    print(f"wrote {OUTPUT} ({len(doc['paths'])} paths)")


if __name__ == "__main__":
    main()
