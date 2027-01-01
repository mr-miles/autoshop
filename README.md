# Autoshop

Suggests what a household needs from Sainsbury's, Riverford and BuyWholeFoodsOnline and records
what was ordered. Start with `CLAUDE.md` and `docs/`. This repo is stage 1, the order cycle.

```
uv sync --extra connector          # install
uv run pytest                      # tests
uv run ruff check . && uv run ruff format --check .
AUTOSHOP_DB=./autoshop.db AUTOSHOP_CLAUDE_KEY=<32+ chars> uv run python -m autoshop
```

- `addon/autoshop/` the service: `schema.sql`, `predictor.py` (pure rules), `suggestions.py`,
  `sessions.py`, `purchases.py`, `catalog.py`, `importer.py`, `api.py`.
- `connector/server.py` Claude's MCP connector. Set `AUTOSHOP_URL` and `AUTOSHOP_KEY`.
- The household workbook lives in `data/` (gitignored). Load it with the `import_history` tool or
  `uv run python -m autoshop.importer data/grocery-usuals-and-orders.xlsx autoshop.db`.
