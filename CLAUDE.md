# Shopping app

Suggests what a household needs from Sainsbury's, Riverford and BuyWholeFoodsOnline, and records what was ordered. It will run as a Home Assistant add-on on a Home Assistant Green. Nothing has been built yet.

## Read first

1. `docs/1-intent.md`: purpose, first version and decisions made
2. `docs/2-requirements.md`: 83 numbered requirements, and the stage each belongs to
3. `docs/3-testing.md`: user flows, a test for each requirement, and what each stage needs to pass
4. `docs/4-technical-design.md`: database, prediction rules, API and connector

The documents are the specification. If one is wrong or unclear, ask Miles, then update it with the code.

## What to build

Build **stage 1, the order cycle**, and nothing from later stages. That is the add-on (database, rules and API) and Claude's connector.

- The 21 requests needed are listed under "Requests needed for the first version" in the technical design.
- Stage 1 has no Home Assistant integration, cards, waiting list, receipt uploads or daily run.

## Rules

- Suggestions use fixed rules, with no AI in the add-on.
- Claude reaches the app only through its API. The connector holds no logic.
- Never place an order, or change a shop basket or account, while building or testing.
- Never store shop passwords, card details or home addresses. Keep API keys out of the repo.
- Keep this repo private: `data/` holds real purchase history and order numbers.
- Ask rather than guess when a decision isn't covered.

## Data

`data/grocery-usuals-and-orders.xlsx` is the source for the import. Many cells are formulas, so read it with calculated values (`data_only=True` in openpyxl). Don't re-save it that way.

| Sheet | Use |
| --- | --- |
| Items | 216 items, whether each is a usual, and its shop |
| Products | 332 products, each with its item and pack size. Match order lines on "Name or code in the order". |
| Usuals | "How often" gives starting frequencies, "Usual amount" is in packs |
| All orders | 32 orders with totals. Anything not labelled Home is a one-off. |
| Sainsbury's, Riverford and BWFO orders | 555 order lines |
| Bulk order | An earlier hand-made estimate. Don't import it. |

- Every order's lines add up to its total. Keep that check in the import (HIST-5).
- All of this has been loaded into the schema in a trial run, with no lines lost.
- Pack amounts are in g, kg, ml, litre or each. The database uses g, ml and each.
- 20 older BuyWholeFoodsOnline products have no pack size. Leave it empty.
- Lines priced £0 were free gifts.
- For BuyWholeFoodsOnline, "Name or code in the order" is the shop's code. For Sainsbury's and Riverford it is the product name, so leave their code empty.

## Questions for Miles

Settle these before the part they affect.

1. **Starting frequencies:** how many days are "Monthly", "Every few months" and "Now and then"? Should "Now and then" items be suggested at all?
2. **Never ordered online:** 27 usuals have no past regular order, and many have no product. Should they be suggested in the first order?
3. **Amounts:** 17 usuals have no usual amount, and 5 have text such as "2 x 2L". Is one pack a fair default?
4. **Undecided:** 19 items are marked "Not sure" on the Items sheet. Tahini and popping corn have no estimate.
5. **Creme fraiche** is sold in both g and ml. Which unit should it use?
6. **Shops:** what are each shop's minimum spend and deadline for changes?
7. **Home PC:** which operating system does the connector need to run on?
