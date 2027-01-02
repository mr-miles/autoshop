PRAGMA foreign_keys = ON;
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
  receipt_id INTEGER REFERENCES receipt(id),          -- set when started from a receipt
  version INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX one_live_session_per_shop
  ON order_session(shop_id) WHERE state IN ('open','approved') AND receipt_id IS NULL;
CREATE UNIQUE INDEX one_live_session_per_receipt
  ON order_session(receipt_id) WHERE state='open' AND receipt_id IS NOT NULL;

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
  shop_id INTEGER REFERENCES shop(id), -- read from the receipt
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
