# Changelog

## 0.1.15
- A receipt whose shop, date and total match an earlier purchase now carries a `possible_duplicate` warning (naming that purchase), in get_receipts and in the session started from it. It is a warning only, because two real shops can match. It appears once all three details are known, so after save_receipt_details.

## 0.1.14
- Receipts. A person uploads, replaces and deletes receipt pages (JPEG, PNG or PDF; integration key only): `POST /api/v1/receipts` (the file as the body, with its Content-Type; optional `shop_id`, `total_p`, `receipt_date`), `POST /receipts/{id}/pages`, `PUT /receipts/{id}/pages/{n}`, `DELETE /receipts/{id}`. A page already uploaded is refused (`duplicate_receipt`). Files are kept in /data/receipts.
- Claude gets three tools: `get_receipts` (the waiting queue), `get_receipt_page` (a page as base64 with its mime_type, which a bridge set to save media writes to a file for Claude to open) and `save_receipt_details` (shop_id, total_p, receipt_date, as read from the pages).
- A receipt is fixed once attached: it cannot be changed, replaced or deleted (`receipt_attached`), and while a session is open on it, it cannot be deleted (`receipt_in_use`).
- `finalise_order` now needs a `receipt_id` from the queue, which it attaches. The receipt's shop and total must match (`receipt_shop_mismatch`, `receipt_total_mismatch`, unless `accept_difference=true`).
- `start_order` takes `receipt_id` in place of a shop: an empty session for shopping done in person. `submit_order` on it saves a **final** purchase with the receipt attached, takes the date from the receipt if `bought_on` is left out, needs no order number, and must equal the receipt's total. Pending suggestions for the items bought are closed as bought elsewhere. It does not block an online session for the same shop.
- A `bought_on` that is not a date is refused with `invalid_date` (400) instead of an error 500.
- Schema version 7. The add-on keeps receipts in /data/receipts (set AUTOSHOP_RECEIPTS to change).

## 0.1.13
- The approval step is removed (record_approval and POST /sessions/{id}/approve). Claude fills the basket in the person's own browser, so the app could never stop an order, and it had to trust Claude that a person agreed. submit_order now does the checking instead: every line must have its price (price_missing) and pack (pack_missing), the amounts must be close to what was needed (amount_check, unless confirm_amounts=true) and the total must match (total_mismatch). The time of submission is recorded. A session left in the approved state is reopened by the upgrade (schema version 6). The instructions still tell Claude to get the person's agreement in the chat first.

## 0.1.12
- Short replies for long orders. get_order, add_line, set_line and edit_lines take `?detail=summary`, which returns only the totals, warnings, line count and the ids of lines still without a price or pack, instead of every line. get_order also takes `?only=needs_price` or `?only=needs_pack` to return just those lines.

## 0.1.11
- One-off database upgrade (schema version 5): deletes order 32, the copy that was saved without an order session (receipt-sourced and final, or already set back to placed), so that it can be made again properly through start_order and submit_order. It is deleted only if it has no session. Frequencies that had counted it are recalculated, and the items become due for suggestion again. The copy kept before the upgrade (autoshop.db.before-v4) still holds it.
- record_purchase can no longer be used by Claude: POST /api/v1/purchases needs the optional integration_key (a person's key), which opens nothing else, and it is no longer a tool. Without an integration_key nobody can use it. Online orders go through start_order and submit_order.
- Items now show `paused` and `overdue` (past due and not paused), so a paused item no longer looks overdue.

## 0.1.10
- One-off database upgrade (schema version 4): order 32, recorded again with record_purchase, was saved as final, so a missing item or changed price could not be recorded. It is set back to a placed order (its lines and pack sizes are untouched), so finalise_order and reopen_order work on it. Only applies to a receipt-sourced, final order with id 32.

## 0.1.9
- One-off database upgrade (schema version 3): deletes order 32, which was saved with record_purchase and no pack sizes, so that it can be recorded again correctly. It is deleted only if it is a receipt-sourced, final order with id 32. Frequencies that had counted it are recalculated. The copy kept before the upgrade (autoshop.db.before-v2) still holds it.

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
