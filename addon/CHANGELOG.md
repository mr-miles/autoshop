# Changelog

## 0.1.9
- Add correct_purchase_lines (PATCH /purchases/{id}/lines): fix the quantity or pack size (unit_size, pack_unit, units_per_pack) on lines of any saved purchase, placed or final, whether it came from an order session or from record_purchase. Prices and totals are not changed. Amounts are worked out again and the items' frequencies are recalculated. reopen_order still only applies to orders made through a session.

## 0.1.8
- Fix: a line with no pack was silently given its product's old imported size, often 1, so 12 eggs were saved as 1 egg and 1 kg as 1 g, and due dates came out wrong. The product's size is no longer used: a line must state its own pack (or start from how it was last bought) before it can be approved.
- Approval is refused with amount_check when a line buys under half or over twice its needed_amount. Fix the pack, or send confirm_amounts=true if it is right.
- To correct an order already saved with wrong sizes: reopen_order, set the right unit_size, pack_unit and units_per_pack on every line with edit_lines, approve and submit again. That rewrites the order's lines and recalculates the frequencies.

## 0.1.7
- Order lines state a need first (needed_amount, in the item's base unit: 12 cans) and the pack is recorded on the line when the order is made: quantity (packs), unit_size, pack_unit (g, kg, ml, cl, l, each) and units_per_pack. Two 6-packs of 330 ml cans is quantity 2, 330 ml, 6 per pack. Pack sizes are not kept on products.
- Order lines show the pack, the total amount, how many packs meet the need, and a short_of_need warning. A line starts from the pack its product was last bought as. Approval needs every line to have a pack (pack_missing). A pack of the wrong kind of unit is refused (unit_mismatch). Purchase lines keep the pack as bought.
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
