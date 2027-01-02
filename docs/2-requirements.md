# 2. Shopping app: requirements

Dec 31, 2026 · @Miles

The app must do the 83 things below. Each has an ID that the [testing document](3-testing.md) uses, and the purpose behind them is in the [intent document](1-intent.md).

## Terms

| Term | Meaning |
| --- | --- |
| Item | Something the household needs, in its own words: “sausages” |
| Product | What a shop sells: “Taste the Difference pork sausages x10” |
| Usual | An item the app may suggest |
| Waiting list | What people have asked for, in their own words, with no product chosen yet |
| Shop’s list | The products the app suggests for the next order from one shop |
| Suggestion | A product on a shop’s list, put there because its item is due |
| Pause | Stop suggesting an item until the next order, or for 2, 4 or 8 weeks |
| Session | One order being prepared with Claude, for one shop |
| Final receipt | What an online shop charged after delivery |
| Purchase | A completed order, or a receipt from a shop visit |

## What people see and do

People use cards on their Home Assistant dashboards, for five things only: adding and removing receipts, adding, editing and removing their requests on the waiting list, viewing each shop’s suggestions, viewing order dates, and seeing what needs doing. Everything else is done with Claude.

| ID | The app must |
| --- | --- |
| VIEW-1 | Show each shop’s suggested list, with the date of the next likely order. |
| VIEW-2 | Show the date of the last order from each shop. |
| VIEW-3 | Show a to-do list with the number of receipts waiting to be read and the orders with no final receipt. |
| VIEW-4 | Offer nothing beyond these five things on its cards. |
| VIEW-5 | Provide these as cards that can be placed on any Home Assistant dashboard, in any arrangement, and that follow its theme. |

## Lists

| ID | The app must |
| --- | --- |
| LIST-1 | Keep one waiting list, and one list for each online shop. A change made by anyone, including Claude, appears on every open card within 10 seconds. |
| LIST-2 | Let anyone add a request to the waiting list in their own words, without choosing a shop or product. |
| LIST-3 | Show everyone the whole waiting list, with who asked for each item. Record the original wording and the time. |
| LIST-4 | Let people edit or remove only their own requests. A request cannot be paused. |
| LIST-5 | Keep each request on the waiting list until it is ordered, bought in person or removed. |
| LIST-6 | Show when a request is already covered by a suggestion on a shop’s list, and order it only once. |
| LIST-7 | Keep shops’ lists view-only for people. |
| LIST-8 | Hold only suggestions on a shop’s list, each one a product that shop sells, with the reason it was suggested. |
| LIST-9 | Let Claude change a suggestion’s quantity, swap its product, remove it, or pause it until the next order or for 2, 4 or 8 weeks. A removed suggestion is not made again until after the shop’s next order. |

## Items and products

| ID | The app must |
| --- | --- |
| PROD-1 | Keep items separate from products, with any number of products for an item at each shop. |
| PROD-2 | Hold at most one default product for an item at each shop. |
| PROD-3 | Hold a preferred shop for each item. |
| PROD-4 | Remember that a wording means a particular item, and optionally a product, once someone has chosen it. |
| PROD-5 | Record pack sizes so that amounts can be compared across different packs. |
| PROD-6 | Record that one item may be covered by another, such as carrots by a veg box, and point this out during ordering. |
| PROD-7 | Record that an item is not a usual, so it is never suggested. |
| PROD-8 | Recognise a product by the shop’s own code wherever there is one, and by its name only when no code is known. Keep the same product when the shop renames it. |

## Suggestions and frequencies

| ID | The app must |
| --- | --- |
| PRED-1 | Work out when every usual is next due, each day and whenever an order starts, using fixed rules and no AI. |
| PRED-2 | Add an item’s default product to its shop’s list when the item is due before the next likely order from that shop. If it has no product there, make no suggestion and tell Claude that one is needed. |
| PRED-3 | Suggest a quantity as well as a product. |
| PRED-4 | Never suggest an item that is paused, already suggested, or not a usual. |
| PRED-5 | Leave one-off orders, such as Christmas and parties, out of the calculation. |
| PRED-6 | Need at least three purchases to calculate a frequency. Until then, use a starting frequency if one was entered, or make no suggestion. For Sainsbury’s and Riverford, count only purchases made after the app is in use, because shop visits are missing from the earlier history. |
| PRED-7 | Recalculate frequencies after each purchase and apply the change automatically. |
| PRED-8 | Accept frequency changes from Claude and apply them automatically, each with a reason. |
| PRED-9 | Log every frequency change with its old value, new value and source, and let Claude undo it when asked. |
| PRED-10 | Store with each suggestion its due date, quantity, confidence, rule version and the purchases it was based on. |
| PRED-11 | Be able to replay past purchases against a changed rule and compare the results before the rule is used. |
| PRED-12 | Work out the next likely order date for each shop from its past regular orders, and show “due now” once that date has passed. |

## Ordering

| ID | The app must |
| --- | --- |
| ORD-1 | Start a session for one shop when Claude asks, holding that shop’s list and everything on the waiting list. |
| ORD-2 | Keep a copy of both lists as they were when the session started. |
| ORD-3 | Give Claude the shop’s possible products for each request, with the default first. |
| ORD-4 | Record the product chosen, and remember it for next time if the person asks. |
| ORD-5 | Record each line’s quantity and price as shown in the shop’s basket. |
| ORD-6 | Give Claude the shop’s minimum spend and change deadline, and warn when the basket is below the minimum. |
| ORD-7 | Refuse to record an order as submitted unless every line has its price and the pack it was bought in, the amounts bought are close to what was needed (or the person has confirmed them), and the lines plus delivery less discount equal the total. The person agrees to the items and total in the chat before the order is placed; the app cannot check that, and records the time of submission. |
| ORD-8 | On submission, save the purchase, close the ordered suggestions and requests, pause every suggestion removed during the order until that shop’s next order starts, end earlier pauses that lasted until this order, and update frequencies, all together or not at all. |
| ORD-9 | If a session is abandoned, leave the shop’s list as it was and return matched requests to the waiting list. |
| ORD-10 | Keep unavailable items on their list for next time. |
| ORD-11 | Record a repeated submission only once. |
| ORD-12 | Let a submitted order be changed and submitted again, until its final prices are recorded. |
| ORD-13 | When a person accepts one or more products for a request, add them to the order and link them to that request. If they accept none, leave it waiting for another shop. |

## Order history

| ID | The app must |
| --- | --- |
| HIST-1 | Keep every purchase with its shop, date, order number, lines, delivery charge, discount and total. |
| HIST-2 | Keep the checkout price and the final price of each line separately. |
| HIST-3 | Record what changed by delivery: price changes, substitutions, missing lines and added lines. |
| HIST-4 | Keep track of the orders with no final prices yet. |
| HIST-5 | Import the existing 32 orders and check each against its printed total. |
| HIST-6 | Let Claude filter the history, read an item’s price over time, and export to CSV. |
| HIST-7 | Let Claude correct a purchase or mark it as one-off when asked, keeping the earlier values in the log. |

## Receipts

| ID | The app must |
| --- | --- |
| RCPT-1 | Let a person upload a receipt as photos or a PDF, with several pages if needed, and add to or replace its pages while it is waiting. |
| RCPT-2 | Show each receipt as “to be read” until it is attached to a purchase, then stop showing it. |
| RCPT-3 | Let Claude read a waiting receipt’s pages and save its shop, total and date. Start a session from a receipt, and when that session is submitted save a final purchase with the receipt attached. The lines must add up to the receipt’s total, unless a person has accepted the difference in the chat. |
| RCPT-4 | Refuse a page that has been uploaded before, and warn when shop, date and total match an earlier purchase. |
| RCPT-5 | Count a receipt from a shop visit towards frequencies, and close matching requests and suggestions. |
| RCPT-6 | Record a usual bought in person within 7 days after an order as missed, and let Claude dismiss that when asked. |
| RCPT-7 | Require a waiting receipt of the same shop to finalise an online order, attach it, and check its total against the final total. |
| RCPT-8 | Let a person remove a receipt, with its images, until it is attached. Once attached, a receipt can be neither replaced nor deleted. |

## Measuring accuracy

| ID | The app must |
| --- | --- |
| MEAS-1 | Record every change to the lists and basket with who made it, when, and the values before and after. |
| MEAS-2 | Report changes before ordering and during ordering separately, by type: added, removed, amount, product and shop. |
| MEAS-3 | Record what happened to each suggestion: ordered, ordered with changes, removed, paused or bought elsewhere. |
| MEAS-4 | Record session length and the number of questions asked. |
| MEAS-5 | Give Claude these measures for each order, and as a trend. |

## People and access

| ID | The app must |
| --- | --- |
| ACC-1 | Identify people by their Home Assistant sign-in, with no separate password, and refuse any request from a card with no known person. |
| ACC-2 | Let everyone use the cards. Keep the app’s settings and keys in its configuration in Home Assistant, which only admins can open. |
| ACC-3 | Use separate keys for the dashboard cards and for Claude, and let an admin replace either one at any time without affecting the other. |
| ACC-4 | Offer Claude everything it needs through the API, with no other way in. |
| ACC-5 | Stop Claude’s key from reading or changing the app’s configuration, deleting history, or acting as a person. |

## Quality

| ID | The app must |
| --- | --- |
| QUAL-1 | Run on a Home Assistant Green, using no more than 200 MB of memory. |
| QUAL-2 | Fill every card within 2 seconds, with ten years of history stored. |
| QUAL-3 | Keep the lists, history and suggestions working with no internet and without Claude. |
| QUAL-4 | Be included in Home Assistant backups, and return complete after a restore. |
| QUAL-5 | If its data service is not running, have the cards say so and accept no changes, so nothing is lost. The cards must recover by themselves once it is back. |
| QUAL-6 | Copy its data before an upgrade changes the structure, and go back to that copy if the upgrade fails. |
| QUAL-7 | Never store shop passwords, payment card details or home addresses. |
| QUAL-8 | Work well on a phone, a tablet and a computer. |
| QUAL-9 | Install and update as one, and say what to do if its parts are on different versions. |

## Replacing Todoist

| ID | The app must |
| --- | --- |
| MOVE-1 | Import the items on the Todoist master list once, merging its duplicate copies. |
| MOVE-2 | Work with no connection to Todoist afterwards. |

## Delivery stages

The first stage is the smallest version that can suggest an order, review it, place it and learn from it. It needs no Home Assistant integration.

| Stage | What it adds | Requirements |
| --- | --- | --- |
| 1. The order cycle | The database, API and Claude’s connector, past orders, suggestions, ordering and final prices | PROD-1 to PROD-3 and PROD-5 to PROD-8, PRED-1 to PRED-8, PRED-10, PRED-12, LIST-8, LIST-9, ORD-1 to ORD-11, HIST-1 to HIST-5, RCPT-3, RCPT-5, MEAS-1, MEAS-3, MEAS-4, ACC-4, ACC-5, QUAL-1, QUAL-3, QUAL-4, QUAL-6, QUAL-7 |
| 2. Control and accuracy | Timed pauses, corrections, undo, accuracy reports and testing of new rules | PRED-9, PRED-11, ORD-12, HIST-6, HIST-7, RCPT-4, RCPT-6, MEAS-2, MEAS-5 |
| 3. Waiting list and cards | The Home Assistant integration. Todoist can be dropped at the end of this stage. | LIST-1 to LIST-7, PROD-4, ORD-13, VIEW-1, VIEW-2, VIEW-4, VIEW-5, ACC-1 to ACC-3, QUAL-2, QUAL-5, QUAL-8, QUAL-9, MOVE-1, MOVE-2 |
| 4. Receipt uploads | Receipts added from a card | RCPT-1, RCPT-2, RCPT-7, RCPT-8, VIEW-3 |

Some stage 1 requirements are met in a simpler way until later stages:

- **Suggestions** are worked out when an order starts. The daily run (PRED-1) comes with the cards.
- **Pausing** happens only when a suggestion is removed during an order (ORD-8). Claude can pause an item at other times from stage 2 (LIST-9).
- **Receipts** are uploaded by a person through the API with the integration key (there is no card yet). Claude opens the pages, saves what they show, and records them through a session (RCPT-1 to RCPT-3, RCPT-7, RCPT-8). Cards, and the photo upload from a phone, wait for stage 4. The app does not read images itself.
- **Final prices** are read by Claude from the shop’s order page (HIST-2).
- **Requests** are told to Claude during the review, because there is no waiting list yet (ORD-1).

## Assumptions to confirm

These values have not been agreed yet. Each can be changed without affecting the design.

- [ ] A change appears on every open card within 10 seconds (LIST-1).
- [ ] An item with no product at its shop is not suggested until one is chosen (PRED-2).
- [ ] Three purchases are enough to calculate a frequency (PRED-6).
- [ ] A usual bought in person within 7 days after an order counts as missed (RCPT-6).
- [ ] If no final receipt is uploaded, Claude may take the final prices from the shop’s order page (RCPT-7).
- [ ] Receipt images are kept until someone asks Claude to delete them.
