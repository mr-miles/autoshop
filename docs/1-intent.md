# 1. Shopping app: intent

Dec 31, 2026 · @Miles

## Purpose

The shopping app remembers what the household buys, suggests products for each shop when they are due, collects what people ask for on one waiting list, and makes placing an order as quick as possible. It runs on the household’s Home Assistant Green, and people use it through cards on their Home Assistant dashboards. Claude helps only when an order is placed, a receipt is read or the frequencies are reviewed.

The household buys from Sainsbury’s, Riverford and BuyWholeFoodsOnline, and also shops in person.

## The problem today

- **Items get forgotten.** Nothing works out what is due, so each order relies on memory and a Todoist list with three overlapping copies.
- **History is scattered.** Each shop keeps its own records. Riverford reports 568 past orders but shows only nine.
- **In-person shopping is invisible.** Most recent weekly shops were not online, so past orders alone give a poor picture of what the household uses.
- **Ordering takes time.** Every order means choosing products again and checking what is already coming from another shop.

## What success looks like

The app is working when orders need fewer changes and less time, and fewer usual items are bought separately afterwards. These figures are recorded for every order and compared over time.

| Measure | What it shows | Wanted direction |
| --- | --- | --- |
| Changes to the list before ordering starts | How well suggestions match what people want | Down |
| Changes during ordering | How well products and amounts are chosen | Down |
| Share of suggestions that are ordered | Whether suggestions are worth having | Up |
| Usual items bought in person soon after an order | What the app missed | Down |
| Questions asked while ordering | Whether past choices are being remembered | Down |
| Minutes from starting an order to checkout | The time it costs the household | Down |

Targets will be set after the first eight orders, once there is a starting point to compare with.

## Principles

1. **Everyday use needs no AI.** The lists, the history and the suggestions run on fixed rules at home, and keep working without Claude or the internet.
2. **Claude uses the API and nothing else.** It never reads the database, the files or Home Assistant directly.
3. **People decide what is bought.** Claude shows the items and the total, and the order is placed only once a person agrees in the chat. The app checks that what is recorded is consistent; it cannot check the agreement.
4. **Ask once.** A product choice can be remembered, so the same question does not come up again.
5. **Record why, not just what.** Every suggestion, change and price keeps enough detail to show where the predictions went wrong.
6. **Everything automatic can be undone.** Frequencies change without approval, so each change is logged with its reason and can be reversed.

## Who does what

| The app, using fixed rules | Claude, when asked | People |
| --- | --- | --- |
| Keeps the waiting list, and a list for each online shop | Suggests a product for each request | Add requests, and edit or remove their own |
| Works out what is due, and adds the product to its shop’s list | Changes, pauses or removes suggestions | View what is suggested and when |
| Works out when each shop’s next order is likely | Fills the shop’s basket in the browser | Agree the order in the chat |
| Stores orders, prices and changes | Records what was ordered and the prices | Upload receipts, and remove any not yet processed |
| Recalculates frequencies | Reads receipts, and records final prices | See what still needs doing |
| Measures its own accuracy | Manages products, corrections and frequencies, and reports on accuracy | Tell Claude about mistakes |

## First version

The first version covers one complete order cycle, run with Claude. It has no cards and no waiting list.

1. Claude starts an order for a shop, and the app suggests what is due.
2. The person reviews the list with Claude, and adds, removes, swaps or changes amounts.
3. Claude fills the basket in the browser, and the order is placed once the person agrees to it.
4. The app saves what was suggested, changed and ordered. Anything removed is paused until that shop’s next order.
5. At the start of the next order, Claude checks the last one for final prices and missing items.

A person uploads receipts, and Claude reads them from the queue. A receipt from shopping in person starts a session that is saved as a final purchase. A receipt for an online order is attached when that order is finalised. Without receipts, the app would suggest things already bought in a shop.

Later stages add, in order:

- timed pauses, corrections and accuracy reports
- the waiting list and dashboard cards, after which Todoist can be dropped
- receipt uploads from a card

## Scope of the full app

**Included**

On the dashboard cards, people can only:

- add receipts, and remove any that have not been processed
- add requests to the shared waiting list, and edit or remove their own
- view each shop’s suggested list, and when the next order is likely
- view the last order date for each shop
- see how many receipts are waiting to be read, and which orders have no final receipt

With Claude, through the app’s API:

- place orders at the three online shops
- read receipts and record final prices
- manage products, frequencies, history and corrections
- review how accurate the suggestions are
- import the existing order history and Todoist list

**Not included**

- Use of the lists away from home
- Voice control and dashboard sensors
- Tracking what is in the cupboards
- Meal planning
- Ordering without a person present
- Comparing prices between shops

* Cards for products, history, accuracy or settings

## Constraints

- The app must run on a Home Assistant Green, alongside everything else on it.
- Home Assistant cannot be reached from outside the home. Claude therefore reaches the API through a small connector on a home PC, which must be on during an order.
- None of the three shops was found to offer a connector, so orders are placed in the browser. This has not been tested yet.

## Decisions made

| Question | Decision |
| --- | --- |
| How is the list used away from home? | It isn’t. Receipts are uploaded back at home. |
| What happens when an item is due? | The product usually bought is added to its shop’s list. |
| What can people do with a waiting request? | Add, edit or remove it. It cannot be paused, and it waits until it is bought or removed. |
| Can suggestions be stopped for a while? | Yes, through Claude. A pause lasts until the next order, or for 2, 4 or 8 weeks. |
| What starts an order? | A person asks Claude. |
| How do frequency changes take effect? | Automatically, whether from the rules or from Claude. |
| Which prices are kept? | The checkout price, then the final price after delivery. |
| How are edits counted? | Before ordering and during ordering, reported separately. |
| Who can change settings? | Home Assistant admins only, in Home Assistant itself. Everyone can use the cards. |
| What happens to Todoist? | It is dropped once Home Assistant manages the list. |
| Where do items people add go? | Onto one waiting list that shows who asked. People can edit or remove only their own. |
| How do waiting items become part of an order? | Claude suggests a product from the shop. Once accepted, it joins the order and the waiting item is linked to it and closed. |
| Can people change a shop’s suggested list? | No, it is view only. Changes are made with Claude. |
| How do people see and use it? | Through dashboard cards from a thin Home Assistant integration, which uses the add-on’s API. The add-on has no pages, and the built-in to-do lists are not used. |
| What is built first? | The order cycle with Claude, running on the Home Assistant Green. The waiting list and cards come later. |
| What happens to a suggestion removed during an order? | It is paused automatically when the order is submitted, and can be suggested again when that shop’s next order starts. |

## Related documents

- [Requirements](2-requirements.md)
- [Testing](3-testing.md)
- [Technical design](4-technical-design.md)
