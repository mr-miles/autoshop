"""Run the API: python -m autoshop (reads AUTOSHOP_DB, AUTOSHOP_CLAUDE_KEY, AUTOSHOP_PORT)."""

import os

import uvicorn

from .api import create_app

if __name__ == "__main__":
    app = create_app(os.environ.get("AUTOSHOP_DB", "/data/autoshop.db"))
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("AUTOSHOP_PORT", "8100")))  # noqa: S104
