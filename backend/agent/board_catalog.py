from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# What the React app posts. It has to match, or the page draws a notice in the surface's place:
# `pnpm --dir react catalog` records it again after `react/src/assistant/boardCatalog.ts` changes.
BOARD_CATALOG: dict[str, Any] = json.loads(
    Path(__file__).with_name("board_catalog.json").read_text()
)
