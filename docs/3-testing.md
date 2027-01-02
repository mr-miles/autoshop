# 3. Shopping app: testing

Dec 31, 2026 · @Miles

The app is ready when all 14 user flows below succeed and every detailed test passes. The flows describe what people need to achieve, so they would hold for any app that did this job. The detailed tests check each requirement in the [requirements document](2-requirements.md).

## How testing is done

- **Automatic tests** cover the rules, the API and the database, and run on every change.
- **Manual tests** cover the dashboard cards, Home Assistant and real shop orders. They are marked M below.
- **Prediction tests** use fixed dates and purchases, so the right answer is known in advance.
- **Shop tests** stop before payment, except for one real order at each shop before release.

## Test data

| Set | Contents |
| --- | --- |
| Real history | The 32 imported orders, with 555 lines |
| Small set | 3 shops, 10 items, 25 products and 20 purchases, with known due dates |
| Large set | Ten years of invented weekly orders, about 20,000 lines |
| Receipts | A clear till receipt, a two-page one, a blurred one, one whose lines do not add up, and a duplicate |
| People | One Home Assistant admin, two other people, and one person Home Assistant does not know |

## User flows

### FLOW-1: Someone notices something has run out

1. A person at home adds “sausages” to the shared list from their phone.
2. Another person opens the list on a different device.

**Succeeds when** the second person sees the item and who asked for it straight away, and nobody was asked for more detail.

### FLOW-2: A usual item is remembered for them

1. The household buys oats regularly, and they are nearly due again.
2. Nobody mentions oats.

**Succeeds when** oats are on the list before the next order, with a sensible amount and a reason a person can understand.

### FLOW-3: Something isn’t needed this time

1. A suggested item is still in the cupboard.
2. A person marks it as not needed yet.
3. The next order is placed.

**Succeeds when** the item is left out of that order and is back on the list afterwards.

### FLOW-4: Taking a break from an item

1. A person stops an item from being suggested for four weeks.
2. Four weeks pass.

**Succeeds when** it is not suggested during that time, and is considered again afterwards without anyone having to remember.

### FLOW-5: Placing an order quickly

1. A person asks for the Sainsbury’s order to be prepared.
2. They answer questions about unclear items only.
3. They check the items and total, then agree.

**Succeeds when** the order at the shop matches what they agreed, and the list and history are up to date without any extra work.

### FLOW-6: Choosing between similar products

1. The list says “sausages”, and the shop sells several kinds.
2. The person is offered the choices, with their usual one first.
3. They ask for the choice to be remembered.

**Succeeds when** “sausages” leads to the same product next time, with no question.

### FLOW-7: Changing their mind

1. A person agrees an order, then remembers another item.
2. They add it before the shop’s deadline.

**Succeeds when** they are shown the new total, and the history shows one order, not two.

### FLOW-8: An order that is never finished

1. An order is half prepared.
2. The person is called away, or the shop’s website fails.

**Succeeds when** nothing is lost from the list, nothing is recorded as bought, and the order can be started again.

### FLOW-9: The delivery isn’t what was ordered

1. One item is substituted and another is missing.
2. The final prices are checked later.

**Succeeds when** the history shows what arrived and what was charged, and the missing item is not treated as bought.

### FLOW-10: Shopping in person

1. A person buys milk and bread in a shop, without using the list.
2. At home they take a photo of the receipt.

**Succeeds when** both items are in the history with their prices, and are not suggested again too soon.

### FLOW-11: Seeing whether it is improving

1. After several orders, a person looks at how it is doing.

**Succeeds when** they can see whether orders need fewer changes and less time than before, and which items cause the most trouble.

### FLOW-12: Managing without the internet or AI

1. The internet connection fails for a day.

**Succeeds when** the list, history and suggestions all still work at home, and nothing needs repairing afterwards.

### FLOW-13: Asking for something without knowing where to buy it

1. A person asks for “something for pudding”, without naming a shop or product.
2. An order from one shop is prepared, and nothing there is right.
3. An order from another shop is prepared, and a product is chosen.

**Succeeds when** the request is still there for the second order, disappears once the product is ordered, and the history shows which request it was for.

### FLOW-14: Seeing what is coming and what needs doing

1. A person wants to know when the next order from each shop is likely, and what will be in it.
2. They also want to know whether any receipts are still needed.

**Succeeds when** they can see the last and next likely dates and the suggested products for every shop, along with any receipts to be read and orders with no final receipt.

## Detailed tests

Each test is named after its requirement. M marks a manual test.

### What people see and do

| Test | Do this | Expect |
| --- | --- | --- |
| VIEW-1 | Look at a card for each shop | It shows the suggested products and the next likely order date |
| VIEW-2 | Look at the overview after an order and a one-off party order | The last order date for each shop is right, and counts both |
| VIEW-3a | Upload two receipts, and leave one order with no final receipt | The to-do list shows 2 receipts and names the order |
| VIEW-3b | Have Claude read both receipts and finalise the order | The to-do list is empty |
| VIEW-4 (M) | Try everything on every card | There is no way to change products, frequencies, history or settings |
| VIEW-5a (M) | Add each card from the dashboard’s card picker, on two dashboards | All work in both places, with nothing to set up by hand except the shop |
| VIEW-5b (M) | Switch the dashboard between a light and a dark theme | Every card follows it and stays readable |

### Lists

| Test | Do this | Expect |
| --- | --- | --- |
| LIST-1a | Add a request on one device while another shows the same card | The other shows it within 10 seconds |
| LIST-1b | Have Claude swap a suggestion while the shop’s card is open | The card shows it within 10 seconds |
| LIST-1c | Edit your own request on two devices within a second | One edit is saved. The other is refused with a clear message, and both show the saved version. |
| LIST-2 | Add “something for pudding” | It is saved as typed, with no error and no question |
| LIST-3 | Two people each add a request | Both see both requests, each with the right person and time |
| LIST-4a | Look at someone else’s request | There is no way to edit or remove it. Your own requests can be edited and removed, but not paused. |
| LIST-4b | Try to edit, then remove, someone else’s request straight through the API | Both are refused |
| LIST-5a | Submit orders at two shops without choosing a product for a request | It is offered in both sessions, and is still on the waiting list afterwards |
| LIST-5b | Order one request, buy another in person and remove a third | All three leave the waiting list, each with the right outcome recorded |
| LIST-6 | Add “skyr” when skyr is on Sainsbury’s list, then order | The request shows it is already on that list, one line is ordered, and both close |
| LIST-7 | Try to change a shop’s list, on the card and through the API as a person | The card offers no way to, and the API refuses |
| LIST-8 | Look at every shop’s list | Every entry is a product linked to that shop, with a reason such as “usually every 5 months” |
| LIST-9a | Have Claude change a quantity and swap a product | The shop’s list shows both, and each change is logged |
| LIST-9b | Have Claude pause rice until the next order, then for 2, 4 and 8 weeks | Rice returns after the next order, then after 14, 28 and 56 days |
| LIST-9c | Have Claude remove a suggestion | It is not suggested again until after the shop’s next order |

### Items and products

| Test | Do this | Expect |
| --- | --- | --- |
| PROD-1 | Give “sausages” three products at one shop and one at another | All four are listed under the one item |
| PROD-2 | Set a second default at the same shop | The first stops being the default |
| PROD-3 | Set Riverford as the preferred shop for carrots, then let carrots fall due | The suggestion is on Riverford’s list |
| PROD-4a | Choose a product for “bangers” and remember it, then add “ Bangers “ | The same product is matched, whatever the capitals and spaces |
| PROD-4b | Choose a product without remembering it | The question is asked next time |
| PROD-5 | Buy 7 packs of 1.25 kg, then one of 10 kg | The amounts are recorded as 8.75 kg and 10 kg |
| PROD-6 | Order a veg box with carrots on either list | Carrots are marked as possibly covered, and are not removed |
| PROD-7 | Mark an item as not a usual when it is overdue | It is not suggested, and its history is kept |
| PROD-8a | Send a known code with a new name | No product is added, the new name is saved, and past order lines keep the old one |
| PROD-8b | Send a code for a product so far known only by name | The code is saved to that product, and none is added |
| PROD-8c | Import the two BuyWholeFoodsOnline products both named “Organic Thompson Raisins” | Both are kept, each with its own code |

### Suggestions and frequencies

| Test | Do this | Expect |
| --- | --- | --- |
| PRED-1 | Use raisin purchases of 12.5, 15, 17.5, 5 and 10 kg on 16 Dec 2024, 13 Mar 2025, 13 Aug 2025, 4 May 2026 and 6 Dec 2026, calculated on 31 Dec 2026 | 15.1 days per kg, next due 6 May 2027 |
| PRED-2a | Set an item due 6 days ahead, with the next likely order 7 days ahead | Its default product is on the shop’s list. With no product there, it is not suggested, and Claude is told that it needs one. |
| PRED-2b | Set it due 8 days ahead | It is not added yet |
| PRED-3 | Usually buy 2 packs at a time | 2 packs are suggested |
| PRED-4 | Make three overdue items paused, already suggested and not a usual | No new suggestion is made for any of them |
| PRED-5 | Mark a large Christmas order as one-off | Due dates are the same as if it had never happened |
| PRED-6a | Use an item with two purchases and no starting frequency | It is not suggested |
| PRED-6b | Give it a starting frequency | It is suggested, with low confidence |
| PRED-6c | Use the imported history for eggs, with four Sainsbury’s orders and a weekly starting frequency | Eggs stay weekly until three purchases have been made since the app came into use |
| PRED-7 | Record a purchase earlier than expected | The frequency shortens, with no approval needed |
| PRED-8a | Send a frequency change with a reason, using Claude’s key | It takes effect, and the source shown is Claude |
| PRED-8b | Send one with no reason | It is refused |
| PRED-9 | Undo a change made by Claude | The old value returns, and both steps are in the log |
| PRED-10 | Open an old suggestion after its item’s frequency has changed | It still shows the original date, amount, rule version and purchases |
| PRED-11 | Replay the real history with a changed rule | The report compares both rules, and live suggestions are unchanged |
| PRED-12a | Use regular orders on 1, 8, 15 and 22 January, and a one-off on 24 January | The next likely order is 29 January |
| PRED-12b | Move the date to 30 January with no new order | The shop shows “due now” |

### Ordering

| Test | Do this | Expect |
| --- | --- | --- |
| ORD-1a | Start a Sainsbury’s session with suggestions on three shops’ lists and four waiting items | Sainsbury’s list and all four waiting items are included, with nothing from the other shops’ lists |
| ORD-1b | Start a second Sainsbury’s session | It is refused, and the live session is returned |
| ORD-2 | Start a session, then change both lists | The original draft can still be read, unchanged |
| ORD-3 | Include a waiting item with three possible products | All three are offered, with the default first |
| ORD-4 | Choose a product with and without “remember” | Only the first choice creates a rule |
| ORD-5 | Record 3 at £12.75 for a line | Quantity 3 and line price £12.75 are stored exactly |
| ORD-6 | Prepare a Riverford order of £6.50 with a £20 minimum | A warning gives the minimum and the £13.50 shortfall |
| ORD-7a | Submit with a line that has no price, or no pack | It is refused, and nothing is saved |
| ORD-7b | Submit 1 pack of 1 against a need of 12 | It is refused (`amount_check`) unless the person confirms |
| ORD-7c | Submit a total that differs from the lines plus delivery less discount | It is refused |
| ORD-8a | Submit a valid order | The purchase, both lists, pauses and frequencies are all updated |
| ORD-8b | Force a failure halfway through saving | None of them has changed |
| ORD-8c | Remove rice during a Sainsbury’s order, submit it, then start the next Sainsbury’s order | Rice is paused once the order is submitted, with no extra step. It is suggested again in the next order if it is still due. |
| ORD-9 | Abandon a session with changes made | Matched items are waiting again, and the shop’s list is as it was, apart from changes people made themselves |
| ORD-10 | Mark a line unavailable, then submit | The item is still on the list it came from |
| ORD-11 | Send the same submission twice | One purchase exists, and both replies are the same |
| ORD-12 | Reopen a submitted order, add a line and submit | One purchase exists, with the new line and total |
| ORD-13a | Accept one product for “sausages”, then submit | The waiting item closes, and links to the product ordered |
| ORD-13b | Accept two products for “something for pudding” | Both are in the order, linked to the one waiting item |
| ORD-13c | Accept nothing for a waiting item, then submit | It is still waiting, and is offered in the next shop’s session |

### Order history

| Test | Do this | Expect |
| --- | --- | --- |
| HIST-1 | Open a purchase with a delivery charge and a discount | Lines plus delivery less discount equals the total |
| HIST-2 | Record £4.00 at checkout and £3.60 charged | Both prices are shown |
| HIST-3 | Record a price change, a substitution, a missing line and an added line | Each is labelled correctly, and the missing line does not count as bought |
| HIST-4 | Submit two orders and finalise one | Only the other is listed as having no final prices |
| HIST-5a | Import the existing history | 32 orders and 555 lines are saved, and every total matches |
| HIST-5b | Run the import again | No duplicates are created |
| HIST-5c | Change one price in the file first | That order is reported and not saved |
| HIST-6 | Have Claude filter by item, then export | The price history is in date order, and the file matches it |
| HIST-7 | Have Claude mark a purchase as one-off | Frequencies change, and the earlier value is in the log |

### Receipts

| Test | Do this | Expect |
| --- | --- | --- |
| RCPT-1 | Upload a photo, add a second page, then replace the first | One receipt is waiting with two pages, and the old file is gone |
| RCPT-2 | Upload a receipt, then use it in a session and submit | It is in the queue, then leaves it |
| RCPT-3a | Have Claude save the shop, total and date, start a session from the receipt, add lines that add up and submit | A final purchase is saved with the receipt attached |
| RCPT-3b | Submit with a total £1 different from the receipt’s | It is refused with the difference, and nothing is saved |
| RCPT-3c | Start a session from a receipt whose shop has not been saved | It is refused with `receipt_unread` |
| RCPT-4a | Upload the same file again | It is refused, with a link to the first |
| RCPT-4b | Upload a new photo of a receipt already recorded, then save its shop, date and total | A warning names the earlier purchase once the receipt’s shop, date and total are known |
| RCPT-5 | Buy milk in person while it is on a shop’s list, through a receipt session | The suggestion closes as bought elsewhere, and milk’s next due date moves later |
| RCPT-6a | Buy a usual 3 days after an order | It is recorded as missed, and can be dismissed (stage 2) |
| RCPT-6b | Buy a usual 8 days after an order | It is not recorded as missed (stage 2) |
| RCPT-7a | Finalise a placed order with a waiting receipt from the same shop | The order has its final prices, the receipt is attached, and no second purchase is created |
| RCPT-7b | Finalise without a receipt, or with one from another shop or with another total | It is refused (`receipt_shop_mismatch`, `receipt_total_mismatch`), unless the difference is accepted |
| RCPT-8a | Remove a waiting receipt, then upload the same file again | Its images are deleted, and the new upload is accepted |
| RCPT-8b | Try to remove, replace or change an attached receipt, or remove one with an open session | Each is refused (`receipt_attached`, `receipt_in_use`), and the purchase is unchanged |

### Measuring accuracy

| Test | Do this | Expect |
| --- | --- | --- |
| MEAS-1 | Make one change of each type | Each has a person, a time, and values before and after |
| MEAS-2 | Make 3 changes before a session and 2 during it | The report shows 3 and 2, split by type |
| MEAS-3 | Give five suggestions the five different outcomes: ordered, ordered with changes, removed, paused and bought elsewhere | Each outcome is recorded correctly |
| MEAS-4 | Run a 12-minute session with 4 questions | It shows 12 minutes and 4 questions |
| MEAS-5 (M) | Ask Claude how it is doing after three orders | It reports each order and the trend, and the figures match the log |

### People and access

| Test | Do this | Expect |
| --- | --- | --- |
| ACC-1a (M) | Use the cards as two people on their own devices | Each is recognised, with no extra sign-in |
| ACC-1b | Send a request with the cards’ key and no person | It is refused |
| ACC-2a | As someone who is not an admin, use every card | Everything works |
| ACC-2b (M) | As someone who is not an admin, try to open the app’s configuration | Home Assistant does not allow it |
| ACC-3 | Replace Claude’s key during a session | Claude’s next request is refused, and the cards carry on working |
| ACC-4 (M) | Place an order with only the API available to Claude | It can be completed |
| ACC-5a | Use Claude’s key to read the configuration and delete a purchase | Both are refused |
| ACC-5b | Add a request with Claude’s key, naming a person in the request headers | It is recorded as added by Claude |

### Quality

| Test | Do this | Expect |
| --- | --- | --- |
| QUAL-1 (M) | Run on the Home Assistant Green for a week | Memory stays under 200 MB |
| QUAL-2 | Open a dashboard with every card and the large data set | Every card is filled within 2 seconds on the Green |
| QUAL-3 (M) | Disconnect the internet for a day | The lists, history and the daily suggestions work |
| QUAL-4 (M) | Back up, remove the app, then restore | All records and receipt images are back |
| QUAL-5 | Stop the data service, try to add a request, then start it | The card says it is not available and keeps what was typed. It works again without a refresh. |
| QUAL-6 | Make an upgrade fail on purpose | The earlier data is restored and the app starts |
| QUAL-7 | Search the database and logs after a full order | There are no passwords, card details or addresses |
| QUAL-8 (M) | Use every card on a phone, a tablet and a computer | Nothing is cut off or too small to press |
| QUAL-9a (M) | Install the app from nothing, following its instructions | The cards are in the card picker after one restart |
| QUAL-9b (M) | Update the app without restarting Home Assistant | The cards say that a restart is needed |

### Replacing Todoist

| Test | Do this | Expect |
| --- | --- | --- |
| MOVE-1 | Import the Todoist list with its three copies | Each item appears once |
| MOVE-2 | Remove access to Todoist | The app works as before |

## Before each stage goes live

| Stage | Flows that must succeed | Also needed |
| --- | --- | --- |
| 1. The order cycle | 2, 3, 5, 6, 7, 8, 9, 10 | The suggestions for each shop reviewed by a person, then two real orders in a row at one shop and one at each of the others |
| 2. Control and accuracy | 4, 11 | A replay of the real history, reviewed by a person |
| 3. Waiting list and cards | 1, 12, 13 | A week of real use before Todoist is dropped |
| 4. Receipt uploads | 14 | Five real receipts, checked by hand |

In stage 1, requests are told to Claude and receipts are attached to the chat, so tests that use the waiting list, a card or a pause at another time wait for their stage.

Every detailed test for the stage must also pass. Flow 3 is tested in stage 2 by recording an order by hand, and again in stage 3 with Claude.
