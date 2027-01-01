# Changelog

## 0.1.7
- Product pack sizes: add_product takes unit_size, pack_unit (g, kg, ml, cl, l, each) and units_per_pack, and works out base_amount. A 6-pack of 330 ml cans is 330 ml x 6. Linking a product measured in a different kind of unit to an item is refused (unit_mismatch).
- Purchase lines record units_per_pack (6 for a 6-pack) beside quantity (packs), so two 6-packs is quantity 2, units_per_pack 6, base_amount 3,960 ml. Order lines show units_per_pack and the pack size.
- Database upgrade to schema version 2 (a copy is kept as autoshop.db.before-v1). It also deletes order 32, which the first import recorded as placed though it was dated in the future, and recalculates the frequencies that had counted it.
- The history import no longer records orders dated in the future as placed: it lists them as orders_not_yet_delivered and leaves them out.

## 0.1.6
- link_product no longer fails with 422 when is_default is left out: the body is optional.

## 0.1.5
- Add edit_lines (PATCH /sessions/{id}/lines): change and add many lines in one call, all or none, with the order returned once.

## 0.1.4
- Add reopen_order (POST /purchases/{id}/reopen): change a submitted order until its prices are finalised. Edit the lines, approve again and submit: the same order is updated, not duplicated.

## 0.1.3
- /api/v1/openapi.json needs no key, like /health, so the connector needs only one key setting.

## 0.1.2
- Serve the API description at /api/v1/openapi.json (with the key), with a named tool per endpoint, for OpenAPI-to-MCP bridges.
- Add workflow instructions (under 2,000 characters) that bridges pass to Claude: the order steps, when to ask, and that only a person approves.

## 0.1.1
- Publish the image under the bare version tag, which Home Assistant needs to pull it.

## 0.1.0
- Stage 1: the order cycle. Database, rules, API and Claude's connector.
