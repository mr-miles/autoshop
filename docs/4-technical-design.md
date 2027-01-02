# 4. Shopping app: technical design

Dec 31, 2026 · @Miles

The shopping app has two parts on the Home Assistant Green. The **add-on** holds the data, the rules and the API. A thin **integration** puts cards on Home Assistant dashboards and passes everything to that API. This design meets the [requirements](2-requirements.md), and nothing has been built yet.

Home Assistant now calls add-ons “apps”. This document says “add-on”, and uses “app” for the two parts together.

## Components

This is the full design. The first version has only the add-on on the Green, its API, Claude’s connector and Chrome. The integration and cards come in stage 3.

![Components and connections](images/components.png)

| Component | Where it runs | Job |
| --- | --- | --- |
| Dashboard cards | Any browser or the Home Assistant phone app | What people see and use. They talk only to the integration. |
| Shopping integration | Inside Home Assistant | Provides the cards, adds the signed-in person to each request, and passes it to the API. Holds no data and no rules. |
| API | Add-on | The only way in, for the integration and for Claude |
| Services and rules | Add-on | All the logic |
| Database and images | Add-on | SQLite database and receipt files, in the add-on’s `/data` folder |
| Shopping connector | Home PC | Gives Claude one tool for each API call. Contains no logic and stores only the address and Claude’s key. |
| Chrome | Home PC | Where Claude fills baskets, using the household’s own shop sign-ins |

### Proposed technology

- **Add-on:** Python with FastAPI, in one container for `aarch64`, the Green’s processor type.
- **Database:** SQLite, which needs no separate server.
- **Integration:** a custom integration in Python, as all Home Assistant integrations are.
- **Cards:** four small JavaScript cards that come with the integration, so nobody adds them by hand.
- **Connector:** a small Python program that uses the Model Context Protocol, installed in the Claude desktop app.

### How an order runs

1. A person asks Claude for an order from one shop.
2. Claude starts a session through the connector. The app returns that shop’s list, plus everything on the waiting list with possible products from the shop.
3. For each waiting item, Claude suggests a product. The person accepts it, picks another, or leaves the item waiting for a different shop.
4. Each accepted product joins the order and is linked to the waiting item.
5. Claude fills the shop’s basket in Chrome, and records quantities and prices.
6. The person agrees to the items and total in the chat.
7. The order is placed at the shop, and Claude submits the session with the shop’s order number.
8. The app saves the purchase, closes the linked waiting items and recalculates frequencies.
9. After delivery, someone uploads the final receipt, or Claude reads the shop’s order page. Claude then records the final prices.

## Database

The database has 21 tables, and the 12 main ones are drawn below. The schema has been run in SQLite, and it refused the invalid records tried, such as two defaults for one item at the same shop.

![Main tables and how they relate](images/database.png)

### Conventions

- Money is stored in whole pence, in columns ending `_p`.
- Times are stored as ISO 8601 text in UTC. Dates have no time.
- Records are closed, not deleted, so past predictions can always be explained.
- `change_log` holds every change with its values before and after. It is the source for edit counts and undo.

### Recognising products

Each product has its own ID in the database, and order lines point to that. To recognise a product seen at a shop, the app checks in this order:

1. **The shop’s code matches.** It is the same product. If the name has changed, the new name is saved.
2. **The name matches a product with no code.** It is the same product, and the code is saved to it if there is one.
3. **Neither matches.** It is a new product, and Claude asks which item it belongs to.

Claude sends the shop’s code whenever the shop shows one. Imported BuyWholeFoodsOnline products already have codes. Sainsbury’s and Riverford products were imported by name, and get a code the first time Claude finds one.

### Schema

```sql
-- People and shops
CREATE TABLE person (
  id INTEGER PRIMARY KEY,
  ha_user_id TEXT UNIQUE,              -- NULL for people unknown to Home Assistant
  name TEXT NOT NULL
);
CREATE TABLE shop (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL CHECK (kind IN ('online','in_person')),
  min_spend_p INTEGER,                 -- pence
  amend_rule TEXT,                     -- shown to people, e.g. '11pm the day before'
  lookahead_days INTEGER,              -- NULL = use the usual gap between orders
  history_from TEXT                    -- ignore earlier purchases in frequencies; NULL = use all
);

-- What the household needs, and what shops sell
CREATE TABLE item (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  category TEXT,
  base_unit TEXT NOT NULL CHECK (base_unit IN ('each','g','ml')),
  preferred_shop_id INTEGER REFERENCES shop(id),
  is_usual INTEGER NOT NULL DEFAULT 1 CHECK (is_usual IN (0,1)),
  version INTEGER NOT NULL DEFAULT 1   -- goes up by one with each change
);
CREATE TABLE item_cover (              -- a veg box may cover carrots
  item_id INTEGER NOT NULL REFERENCES item(id),
  covered_by_item_id INTEGER NOT NULL REFERENCES item(id),
  PRIMARY KEY (item_id, covered_by_item_id),
  CHECK (item_id <> covered_by_item_id)
);
CREATE TABLE product (
  id INTEGER PRIMARY KEY,
  shop_id INTEGER NOT NULL REFERENCES shop(id),
  shop_code TEXT,
  name TEXT NOT NULL,
  base_amount REAL,                    -- pack size in the item's base unit, if known
  is_active INTEGER NOT NULL DEFAULT 1,
  UNIQUE (id, shop_id)
);
CREATE UNIQUE INDEX one_product_per_code
  ON product(shop_id, shop_code) WHERE shop_code IS NOT NULL;
CREATE UNIQUE INDEX one_product_per_name       -- only when the shop's code is not known
  ON product(shop_id, name) WHERE shop_code IS NULL;
CREATE TABLE item_product (
  item_id INTEGER NOT NULL REFERENCES item(id),
  shop_id INTEGER NOT NULL,
  product_id INTEGER NOT NULL,
  is_default INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0,1)),
  PRIMARY KEY (item_id, product_id),
  FOREIGN KEY (product_id, shop_id) REFERENCES product(id, shop_id)
);
CREATE UNIQUE INDEX one_default_per_shop
  ON item_product(item_id, shop_id) WHERE is_default = 1;
CREATE TABLE wording_rule (            -- 'sausages' means this item, maybe this product
  id INTEGER PRIMARY KEY,
  wording TEXT NOT NULL,               -- lower case, trimmed
  shop_id INTEGER REFERENCES shop(id), -- NULL = any shop
  item_id INTEGER NOT NULL REFERENCES item(id),
  product_id INTEGER REFERENCES product(id)
);
CREATE UNIQUE INDEX one_rule_per_wording
  ON wording_rule(wording, ifnull(shop_id, 0));

-- Prediction
CREATE TABLE frequency (
  id INTEGER PRIMARY KEY,
  item_id INTEGER NOT NULL REFERENCES item(id),
  days_per_unit REAL NOT NULL CHECK (days_per_unit > 0),
  usual_amount REAL NOT NULL,          -- base units bought at a time
  confidence TEXT NOT NULL CHECK (confidence IN ('high','medium','low')),
  source TEXT NOT NULL CHECK (source IN ('rules','claude','person')),
  rule_version TEXT NOT NULL,
  reason TEXT,
  valid_from TEXT NOT NULL,
  valid_to TEXT                        -- NULL = in use now
);
CREATE UNIQUE INDEX one_current_frequency
  ON frequency(item_id) WHERE valid_to IS NULL;
CREATE TABLE suggestion (              -- an entry on a shop's list
  id INTEGER PRIMARY KEY,
  item_id INTEGER NOT NULL REFERENCES item(id),
  shop_id INTEGER NOT NULL REFERENCES shop(id),
  product_id INTEGER NOT NULL,         -- always something the shop sells
  quantity REAL NOT NULL,              -- packs, a first guess
  needed_amount REAL,                  -- what is needed, in the item's base unit
  frequency_id INTEGER NOT NULL REFERENCES frequency(id),
  suggested_at TEXT NOT NULL,
  due_on TEXT NOT NULL,
  inputs_json TEXT NOT NULL,           -- purchases used, so it can be replayed
  outcome TEXT NOT NULL DEFAULT 'pending' CHECK (outcome IN
    ('pending','ordered','ordered_changed','removed','paused','bought_elsewhere')),
  outcome_at TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  FOREIGN KEY (product_id, shop_id) REFERENCES product(id, shop_id)
);
CREATE UNIQUE INDEX one_pending_suggestion_per_item
  ON suggestion(item_id) WHERE outcome = 'pending';

-- Ordering
CREATE TABLE order_session (
  id INTEGER PRIMARY KEY,
  shop_id INTEGER NOT NULL REFERENCES shop(id),
  state TEXT NOT NULL CHECK (state IN ('open','approved','submitted','abandoned')),
  started_by INTEGER REFERENCES person(id),
  started_at TEXT NOT NULL,
  approved_at TEXT,
  approved_total_p INTEGER,
  ended_at TEXT,
  questions_asked INTEGER NOT NULL DEFAULT 0,
  draft_json TEXT NOT NULL,            -- both lists as they were at the start
  amends_purchase_id INTEGER REFERENCES purchase(id), -- set when an order is reopened
  version INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX one_live_session_per_shop
  ON order_session(shop_id) WHERE state IN ('open','approved');

-- The waiting list, and pauses
CREATE TABLE waiting_item (
  id INTEGER PRIMARY KEY,
  wording TEXT NOT NULL,               -- exactly as typed
  amount TEXT,                         -- as typed, e.g. '2 packs'
  note TEXT,
  wanted_shop_id INTEGER REFERENCES shop(id), -- NULL = any shop
  item_id INTEGER REFERENCES item(id), -- NULL until the wording is matched
  added_by INTEGER REFERENCES person(id),
  added_at TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'waiting' CHECK (state IN
    ('waiting','matched','ordered','removed','bought_elsewhere')),
  state_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE pause (
  id INTEGER PRIMARY KEY,
  item_id INTEGER NOT NULL REFERENCES item(id),
  ends TEXT NOT NULL CHECK (ends IN ('next_start','next_order','date')),
  ends_on TEXT,                        -- only when ends = 'date'
  started_by INTEGER REFERENCES person(id),
  started_at TEXT NOT NULL,
  ended_at TEXT,                       -- NULL = still paused
  CHECK ((ends = 'date') = (ends_on IS NOT NULL))
);
CREATE UNIQUE INDEX one_live_pause_per_item
  ON pause(item_id) WHERE ended_at IS NULL;
CREATE TABLE session_line (
  id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL REFERENCES order_session(id),
  suggestion_id INTEGER REFERENCES suggestion(id),     -- from the shop's list
  waiting_item_id INTEGER REFERENCES waiting_item(id), -- from the waiting list
  item_id INTEGER REFERENCES item(id),
  product_id INTEGER REFERENCES product(id),
  quantity REAL NOT NULL DEFAULT 1,    -- packs
  needed_amount REAL,                  -- what is needed, in the item's base unit (12 cans)
  unit_size REAL,                      -- the pack chosen: size of one unit ...
  pack_unit TEXT,                      -- ... in g, kg, ml, cl, l or each ...
  units_per_pack REAL,                 -- ... and units in each pack (6 for a 6-pack)
  price_p INTEGER,                     -- line price shown in the basket
  state TEXT NOT NULL CHECK (state IN
    ('ready','in_basket','unavailable','dropped')),
  was_in_draft INTEGER NOT NULL CHECK (was_in_draft IN (0,1))
);

-- Receipts and purchase history
CREATE TABLE receipt (
  id INTEGER PRIMARY KEY,
  uploaded_by INTEGER REFERENCES person(id),
  uploaded_at TEXT NOT NULL,
  for_purchase_id INTEGER REFERENCES purchase(id), -- set once attached: then it is fixed
  state TEXT NOT NULL CHECK (state IN ('waiting','done')),
  shop_id INTEGER REFERENCES shop(id), -- read from the receipt by Claude, or given at upload
  total_p INTEGER,
  receipt_date TEXT
);
CREATE TABLE receipt_page (
  receipt_id INTEGER NOT NULL REFERENCES receipt(id) ON DELETE CASCADE,
  page_no INTEGER NOT NULL,
  file_name TEXT NOT NULL,
  sha256 TEXT NOT NULL UNIQUE,
  PRIMARY KEY (receipt_id, page_no)
);
CREATE TABLE purchase (
  id INTEGER PRIMARY KEY,
  shop_id INTEGER NOT NULL REFERENCES shop(id),
  source TEXT NOT NULL CHECK (source IN ('order','receipt','import')),
  session_id INTEGER UNIQUE REFERENCES order_session(id),
  receipt_id INTEGER UNIQUE REFERENCES receipt(id),
  shop_order_no TEXT,
  bought_on TEXT NOT NULL,             -- delivery date, or date on the receipt
  is_one_off INTEGER NOT NULL DEFAULT 0 CHECK (is_one_off IN (0,1)),
  label TEXT,                          -- Christmas, Event
  state TEXT NOT NULL CHECK (state IN ('placed','final','cancelled')),
  delivery_p INTEGER NOT NULL DEFAULT 0,
  discount_p INTEGER NOT NULL DEFAULT 0,
  checkout_total_p INTEGER,
  final_total_p INTEGER,
  version INTEGER NOT NULL DEFAULT 1,
  UNIQUE (shop_id, shop_order_no)
);
CREATE TABLE purchase_line (
  id INTEGER PRIMARY KEY,
  purchase_id INTEGER NOT NULL REFERENCES purchase(id),
  item_id INTEGER REFERENCES item(id), -- NULL = not matched to a usual
  product_id INTEGER REFERENCES product(id),
  name_as_sold TEXT NOT NULL,
  quantity REAL NOT NULL,
  base_amount REAL,                    -- total bought in base units, if known
  unit_size REAL,                      -- size of one unit in the pack, in pack_unit
  pack_unit TEXT,                      -- g, kg, ml, cl, l or each
  units_per_pack REAL,                 -- units in each pack (6 for a 6-pack); NULL if not known
  checkout_price_p INTEGER,            -- line price at checkout
  final_price_p INTEGER,               -- line price charged
  result TEXT NOT NULL DEFAULT 'as_ordered' CHECK (result IN
    ('as_ordered','price_changed','substituted','missing','added')),
  replaces_line_id INTEGER REFERENCES purchase_line(id)
);
CREATE INDEX line_by_item ON purchase_line(item_id);
CREATE TABLE missed_item (             -- a usual bought in person soon after an order
  id INTEGER PRIMARY KEY,
  purchase_line_id INTEGER NOT NULL UNIQUE REFERENCES purchase_line(id),
  after_purchase_id INTEGER NOT NULL REFERENCES purchase(id),
  was_suggested INTEGER NOT NULL CHECK (was_suggested IN (0,1)),
  dismissed INTEGER NOT NULL DEFAULT 0
);

-- Every change, for counting edits and for undo
CREATE TABLE change_log (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,
  actor TEXT NOT NULL CHECK (actor IN ('person','rules','claude','unknown')),
  person_id INTEGER REFERENCES person(id),
  phase TEXT NOT NULL CHECK (phase IN ('list','ordering','history','settings')),
  session_id INTEGER REFERENCES order_session(id),
  kind TEXT NOT NULL,                  -- added, removed, amount, product, shop, paused...
  record_type TEXT NOT NULL,
  record_id INTEGER NOT NULL,
  before_json TEXT,
  after_json TEXT,
  undoes_id INTEGER REFERENCES change_log(id)
);

-- Service tables
CREATE TABLE request_key (             -- makes repeated requests safe
  key TEXT PRIMARY KEY,
  body_hash TEXT NOT NULL,
  response_json TEXT NOT NULL,
  at TEXT NOT NULL
);
CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL);
```

## Prediction rules, version 1

Each usual has a figure for how many days one unit lasts. The app multiplies it by the amount last bought to find when the item is next due.

### Calculating a frequency

1. Take the item’s purchases in date order. Leave out one-off orders and missing lines, and combine purchases on the same day.
2. For each gap between purchases, divide the days by the amount bought at its start. This gives days per unit.
3. Give each gap a weight that halves for every year since it ended, so recent habits count more.
4. Take the weighted median: sort the gaps by days per unit, and choose the one where the running weight reaches half the total. One odd gap then has little effect.
5. Next due date = last purchase date + (amount last bought × days per unit).
6. The quantity to suggest is the median of the last three amounts bought, in whole packs of the default product.

Purchases before a shop’s `history_from` date are left out. It is set to the day the app comes into use for Sainsbury’s and Riverford, whose earlier history has gaps filled by shop visits. Until an item has three purchases after that date, its starting frequency comes from the “How often” column of the household’s list.

### Confidence

The spread is the weighted median distance of the gaps from the chosen figure (using the same weights as the frequency), divided by that figure.

| Confidence | Gaps needed | Spread |
| --- | --- | --- |
| High | 5 or more | Up to 0.25 |
| Medium | 3 or more | Up to 0.60 |
| Low | Anything else, or a starting frequency | Any |

### Worked example: raisins

These are real purchases from the imported history, calculated on 31 December 2026.

| From | To | Bought (kg) | Days | Days per kg | Weight |
| --- | --- | --- | --- | --- | --- |
| 16 Dec 2024 | 13 Mar 2025 | 12.5 | 87 | 7.0 | 0.29 |
| 13 Mar 2025 | 13 Aug 2025 | 15 | 153 | 10.2 | 0.38 |
| 13 Aug 2025 | 4 May 2026 | 17.5 | 264 | 15.1 | 0.63 |
| 4 May 2026 | 6 Dec 2026 | 5 | 216 | 43.2 | 0.95 |

The weights total 2.25, and the running total passes half of that at 15.1 days per kg. The 10 kg bought on 6 December 2026 should last 151 days, so raisins are next due on **6 May 2027**. The spread is 0.54, so confidence is medium.

### When an item is suggested

- The app runs the check when an order starts, at 5am each day, and after every purchase.
- When an item is due before the next likely order from its preferred shop, its default product is added to that shop’s list. The next likely date is the last regular order plus the median gap between the last six, or plus the shop’s look-ahead setting if there is one. Once that date has passed, the app shows “due now”.
- With no order history for a shop, the look-ahead is 7 days.
- An item with no product at its preferred shop is not suggested. Claude is told that it needs one.
- A suggestion removed before an order is not made again until after that order. One removed during an order is paused when the order is submitted, until the shop’s next order starts.
- Pausing changes no frequency by itself. The later purchase date does that.
- When a pause ends, the item is checked again straight away.

### Changing the rules

Every suggestion stores its rule version and the purchases it used. A new rule is replayed over past purchases first, predicting each one using only what was known at the time. The report gives the median error in days for both versions.

## Dashboard cards

People use four cards, which can be placed on any Home Assistant dashboard in any arrangement. Everything else, including products, frequencies, history and accuracy, is done with Claude.

![The four cards on a dashboard](images/dashboard-cards.png)

Names, dates and figures in the drawing are examples. On a narrow screen, Home Assistant stacks the cards.

| Card | Shows | People can |
| --- | --- | --- |
| Overview | How many receipts are waiting to be read, which orders have no final receipt, and each shop’s last and next likely order dates | View only |
| Waiting | Everyone’s requests, with who made them, and any shop list that already covers them | Add a request, and edit or remove their own |
| Shop list | One shop’s suggested products with the reason, and its next likely order date. The shop is chosen when the card is added. | View only |
| Receipts | Receipts to be read, and orders that need a final receipt. A receipt disappears once it has been processed. | Add photos or a PDF, for shopping in person or for an online order. Remove any receipt still to be read. |

- The cards follow the dashboard’s own theme, light or dark.
- They update by themselves when anyone, or Claude, makes a change.
- If the add-on is not running, each card says so and accepts no changes.

## API

The API is JSON over HTTP, under `/api/v1` on port 8100. The integration and Claude use the same API, so there is one set of rules for everyone.

### Access

| Caller | How it is identified | What it can do |
| --- | --- | --- |
| Integration | `Authorization: Bearer <integration key>`, plus `X-Person-Id` and `X-Person-Name` for the signed-in person | Only what the four cards need |
| Claude’s connector | `Authorization: Bearer <Claude's key>` | Everything except the add-on’s configuration |

The person headers are ignored on Claude’s key, so Claude cannot act as a person.

### General rules

- Amounts use the item’s base unit. Prices are in pence.
- Lists return up to 100 records and a `next` value for the following page.
- `GET /openapi.json` describes the API, with a named tool and description for each request, so that a generic OpenAPI-to-MCP bridge can serve as Claude's connector. Like `/health` it needs no key and holds no household data.
- Requests that create or submit something accept an `Idempotency-Key` header. Repeating a request with the same key returns the first reply and changes nothing.
- Each record has a `version`. A change must send the version it was based on, and is refused if someone else has changed the record since.
- Every change is written to the change log with its caller.

### Requests needed for the first version

The first version needs 21 requests, all used by Claude. The sections below describe them along with the rest.

| Job | Requests |
| --- | --- |
| Placing an order | `POST /sessions`, `GET /sessions/{id}`, `POST /sessions/{id}/lines`, `PATCH /sessions/{id}/lines/{line_id}`, `POST /sessions/{id}/submit`, `POST /sessions/{id}/abandon` |
| Purchase history | `GET /purchases`, `GET /purchases/{id}`, `POST /purchases`, `POST /purchases/{id}/finalise` |
| Items and products | `GET /items`, `POST /items`, `PATCH /items/{id}`, `GET /items/{id}/products`, `POST /products`, `PUT /items/{id}/products/{product_id}` |
| Frequencies | `POST /items/{id}/frequencies` |
| Setting up | `GET /shops`, `POST /imports/history`, `GET /health` |

Starting a session works out the suggestions for that shop, so the first version has no daily run.

### HA integration

These ten requests are all the integration can use. The last column shows which of them Claude can use too.

| Request | Does | Claude too |
| --- | --- | --- |
| `GET /overview` | Read the to-do counts, orders with no final receipt, and each shop’s last and next likely order dates | Yes |
| `GET /lists` | Read the waiting list and every shop’s list | Yes |
| `POST /waiting` | Add a request in someone’s own words | Yes |
| `PATCH /waiting/{id}` | Edit the wording, amount, note or wanted shop. People can edit only their own. | Yes |
| `DELETE /waiting/{id}` | Remove a request that is no longer wanted. People can remove only their own. | Yes |
| `GET /receipts` | List the receipts still to be used (`?state=done` lists attached ones) | Yes |
| `POST /receipts` | Upload a page (the file as the body, with its Content-Type), with optional `shop_id`, `total_p` and `receipt_date`. `POST /receipts/{id}/pages` adds a page and `PUT /receipts/{id}/pages/{n}` replaces one. | No |
| `DELETE /receipts/{id}` | Remove a receipt and its images, only while it is waiting and has no open session | No |
| `GET /events` | Stay connected and be told when something changes, so the cards can update | No |
| `GET /health` | Check that the add-on is running, and its version. Returns no household data, and needs no key. | Yes |

### Claude integration

Only Claude’s key can use the requests below. They are grouped by the job Claude is doing.

#### Placing an order

| Request | Does |
| --- | --- |
| `POST /sessions` | Start a session for a shop |
| `GET /sessions/{id}` | Read the order lines, waiting items and warnings |
| `GET /sessions/{id}/draft` | Read both lists as they were at the start |
| `POST /sessions/{id}/matches` | Link a waiting item to one or more products, and add them to the order |
| `DELETE /sessions/{id}/matches/{waiting_item_id}` | Undo a match, so the item is waiting again |
| `POST /sessions/{id}/lines` | Add a product that was on neither list |
| `PATCH /sessions/{id}/lines/{line_id}` | Set the product, quantity, price or state |
| `POST /sessions/{id}/submit` | Record the order as placed |
| `POST /sessions/{id}/abandon` | Close without ordering, and return matched items to Waiting |

#### Reading receipts

| Request | Does |
| --- | --- |
| `GET /receipts?state=waiting` | The queue, each with its pages and the shop, total and date read so far |
| `GET /receipts/{id}/pages/{n}` | One page as JSON: base64 `data` and `mime_type`. A bridge set to save media writes it to a file for Claude to open. |
| `PATCH /receipts/{id}` | Save `shop_id`, `total_p` and `receipt_date` as read. Only while waiting. |

Uploading, replacing and deleting need the integration key and are not tools. Once a receipt is attached to a purchase it is fixed: changes are refused with `receipt_attached`, and a receipt with an open session cannot be deleted (`receipt_in_use`).

**Shopping in person.** `POST /sessions` with `receipt_id` (its shop must be saved, or `receipt_unread`) starts an empty session, because the receipt says what was bought. `submit` on it needs no order number, takes `bought_on` from the receipt if left out, and must equal the receipt’s total (`receipt_total_mismatch`). It saves a purchase that is **final**, with the receipt attached, and closes pending suggestions for the items bought as bought elsewhere. It does not block an online session for the same shop.

**Online orders.** `POST /purchases/{id}/finalise` needs a `receipt_id` of a waiting receipt from the same shop (`receipt_shop_mismatch`) whose total matches the final total unless `accept_difference` is true. The receipt is then attached.

#### Purchase history

| Request | Does |
| --- | --- |
| `GET /purchases?shop=1&item=12&state=placed` | Read and filter the history. `placed` lists orders with no final prices. |
| `GET /purchases/{id}` | Read one purchase with its lines |
| `POST /purchases` | Record shopping done without a session. A person only (the integration key); Claude records receipts through a session. |
| `POST /purchases/{id}/reopen` | Start a session to change a submitted order |
| `POST /purchases/{id}/finalise` | Record what arrived and the prices charged |
| `PATCH /purchases/{id}` | Correct a purchase, or mark it as one-off |
| `GET /purchases.csv` | Export, with the same filters |

#### Suggestions and frequencies

| Request | Does |
| --- | --- |
| `PATCH /suggestions/{id}` | Change the quantity, or swap to another product at the same shop |
| `DELETE /suggestions/{id}` | Not wanted this time |
| `POST /items/{id}/pause`, `DELETE /items/{id}/pause` | Stop suggesting an item until the next order or for 2, 4 or 8 weeks, or end that early |
| `GET /items/{id}/frequencies` | Read current and past frequencies |
| `POST /items/{id}/frequencies` | Set a new frequency. A reason is required. |
| `POST /replays`, `GET /replays/{id}` | Test a changed rule on past purchases |

#### Items and products

| Request | Does |
| --- | --- |
| `GET /items`, `GET /items/{id}` | Read items, with next due date and frequency |
| `POST /items`, `PATCH /items/{id}` | Create or change an item |
| `GET /items/{id}/products?shop=1` | Read possible products, default first |
| `POST /products` | Add a product found at a shop, with the shop’s code if it shows one. Returns the existing product if it is already known. |
| `PUT /items/{id}/products/{product_id}` | Link a product, and set it as the default |
| `POST /wording-rules`, `DELETE /wording-rules/{id}` | Remember or forget what a wording means |
| `GET /items/{id}/prices` | Read prices over time |

#### Checking accuracy

| Request | Does |
| --- | --- |
| `GET /measures/orders` | Changes, questions and minutes for each order |
| `GET /measures/items` | Suggestions kept and items missed, by item |
| `GET /suggestions?outcome=removed` | Read past suggestions and what happened to them |
| `POST /missed/{id}/dismiss` | Say that an item was not really missed |
| `GET /changes?session=31` | Read the change log |
| `POST /changes/{id}/undo` | Undo a frequency change |

#### Setting up

| Request | Does |
| --- | --- |
| `GET /shops`, `PATCH /shops/{id}` | Read shops, or change minimum spend, deadline and look-ahead |
| `GET /people` | Read names, to show who approved or asked for something |
| `POST /imports/history`, `POST /imports/todoist` | Import past orders or the old list |

### Example: starting a session

`lines` come from the shop’s own list. `waiting` holds everything on the waiting list, with products this shop sells.

```json
POST /api/v1/sessions
{ "shop_id": 1 }

201 Created
{
  "id": 31,
  "version": 1,
  "state": "open",
  "shop": { "id": 1, "name": "Sainsbury's", "min_spend_p": 2500,
            "amend_rule": "11pm the day before delivery" },
  "basket_total_p": 0,
  "warnings": ["below_minimum"],
  "lines": [
    { "id": 401, "suggestion_id": 210, "product_id": 40,
      "name": "Arla Skyr Natural Icelandic Style Yogurt 1kg",
      "quantity": 1, "last_price_p": 400, "state": "ready",
      "reason": "Usually weekly", "covered_by": null }
  ],
  "waiting": [
    { "id": 88, "wording": "sausages", "amount": null, "added_by": "Sara",
      "wanted_shop_id": null, "already_on_line": null,
      "choices": [
        { "product_id": 12, "name": "Pork Sausages, Taste the Difference x10 667g",
          "is_default": true, "last_price_p": 450, "last_bought": "2025-11-17" },
        { "product_id": 13, "name": "British Pork Cumberland Sausages, Taste the Difference x6 400g",
          "is_default": false, "last_price_p": 300, "last_bought": "2025-11-17" }
      ] },
    { "id": 91, "wording": "something for pudding", "amount": null,
      "added_by": "Miles", "wanted_shop_id": null, "already_on_line": null,
      "choices": [] }
  ]
}
```

If `choices` is empty, Claude searches the shop’s website and adds the chosen product with `POST /products`. `already_on_line` names a line that already covers the item, so it is not ordered twice.

### Example: matching a waiting item

`asked` adds one to the session’s question count. `remember` creates a wording rule.

```json
POST /api/v1/sessions/31/matches
{ "version": 1, "waiting_item_id": 88,
  "products": [ { "product_id": 12, "quantity": 2, "price_p": 900 } ],
  "asked": true, "remember": true }

201 Created
{ "waiting_item": { "id": 88, "state": "matched" }, "line_ids": [402], "version": 2 }
```

### Example: submitting

`total_p` is the lines plus delivery less discounts. Submitting is refused unless every line has a price and a pack, the amounts are close to what was needed (`amount_check`, unless `confirm_amounts` is true) and the total matches.

```json
POST /api/v1/sessions/31/submit
Idempotency-Key: 6f1c2f0e-31
{ "shop_order_no": "1387338059", "bought_on": "2027-01-04",
  "delivery_p": 100, "discount_p": 0, "total_p": 5945 }

201 Created
{ "purchase_id": 57, "lines": 12, "waiting_closed": [88], "pauses_ended": ["Bacon"] }
```

### Example: recording the final prices

Lines that are not mentioned are taken as delivered at the checkout price. `receipt_id` is required: it names a waiting receipt, which is attached.

```json
POST /api/v1/purchases/57/finalise
{ "total_p": 5595, "receipt_id": 15, "lines": [
  { "line_id": 902, "result": "missing" },
  { "line_id": 903, "result": "substituted",
    "replacement": { "name_as_sold": "Cumberland Sausages x8", "quantity": 1,
                     "final_price_p": 325 } } ] }
```

### Example: recording a receipt

Claude opens the receipt’s pages and saves what they show:

```json
PATCH /api/v1/receipts/14
{ "shop_id": 4, "total_p": 435, "receipt_date": "2026-12-31" }
```

Then it starts a session from the receipt, adds the lines with their packs and prices, and submits:

```json
POST /api/v1/sessions
{ "receipt_id": 14 }

POST /api/v1/sessions/71/submit
{ "total_p": 435 }
```

Claude asks the person about any line it cannot read before submitting. If the total differs from the receipt’s, the app replies `receipt_total_mismatch` and saves nothing. The purchase is saved as final, with the receipt attached.

### Errors

Errors return a code that programs can act on, and a message for people.

```json
{ "error": { "code": "total_mismatch",
             "message": "Lines plus delivery less discount must equal the total.",
             "details": { "computed_p": 6240, "submitted_p": 5945 } } }
```

| Status | Codes |
| --- | --- |
| 400 | `invalid_request`, `reason_required` |
| 401 | `key_missing`, `key_cancelled` |
| 403 | `not_allowed` |
| 404 | `not_found` |
| 409 | `session_already_open`, `price_missing`, `pack_missing`, `amount_check`, `total_mismatch`, `changed_by_someone_else`, `duplicate_receipt`, `receipt_already_processed`, `receipt_attached`, `receipt_in_use`, `receipt_unread`, `receipt_shop_mismatch`, `receipt_total_mismatch` |
| 413 | `file_too_large` |
| 422 | `import_total_mismatch` |

## Internal APIs

These are the boundaries inside the solution. Each part can be tested on its own.

### Services inside the add-on

The API contains no rules. It calls these services.

| Service | Main functions | Used by |
| --- | --- | --- |
| Overview | `todo_counts`, `shop_dates` | API |
| WaitingList | `add`, `change`, `remove`, `close` | API, SessionService |
| ShopLists | `read`, `suggest`, `change`, `swap`, `remove` | API, Predictor |
| Pauses | `start`, `end`, `end_at_start(shop)`, `end_for_order(shop)`, `end_due(date)` | API, SessionService, PurchaseService, daily run |
| ProductMatcher | `match(wording, shop)`, `choices(item, shop)`, `remember` | WaitingList, SessionService |
| Predictor | `calculate(item)`, `next_order(shop)`, `refresh_suggestions`, `replay(rule)` | Daily run, PurchaseService, Overview, API |
| SessionService | `start`, `match`, `unmatch`, `set_line`, `submit`, `abandon`, `reopen_purchase` | API |
| PurchaseService | `save`, `finalise`, `correct`, `export` | SessionService, ReceiptService, importer |
| ReceiptService | `upload`, `add_page`, `replace_page`, `remove`, `queue`, `read_page`, `set_details`, `attach` | API |
| MeasureService | `by_order`, `by_item` | API |
| ChangeLog | `record`, `undo` | Every service |
| Events | `publish` | Every service |

### What happens after a purchase is saved

Steps 1 to 5 are one database transaction, so either all of them happen or none do. Step 6 follows once they have been saved.

1. PurchaseService saves the purchase and its lines.
2. WaitingList closes the linked items. Pauses ends every “until the next order” pause for that shop, then pauses each suggestion removed during the order until the shop’s next order starts (`next_start`).
3. MeasureService records suggestion outcomes and missed items.
4. Predictor recalculates the frequency of each item bought.
5. Predictor refreshes suggestions.
6. Events tells the integration, and open cards update.

### Between the cards and the integration

The cards use Home Assistant’s existing connection, through [commands that an integration can add](https://developers.home-assistant.io/docs/frontend/extending/websocket-api). Home Assistant supplies the signed-in person with each one, so a card never says who it is.

| Command | API request it makes |
| --- | --- |
| `household_shopping/overview` | `GET /overview` |
| `household_shopping/lists` | `GET /lists` |
| `household_shopping/waiting/add` | `POST /waiting` |
| `household_shopping/waiting/change` | `PATCH /waiting/{id}` |
| `household_shopping/waiting/remove` | `DELETE /waiting/{id}` |
| `household_shopping/receipts` | `GET /receipts` |
| `household_shopping/receipts/remove` | `DELETE /receipts/{id}` |
| `household_shopping/subscribe` | None. Passes on what arrives from `GET /events`. |

Receipt photos are too large for that connection. The Receipts card sends them to `POST /api/household_shopping/receipts` in Home Assistant, which checks the sign-in and passes the file to `POST /receipts`.

### Installing and updating the integration

1. The add-on contains the matching version of the integration, and copies it to Home Assistant’s `custom_components` folder when it is installed or updated.
2. Home Assistant needs a restart to load it.
3. An admin adds the integration once, and enters its key.
4. The cards then appear in the dashboard’s card picker.

The integration compares its version with the add-on’s through `GET /health`. If they do not match, the cards ask for a restart.

### Claude’s connector

The connector turns each tool into one API request. It adds the key, and passes errors back unchanged.

| Tool | API request |
| --- | --- |
| `get_overview`, `get_lists` | `GET /overview`, `GET /lists` |
| `add_to_waiting`, `change_waiting`, `remove_waiting` | The matching `/waiting` requests |
| `change_suggestion`, `remove_suggestion`, `pause_item`, `end_pause` | The matching `/suggestions` and `/items/{id}/pause` requests |
| `start_order` | `POST /sessions` |
| `get_order` | `GET /sessions/{id}` |
| `match_waiting_item`, `undo_match` | `POST` and `DELETE /sessions/{id}/matches` |
| `add_line`, `set_line` | `POST` and `PATCH /sessions/{id}/lines` |
| `submit_order` | `POST /sessions/{id}/submit` |
| `abandon_order` | `POST /sessions/{id}/abandon` |
| `reopen_order` | `POST /purchases/{id}/reopen` |
| `finalise_order` | `POST /purchases/{id}/finalise` |
| `get_receipts`, `get_receipt_page`, `save_receipt_details` | The matching `/receipts` requests |
| `get_history`, `correct_purchase`, `export_history` | The matching `/purchases` requests |
| `get_items`, `change_item`, `set_frequency`, `add_product`, `remember_wording`, `undo_change` | The matching `/items`, `/products`, `/wording-rules` and `/changes` requests |
| `get_measures`, `replay_rule` | `GET /measures/...`, `POST /replays` |
| `change_shop` | `PATCH /shops/{id}` |

## Security and data safety

- **People** sign in to Home Assistant as normal. The cards have no address or key for the add-on.
- **Two keys** keep the integration and Claude apart, so either can be replaced without affecting the other. Both are set in the add-on’s configuration, which only admins can open, and must be at least 32 characters.
- **Port 8100** is for the home network only and must never be forwarded on the router. Requests on it are not encrypted, so anyone able to watch home network traffic could read Claude’s key.
- **Personal data** is limited to names and shopping history. Receipt images may show part of a card number, so they can be deleted through Claude once read.
- **Claude sees** the lists, history and receipt images it asks for, and those leave the home while it is working.
- **Backups** include the add-on’s [`/data` folder](https://developers.home-assistant.io/docs/apps/configuration). The add-on is stopped briefly during a backup, so the database copy is complete.
- **Upgrades** copy the database before changing its structure.
- **The integration** runs inside Home Assistant itself, so a fault in it could affect Home Assistant. That is the main reason to keep it thin.

## Add-on settings

| Setting | Value | Why |
| --- | --- | --- |
| `arch` | `aarch64` | Processor in the Green |
| `ports` | `8100/tcp` | Claude’s connector and the integration |
| `map` | `homeassistant_config`, writable | Put the integration in place. The add-on writes only to its own folder there. |
| `backup` | `cold` | Stops the add-on during backups |
| `options` | The integration’s key and Claude’s key | Set by an admin, so no settings page is needed |

The add-on has no pages of its own, so it needs no sidebar entry. It never calls Home Assistant, so it needs no access to Home Assistant’s API.

## How people are identified

The integration always knows who is asking, because Home Assistant gives it the signed-in person with every card command and every receipt upload. This was confirmed on 31 December 2026 in [Home Assistant’s source code](https://github.com/home-assistant/core/blob/dev/homeassistant/components/websocket_api/connection.py), and has not yet been tried on the household’s Green.

- The add-on keeps each person’s ID, not their name, as the link to their requests. A name can change.
- A shared device, such as a wall tablet, identifies whoever it is signed in as. Requests made there belong to that account.
- The API refuses a request from the integration that has no person.

## Assumed to work

These have been accepted as assumptions, and will be proved during building.

- [ ] **Connector.** Claude can use a connector installed on the home PC, and it can reach the Green.
- [ ] **Shop baskets.** Claude can search, add items and read prices in Chrome at all three shops. So far only reading past orders has been tried.
- [ ] **Receipt uploads.** The Home Assistant phone app lets a card take a photo and send it.
- [ ] Product codes. Sainsbury’s and Riverford show a code that stays the same when a product is renamed. If not, they stay matched by name.

## Possible later additions

The integration could also offer a real to-do list or sensors to Home Assistant, for voice control or automations. The database and API would not need to change.

## How agreement works

A person agrees to the items and total in the chat before the order is placed. The app has no step for it: Claude fills the basket in the person’s own browser, so the app cannot stop an order, and it would have to trust Claude that a person agreed. What it does at submission is check that the order is consistent: every line priced and with its pack, amounts close to what was needed, and a matching total. It records the time. The columns `approved_at` and `approved_total_p` are no longer used.

## Sources

Home Assistant developer documentation and source code, read on 31 December 2026: [add-on configuration](https://developers.home-assistant.io/docs/apps/configuration), [add-on communication](https://developers.home-assistant.io/docs/apps/communication), [commands for the frontend](https://developers.home-assistant.io/docs/frontend/extending/websocket-api), [custom cards](https://developers.home-assistant.io/docs/frontend/custom-ui/custom-card), [integration files](https://developers.home-assistant.io/docs/creating_integration_file_structure) and [Home Assistant Core](https://github.com/home-assistant/core).
