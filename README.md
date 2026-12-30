# UBBC Bot - Stage 1 Core Infrastructure

Telegram beer ordering bot with AWS serverless architecture.

## Quick Start

### Prerequisites

- ✅ AWS CLI configured
- ✅ AWS SAM CLI installed
- ✅ Telegram bot token from @BotFather

## Telegram Bot Setup

### ✅ Test Environment Setup

1. **Create test bot with @BotFather:**
    - Send `/newbot` to @BotFather
    - Choose name ending with "Test" (e.g., "UBBC Test Bot")
    - Choose username ending with "test_bot" (e.g., "ubbc_test_bot")
    - Save the bot token for Parameter Store

2. **Configure test bot:**
    - Send `/setdescription` to @BotFather
    - Select your test bot
    - Set: "TEST - Beer ordering bot for UBBC (Test Environment)"

3. **Set bot description:**
    - Send `/setdescription` to @BotFather
    - Select your test bot
    - Set: "TEST - Beer ordering bot for UBBC (Test Environment)"

4. **Add bot to test group:**
    - Create or use existing test group (e.g., "UBBC Test Group")
    - Add the test bot to the group
    - Make the bot an admin with permissions:
        - Delete messages
        - Restrict members
        - Ban users (new members who do not tap the welcome button are removed)
        - Pin messages
        - Manage video chats

### ✅Production Environment Setup

1. **Create production bot with @BotFather:**
    - Send `/newbot` to @BotFather
    - Choose production name (e.g., "UBBC Bot")
    - Choose production username (e.g., "ubbc_bot")
    - Save the bot token for Parameter Store

2. **Configure production bot:**
    - Send `/setdescription` to @BotFather
    - Select your production bot
    - Set: "Beer ordering bot for UBBC - Order craft beers"

3. **Set bot description:**
    - Send `/setdescription` to @BotFather
    - Select your production bot
    - Set: "Beer ordering bot for UBBC - Order craft beers"

4. **Add bot to production groups:**
    - Add the bot to UBBC main group/channel
    - Make the bot an admin with permissions:
        - Delete messages
        - Restrict members
        - Ban users (new members who do not tap the welcome button are removed)
        - Pin messages
        - Manage video chats
    - Consider adding to additional relevant groups (regional, special events)

## Deployment

1. ✅**Configure admin user ID:**

Edit `samconfig.toml` and replace `<YOUR_TELEGRAM_USER_ID>` with your Telegram user ID:

```toml
[test.deploy.parameters]
parameter_overrides = "Environment=test AdminUserId=YOUR_TELEGRAM_USER_ID"

[prod.deploy.parameters]
parameter_overrides = "Environment=prod AdminUserId=YOUR_TELEGRAM_USER_ID"
```

To find your Telegram user ID, send a message to @userinfobot on Telegram.

2. ✅**Store bot tokens in Parameter Store:**
2. ✅**Store bot tokens in Parameter Store:**

```bash
# For test environment (use token from test bot creation)
aws ssm put-parameter \
    --name "/ubbc-bot/test/telegram-bot-token" \
    --value "YOUR_TEST_BOT_TOKEN" \
    --type "SecureString"

# For production environment (use token from production bot creation)
aws ssm put-parameter \
    --name "/ubbc-bot/prod/telegram-bot-token" \
    --value "YOUR_PROD_BOT_TOKEN" \
    --type "SecureString"
```

The webhook secret (`/ubbc-bot/{environment}/telegram-webhook-secret`) is generated automatically by `deploy.sh` on
first deploy and passed to Telegram as `secret_token`. The webhook Lambda rejects (403) every request without a matching
`X-Telegram-Bot-Api-Secret-Token` header. To rotate it, delete the parameter and redeploy.

3. ✅**Deploy to test environment:**

```bash
./deploy.sh test
```

4. **Deploy to production:**

```bash
./deploy.sh prod
```

*Note: The deployment script automatically sets the Telegram webhook and configures the bot's command menus (see "Bot
Commands"). It runs the test suite first for `prod` only (a failure aborts the deployment); `test` deploys without
it.*

## Post-Deployment Verification

### Test Environment Verification

1. **Test bot functionality:**
    - Send `/start` to verify registration (both private and group)
    - Admin: Use `/setup_test_data` to create test data
    - Verify all messages are prefixed with "TEST - "
    - Test group functionality: orders, announcements

### Production Environment Verification

1. **Production verification:**
    - Send `/start` to verify registration (both private and group)
    - Admin: Add real suppliers
    - Verify messages have NO "TEST - " prefix
    - Test complete order flow in production groups
    - Verify admin permissions work correctly

### ✅Webhook Verification

After deployment, verify webhook is active:

```bash
# Check webhook status
curl "https://api.telegram.org/botYOUR_BOT_TOKEN/getWebhookInfo"
```

Expected response should show:

- `"url"`: Your API Gateway endpoint
- `"has_custom_certificate"`: false
- `"pending_update_count"`: 0

## Bot Commands

The commands Telegram suggests (the menu behind the `/` button) are set up by `setup-commands.sh`, which `deploy.sh`
runs. There are three menus, so Telegram only suggests what works where:

| Menu | Shown in | Contains |
|------|----------|----------|
| `group` | group chats | only what works in a group (`/fomo`) |
| `customer` | private chats (and the default) | the customer commands |
| `admin` | the private chat of the admin only | the customer commands and every admin command |

The menus and their descriptions are in `telegram-commands.json`. After changing it, run `./setup-commands.sh test` (or
`prod`); `DRY_RUN=1 ./setup-commands.sh test` prints the Telegram calls without making them. Tests check that the menus
only suggest commands the bot has, that customers and groups are never offered admin commands, and that the admin menu
has every admin command.

### Admin Commands

- `/admin` - Admin panel with buttons for all admin functions
- `/help [section]` - Show help for specific section (general, orders, suppliers, offers, users, delivery, import,
  system)
- `/setup_test_data` - Setup test data (test environment only)
- `/create_supplier <name>` - Register new supplier
- `/archive_supplier <name>` - Archive supplier (no longer available for new offers)
- `/list_suppliers [active|retired|all]` - View suppliers by status (default: active, paginated)
- `/update_supplier <name>` - Edit supplier details with inline keyboard
- `/update_supplier_name <supplier_id> <new_name>` - Update supplier name
- `/update_supplier_contact <supplier_id> <email>` - Update supplier contact email
- `/update_supplier_full_name <supplier_id> <new_name>` - Update supplier full name
- `/create_offer <supplier_name> <name> <price> <box_size>` - Create draft beer offer
- `/instant_order <supplier> <name> <price> <customer> [box_size]` - Create an offer, a delivered box and the first
  order at once (box size 1 to 6, default 1; quote a supplier, name or customer with spaces, see "Instant Orders")
- `/view_offer <offer_id>` - View and edit offer details
- `/update_offer_name <offer_id> <new_name>` - Update offer name
- `/update_offer_price <offer_id> <new_price>` - Update offer price
- `/update_offer_description <offer_id> <description>` - Update offer description
- `/publish_offer <offer_id>` - Publish draft offer and announce to customers. Before the announcement every matching
  BIN rule buys (at most 3 per customer, oldest rule first, no cap on the total: boxes are added as needed), except
  for customers left out in the draft; the customers are told, the admin gets one summary (also of customers who are
  not approved: they buy nothing, and of those left out), and the group reads about the buys after the offer. A
  customer left out gets a message with an order button after the announcement, to order it themselves
- `/cancel_offer <offer_id>` - Cancel offer and all related orders (button confirmation)
- `/delete_offer <offer_id>` - Delete completed or inactive offer from database
- `/create_box <offer_id>` - Add single box to offer (updates sold out offers to active)
- `/delete_box <box_id>` - Delete an empty box that is not ordered at the wholesaler yet (open or full). The id may be
  the short id from `/list_boxes` (the start of the id, at least 8 characters), as long as only one box starts with
  it; otherwise the answer lists the matching boxes (the first 10, and how many more). Refused for a box with orders
  in it, an ordered box (use `/process_delivery` → cancelled), a delivered box, and a box of a completed, inactive or
  split offer
- `/list_boxes [<offer_id>|active|ordered|full|delivered|all|help]` - View box status and capacity (paginated with
  enhanced navigation)
- `/offer_overview` - The active offers as one list to edit and pin in the group, sent to the admin only (also the 📌 button in the Offers section of `/admin`). The offers are grouped by the style in parentheses in their name (`STYLE_GROUPS` in `services/offer_overview.py`; several styles are separated by `/`, the first decides; no known style: OVERIG), lowest offer number first. The intro and the group headings are bold; each line has the offer number (bold, a link to the offer), the name (bold), the price, and in parentheses how many can still be ordered (the room left in its boxes; nothing when it has no box yet or the next order opens a new one)
- `/bottle [<offer_id> ...]` - What the beer of an offer comes in: can or bottle. Every offer is a can unless set
  otherwise (also an offer stored before packaging existed). An offer created or renamed with 75cl or 37,5cl in its
  name (also 37.5cl, 75 cl) becomes a bottle; a new name without one does not change it back. Without IDs: the
  newest 10 offers with their packaging, a button per offer to set it to bottle (🍾) or back to can (🥫), and one to
  set all of them to bottle. With IDs (separated by spaces or commas): set those offers to bottle. Every change is
  confirmed in a message that stays in the chat, with the ID and name of each offer changed (one line for one offer).
  The order export has the packaging too (a Verpakking column at the end of the pick list, `packaging` at the end of
  the full export)
- `/audit_offer <offer_id>` - Audit offer capacity vs orders
- `/refill_boxes <offer_id> [force]` - After cancellations, move pending orders from later boxes into the room of
  earlier ones (boxes not yet ordered) and remove the boxes that end up empty; shows the moves first (button
  confirmation). With `force` also ordered orders between boxes that are ordered at the wholesaler; those boxes keep
  their status and stay, also when they end up empty. Without `force`, the answer says when `force` would move something
- `/process_wholesale <offer_id>` - Start wholesale ordering process (button confirmation)
- `/create_order_for <customer> <offer_id> [quantity]` - Place order for a customer (20-unit admin limit, alias:
  /order_for); the customer may be several words (`richa d 1150`) or quoted (`"richa d" 1150`)
- `/bin_for <customer> <rule> [note: <text>]` - Add a BIN rule for an approved customer or a guest (customer as in
  `/order_for`; when more than one matches, a button per customer to choose from). The rule as in `/bin_add`,
  quantity 1 to 3; everything after `note:` is the note, which the customer sees in `/bin`. The only way a guest gets
  a rule. The customer is told (not a guest)
- `/bins [customer]` - All BIN rules grouped by customer, or those of one customer, with the notes and a 🗑 per rule
  (paginated, also the BIN button in the Users section of `/admin`; more than one matching customer: a button per
  customer). The customer is told when the admin removes one of their rules. After a 🗑 the same list comes back
  (that customer's rules, or all) at the same page, or the last one; ⏮️ ◀️ ▶️ ⏭️ and page numbers replace the list
  instead of adding a message
- `/feedback [all]` - The open bug reports (`/bug`) and ideas (`/idea`) of customers, newest first, 4 per page, each
  with the customer, the time and the text (escaped) (also the 💬 button in the Users section of `/admin`). Each open
  one has three buttons: ✅ done (closed, the customer is thanked), 🚫 rejected (closed, the customer is told it will
  not be done) and 🗑 delete (permanent and silent). The customer's message quotes the start of their text (100
  characters) in their own language; closing is a conditional write, so a second tap tells nobody again. Closed ones
  stay until deleted: `/feedback all` lists them too, marked ✅ or 🚫, with only the 🗑. The admin gets a message with
  every new report or idea; the admin's own are not announced, and the admin is not told when closing their own
- `/bin_test <offer_id>` - Which BIN rules match an offer and how many each customer would buy, without ordering (any
  offer status; a customer who is not approved is marked: nothing is bought for them)
- `/cancel_order <order_id>` - Cancel customer order (button confirmation; alias: /co)
- `/list_user_orders <username>` - View orders for specific user (alias: /luo)
- `/list_offer_orders <offer_id>` - View all orders for specific offer (alias: /loo)
- `/export_orders [active|cancelled|ordered|ready_for_labeling|labeling_completed|awaiting_payment|completed|all|full]` - Download CSV of all orders (default: active, full exports all fields). The file is always sent to the admin's private chat, also when requested in a group, and is deleted from the chat one hour after it was sent (see "Export expiry" below). `/erl` is short for `/export_orders ready_for_labeling`
- `/list_pending` - View users awaiting approval (paginated with approve/reject buttons)
- `/list_users` - View all customers (paginated with status filtering)
- `/create_guest <first_name> [last_name] [contact]` - Add guest user (non-Telegram)
- `/list_guests` - View all guest users (paginated)
- `/credit <customer> <amount> [reason]` - Issue credit to a customer; a negative amount (with a reason) charges a debt.
  The customer may be several words (`/credit frank k 17.40`: the first number is the amount) or quoted
  (`/credit "frank 2" 5`)
- `/list_credits` - Every customer whose balance is not zero: the credit (highest first) and the negative balances, the customers who owe money (most negative first), each part with its total; paginated, also the "Tegoeden" button in the Users section of `/admin`
- `/approve_user <name_or_username>` - Approve user
- `/reject_user <name_or_username>` - Reject user
- `/user_status <name_or_username>` - Check user status
- `/update_user <username|customer_id> <new_first_name> [new_last_name]` - Update customer name (customer_id may be a partial UUID of 8+ characters, like order IDs). The edit screen also changes the status (approved, pending, rejected), so a rejected customer can be approved again. Taking the approval from a customer with orders that are not paid or cancelled (also with `/reject_user`) first shows a warning and needs a confirmation: without approval those orders get no delivery overview, payment or reminder. Without open orders no confirmation is asked (alias: /uu)
- `/update_user_first_name <customer_id> <new_first_name>` - Update customer first name
- `/update_user_last_name <customer_id> <new_last_name>` - Update customer last name
- `/delete_user <username|customer_id>` - Delete a customer record (right to be forgotten), and the customer's BIN rules, bug reports and ideas. Refused while the customer has orders that are not completed or cancelled (not yet delivered and/or unpaid) or a non-zero credit balance. Orders, credit transactions and purchase history are kept
- `/export_user_data <username|customer_id>` - Build the personal data export (zip with JSON, see "Personal Data Export") of a customer for an access request. Sent to the admin's private chat, not limited to once a month, and removed after an hour
- `/clear_data_export <username|customer_id>` - Clear a customer's last data export time so they can use `/my_data` again before the 30 days are over (the customer's own data and past exports are untouched)
- `/remove_pause <username|customer_id>` - End a customer's pause (`/pause`) early. Only paused customers match the
  name; with more than one, pick from the list. After a confirmation the customer can order again and is told
- `/list_pause` - The paused customers, the first to end on top: name, username and short ID, until when, the days
  left and what their BIN rules do (subscriptions with ABO still buy, the others buy nothing). A ▶️ button per
  customer ends the pause after a confirmation. You get a ⚠️ message whenever a customer pauses
- `/process_delivery` - Process wholesale deliveries and manage delivery status
- `/revert_delivery <offer_id>` - Set a delivery that did not really arrive (wrong product) back to waiting for the
  wholesaler: the delivered boxes and their ready-for-labeling or labeled orders become ordered again (nothing
  received), the offer active or sold out. After a confirmation, in one write; refused once a payment was requested.
  Customers are not messaged
- `/split_offer <offer_id>` - An offer that is delivered and paid in two parts: after a preview and a confirmation, a
  copy is made with the same customers (its orders cost €0 until the split is finished). See "Splitting an offer"
- `/move_boxes <offer_id> <count>` - Not everything of an offer was delivered: after a preview and a confirmation, the
  last `<count>` ordered boxes, with their orders, go to a copy. Finish the split before processing both offers in
  `/process_delivery` as delivered in full, or customers are also told about the same shortfall. See "Splitting an
  offer"
- `/process_labeling` - Complete labeling process for delivered orders
- `/send_delivery_overviews` - Send delivery overviews to customers
- `/process_payment` - Mark customers as paid: ✓ pays all their open orders, 💶 asks for the amount received and pays
  the oldest open orders that add up to it exactly (see "Partial Payments")
- `/list_open_payments` - Customers with unpaid orders: open total, number of orders and age of the oldest, oldest first
- `/send_payment_reminder` - Send payment reminder to customers awaiting payment
- `/failed_notifications` - Labeled orders without a delivery overview yet (an overview that could not be delivered
  is reported when it is sent)
- `/offer_status <offer_id> import` - Change offer status to import (for import workflow)
- `/import_orders` - Import orders from CSV file. If a name on any line matches more than one customer, the whole file is refused and the colliding lines are listed (use the full username or the customer ID, 8+ characters)
- `/finalize_import <offer_id>` - Finalize imported offer
- `/delete_old_orders` - Delete cancelled and completed orders older than 7 days
- `/delete_cancelled_orders` - Delete all cancelled orders from database
- `/delete_completed_orders` - Delete all completed orders from database
- `/audit_orders` - Audit orders - add update_date to orders missing it
- `/report_top_customers [period] [anon]` - Top 10 customers by amount paid in the period; with `anon` made-up names instead of the real ones (see "Purchase Reports")
- `/report_sales_by_period [period] [day|week|month|weekday] [paid]` - Number and value of the orders placed per day, week, month or day of the week (default: month); with `paid` the payments received instead
- `/report_customer <username|customer_id> [period]` - What one customer paid per month in the period, and the amount of their orders that are not paid yet
- `/cancel` - Cancel pending operation (e.g., text input prompts)

### Customer Commands

- `/start` - Register and view help
- `/help [section]` - Show help for specific section (general, orders)
- `/cancel` - Cancel pending operation (e.g., text input prompts)
- `/fomo` - View active offers you haven't ordered yet
- `/create_order <offer_id> [quantity]` - Place order (alias: /order)
- `/confirm_order <offer_id> <quantity>` - Confirm duplicate order
- `/list_my_orders [id]` - View personal orders (alias: /my_orders)
- `/list_offers` - View available offers; `/list_offers sold_out` lists every sold-out offer
- `/view_offer <offer_id>` - View detailed offer information
- `/payment_info` - View payment details for pending orders
- `/subscribe` - Subscribe to new offer notifications
- `/unsubscribe` - Unsubscribe from offer notifications
- `/delete_cancelled_orders` - Delete all cancelled orders from personal register
- `/delete_completed_orders` - Delete all completed orders from personal register
- `/changelog` - View bot updates and feature changes
- `/my_data` - Download all data the bot stores about you as a zip with JSON files (approved users, once per 30 days, see "Personal Data Export")
- `/bin` - Your BIN rules ("buy it now"), 10 per page: quantity, the rule, "added by the admin" and the admin's note
  where so, each with a 🗑 button that removes it (only your own rule) and shows the same page again
- `/bin_add [<n>x] <word> … [style:<style>,…] [not:<word, style or size>,…] [price:<max>]` - Add a BIN rule: every
  offer published later whose name matches is bought for you before it is announced (quantity 1 to 3, a size such as
  `33cl` or `2x33cl` narrows it down, `*` at the start or end of a word, style or `not:` entry; an offer with several
  styles (`/`, or a prefix: `(BA)STOUT` is a bastout and a stout) holds several beers and only matches when `style:`
  covers every one of them). The answer gives the rule as understood and which of the last 20 published offers it
  would have bought. Without a rule: the examples.
  The admin gets a notice of every rule a customer adds (`/bin_add`) or removes (🗑) themselves
- `/bug <text>` - Report something that does not work; `/idea <text>` - Suggest something new. Saved for the admin
  (table `feedback`) and sent to the admin; customers cannot read them back. Control and invisible formatting
  characters are removed, at most 800 characters and 5 per customer per 24 hours (the admin has no limit); the text is
  escaped wherever it is displayed and never logged. In the `/my_data` export (`feedback.json`) and deleted with the
  customer
- `/bin_help` - A link to the BIN help page (`GET /bin-help`, in Dutch, served like the privacy statement; source
  `src/handlers/api/resources/bin_help.md`). `/bin`, the `/bin_add` examples and its errors end with the link too
- `/pause <days>` - Stop yourself from ordering for 1 to 30 days, after a confirmation (answered in the private chat;
  the button only works for the customer who asked). Until then every order is refused (command, button, deep link)
  and your BIN rules buy nothing; they are also left out of the BIN section of a draft and of `/bin_test`. A rule
  for a subscription (`style:abo` or the word `abo` in the rule, or ABO as a word in its note) still buys an offer
  with `(ABO)` explicitly in its name. A new `/pause` can only make a running pause longer; only the admin ends it
  early (`/remove_pause`). The admin is told of every pause.
  Orders the admin places for you (`/create_order_for`, an import) are not stopped

## Static Analysis

CI runs ruff, mypy, bandit and pip-audit on every pull request, and GitHub's
CodeQL default setup scans the code. To run the first four locally:

```bash
pip install -r src/requirements.txt -r tests/requirements.txt
scripts/static-analysis.sh
```

See [docs/static-analysis.md](docs/static-analysis.md) for details.

## Architecture

- **API Gateway**: Webhook endpoint
- **Lambda**: Bot logic and command processing
- **DynamoDB**: Data storage (offers, orders, customers, boxes, suppliers, notifications)
- **S3**: Image storage for offer photos
- **Parameter Store**: Secure token storage

## Features

### New Group Members

- **Why**: keep spam accounts out of the UBBC group.
- **How**: when someone joins the group (`DEFAULT_GROUP_ID`), the bot welcomes them there in Dutch with a button ("✋ Ik
  ben een mens"). Whoever does not tap it within 2 minutes is banned from the group (removed and blocked),
  with all their messages in the group; the welcome message is deleted, and so is their customer record (with
  their BIN rules and feedback, as `/delete_user` does) unless they have open orders or credit. The admin gets a
  message either way.
- **Not checked**: the admin, members the admin added, and approved customers who rejoin. Only the member
  themselves (or the admin) can tap the button. A member is registered as a customer (and the admin asked to
  approve them) once they have tapped it; until then, their messages to the bot in the group are ignored.
- **Needs**: the bot is an admin of the group with the rights to ban users and delete messages.
- **How it works**: the webhook stores the member in `pending-members` and creates a one-time EventBridge Scheduler
  schedule (`ubbc-bot-{env}-member-…`) that calls the `member-check` Lambda 2 minutes later and then deletes itself
  (`ActionAfterCompletion: DELETE`). The Lambda removes whoever is still pending (`services/member_gate.py`). A member
  who tapped in time is not affected: the check finds nothing to do. Nothing polls, so nothing runs or costs anything
  while nobody joins (the first 14 million Scheduler invocations a month are free).

### Personal Data Export

- **Why**: customers have the right to a copy of their data (right of access and data portability).
- **How**: an approved customer sends `/my_data` to the bot. The webhook claims the monthly slot and starts the
  `DataExporter` Lambda asynchronously. The Lambda builds a zip with `profile.json`, `orders.json`, `credit.json`,
  `purchase_history.json`, `bin_rules.json` (the BIN rules, with the admin's notes), `feedback.json` (the bug reports
  and ideas the customer sent) and a `README.txt` (Dutch or
  English, following the customer's language) and sends it to the
  customer's private chat, whatever chat the command came from.
- **Once per 30 days**: the time of the last export is stored on the customer record (`last_data_export_at`). The slot is
  claimed with one conditional DynamoDB update, so two quick requests cannot both succeed. If the export fails, the claim
  is released again, so a failure does not use up the month. A refused request shows the date it is possible again.
- **Only the customer's own data**: other customers' data is not included, and the administrator behind a credit
  transaction (`created_by`) is left out. Amounts are text with two decimals, dates are UTC.
- **Expiry**: the sent file is tracked and deleted after an hour, exactly like the admin order exports (see "Export
  Expiry"). Customers should save the file first.
- **Lookup by customer**: purchase history is read through the `customer-index` on the order history table. Adding that
  index is the only table change; DynamoDB builds it for the existing rows on the first deploy. Until that backfill has
  finished the index cannot be read ("Cannot read from backfilling global secondary index"): an export then fails with
  an error message and does not count towards the monthly limit. Wait for the index to become ACTIVE before announcing
  `/my_data`.
- **Never incomplete**: every source (orders, credit balance, credit transactions, purchase history, BIN rules) must be read
  successfully. A failed read fails the whole export instead of leaving that part out.
- **Not included**: data Telegram keeps itself, technical logs (7 days) and short-lived message tracking records.

### Purchase Reports

- **What**: three read-only admin commands on the order history table (purchase analytics events), also as buttons for
  the current year in the Reports section of `/admin`:
  - `/report_top_customers` ranks customers by the sum of their `PAYMENT_RECEIVED` events (top 10, with the total, the
    number of customers and the share of the total paid by the top 10). With `anon` (or `anoniem`) every customer,
    deleted ones included, gets a made-up beer name from `ANON_NAMES` (`services/reporting.py`), drawn at random each
    time and never twice in one report.
  - `/report_sales_by_period` counts `ORDER_CREATED` events (or `PAYMENT_RECEIVED` with `paid`) and sums their amount
    per day, ISO week or month, with a bar per period and the best period. With `weekday` it shows seven rows, Monday
    to Sunday: the count, the amount and the average per occurrence of that weekday in the period (a period with five
    Mondays and four Sundays divides Monday by 5 and Sunday by 4); the bar follows the average, and the footer names
    the best weekday by average.
  - `/report_customer` shows a customer's payments per month, and the open order amount: the sum of `total_price` of
    their orders in the orders table that are not `completed` or `cancelled`. That amount is the current state, not
    limited to the period; the history table cannot show it, because cancellations are not recorded there.
- **Excluded customers**: the orders and payments of the customers in `EXCLUDED_CUSTOMER_IDS` (`services/reporting.py`)
  are left out of `/report_top_customers` and `/report_sales_by_period`, totals included. `/report_customer` still
  shows them.
- **Period**: `YYYY` is that calendar year, `YYYY-MM-DD` runs from that date until now, `YYYY-MM-DD YYYY-MM-DD` from the
  earlier through the later date (both whole days, in any order). Without a period: this year until now. A period
  never runs past now. Days, weeks and months are in Dutch time (Europe/Amsterdam); the stored times are UTC.
- **Names**: the history table holds only the pseudonymous `customer_id`. Names are looked up when the report is shown,
  in the public format of the group notification ("Firstname L", else the username), never with the full last name. A
  customer whose record was deleted shows as `✗` with the first 8 characters of the customer ID.
- **Indexes**: the reports use the existing `event-time-index` (event type and time) and `customer-index` (customer
  and time) of the order history table, and the `customer-index` of the orders table. No table change is needed.
- **Long reports** (for example per day over a year) are split over several messages. Periods without sales are shown
  as a dash, except when there would be more than 62 rows; then only the periods with sales are listed.

### Instant Orders

- **What**: `/instant_order` sells beer the admin already has. One write creates the offer, a box that is already
  `delivered` and holds one unit, and the customer's order (`ready_for_labeling`, placed by the admin). The customer is
  told as for `/order_for`; a guest gets nothing.
- **Box size 1**: the offer is `sold_out` at once and nothing is posted in the group.
- **Box size 2 to 6**: the offer is `active` and gets one group announcement with the order buttons (no subscriber
  messages, no customer name). Later orders go straight to `ready_for_labeling` in the same box; the order that fills
  it sells the offer out and edits the announcement. The admin can add orders with `/order_for`.
- **Input**: `/instant_order DeMolen Tripel 3.50 Jan 4`, or with quotes (straight or curly):
  `/instant_order "De Molen" "Hel & Verdoemenis" 4.50 "Jan Jansen"`. Only approved customers are matched; more than
  one match shows a list to pick from.
- **Afterwards** the offer is an ordinary offer: labeling, the delivery overview and payment work as for any other.
  An offer with a delivered box that holds orders cannot be cancelled with `/cancel_offer`.

### Partial Payments

- **What**: a customer who pays part of what is open. In `/process_payment` the 💶 button next to a customer asks for
  the amount received (`40`, `40,50`, `€40.50`; at most 10 000).
- **Whole orders only**: the bot looks for the set of open orders whose amounts due (price minus credit applied) add up
  to exactly that amount. When several sets do, the one with the oldest order wins (oldest: open the longest), then
  the next oldest. Orders with nothing due are settled along. No credit is involved: an amount that matches no set is
  not booked, and the closest total is shown.
- **Confirmation**: the proposal lists the orders and what stays open. The confirm button carries no stored state; the
  bot searches again and pays only when the same orders come out, so an order that changed in between, or a second
  tap, changes nothing. Each order is set to paid only while it still awaits payment, with its `PAYMENT_RECEIVED`
  event (amount: the order's price, as for "pay everything").
- **The customer** is told from the admin account what was received and what is still to pay (guests get nothing).
- **Limits**: more than 150 open orders, or more than €100 000 open, cannot be searched; pay those with ✓ or
  `/edit_order`.

### Splitting an Offer

Design: `docs/offer-split-design.md`. Two situations after an offer was ordered at the wholesaler:

- **Delivered in two parts** (`/split_offer <offer_id>`): a copy is made with the same customers; every customer gets
  both parts in the same quantity. The copies of the orders cost €0 until the split is finished.
- **Not everything delivered** (`/move_boxes <offer_id> <count>`): the last `<count>` ordered boxes, with every order in
  them, go to a copy. The moved orders keep their price until the split is finished.
- **Conditions**: the offer is active or sold out, has no open or full box, at least one ordered box, and every order in
  its ordered boxes is still ordered. With `/move_boxes` both offers keep at least one ordered box. Earlier, delivered
  rounds of the offer stay where they are. The copy is written in one transaction (at most 100 items: with
  `/split_offer` 2 + 2 × (boxes + orders), with `/move_boxes` 2 + boxes + orders); a larger split is refused.
- **Split screen**: after confirming (or `/split_offer` / `/move_boxes` on an offer with a pending split) the screen
  shows both offers and, per customer, the old and the new total. ✏️ changes the name, price or description of either
  offer: the offer only, announcements are not updated. The copy is never published (no BIN, group or subscriber
  message) and gets its own copies of the images.
- **Finish**: every order of the split gets the price of its offer (refused once a payment was asked for one of them),
  and with "Finish and tell the customers" every customer whose name or total changes gets one message in their own
  language (guests get nothing). The admin gets a summary. A finish that is repeated after one that stopped halfway
  tells nobody, because the old amounts are no longer known.
- **Cancel**: until the finish began, and while nothing was delivered, the split can be undone in one transaction (the
  copy is removed, or the boxes go back). Changes to name, price and description stay. Customers are not told.
- **While pending**: neither offer takes new orders, and the delivery overview (payment request) leaves their orders
  out. Delivering and labeling work as usual.

### Export Expiry

- **Why**: an order export contains customer data and should not stay in the chat history.
- **How**: every export sent by `/export_orders` is tracked in the notifications table (`kind` `export`, `offer_id` 0)
  with an expiry one hour after it was sent. When it has expired the message is deleted from the chat.
- **Event-based, no scheduler**: expired exports are cleared whenever one of these happens: a new export, an offer
  publish or announcement (including import finalization), an offer message sync, or any update from the admin. The
  sweep runs at most once a minute per warm Lambda container. An export is therefore removed at the first of those
  events after the hour has passed, not exactly at the hour.
- **Limits**: Telegram only lets a bot delete messages younger than 48 hours; an older export is dropped from tracking
  and has to be removed by hand. Files the admin already downloaded stay on the admin's devices.
- **Recommended**: set the chat auto-delete timer in the private chat with the bot (chat menu, "Auto-delete"). Only the
  user can set it, not the bot. It removes anything that the event-based sweep has not cleared yet.

### Enhanced Wholesale Delivery

- **Complete Delivery Button**: Single-click option to mark all boxes in an offer as delivered with full quantities
- **Confirmation Dialog**: Safety confirmation before processing multiple boxes
- **Streamlined Workflow**: Reduces repetitive clicking for common full delivery scenarios
- **Individual Box Control**: Maintains granular control for partial deliveries and edge cases

### Enhanced Offer Management

- **Staged Publishing**: Create draft offers, add descriptions and images, then publish when ready
- **Rich Offer Display**: Offers include detailed descriptions and multiple images
- **Admin Preview**: Preview how offers will appear before publishing
- **Image Support**: Upload and manage multiple images per offer via S3 storage
- **Draft Status**: Draft offers visible only to admins until published

### Notification Management

- **Rich Notifications**: Offer announcements include images and descriptions
- **Live status updates**: When an offer sells out, is cancelled, or becomes available again, the group announcement and
  every subscriber DM are edited in place — a 🔴 (sold out) or ⛔ (cancelled) marker is added and the order buttons are
  removed/re-added accordingly (messages are never deleted)
- **Live content updates**: Editing an offer's name, price, or description re-renders the already-sent announcements to
  match
- **Group-first, then trickle**: The group message is edited first (one call, inline); subscriber DMs follow — inline
  for small lists, batched via the NotificationSender Lambda for large ones
- **Self-expiring tracking**: Each announcement's message id is tracked for 7 days (DynamoDB TTL) so edits stop chasing
  week-old offers; rows whose Telegram message is gone are pruned

### Order Management

- **5-unit customer limit**: Customers can order max 5 units per offer
- **20-unit admin limit**: Admins can place up to 20 units for customers via `/order_for`
- **Duplicate order confirmation**: Warns customers about existing orders before placing new ones
- **A request over several boxes**: an order stays in one box, so a request that does not fit in one box becomes one
  order per box (`services/order_allocation.py`). The boxes with room are filled first: delivered, then ordered, then
  open, each oldest first. The rest goes into as many new boxes of the box size as it needs, but only for an active
  or import offer none of whose boxes is ordered or delivered (room next to those is added with `/create_box`).
  What cannot be placed is not ordered: the customer (or, with `/order_for`, the admin) is told how many of the
  request could be ordered; with no room at all the offer is sold out. All orders, new boxes and box quantities of a
  request are one DynamoDB transaction that only succeeds while each box still has the room; when another request
  took it in between, the boxes are read again once. One confirmation and one group announcement per request. There
  is no limit per box size: a request is limited by the order limit above.
- **Sold out notifications**: Group notifications include "SOLD OUT" status when last item ordered

## Business Rules

- Box sizes: 1 to 6, 8, 9, 10, 12, 15, 16, 18, 20 and 24 units (`/instant_order`: 1 to 6)
- Auto-create new boxes when capacity reached (not once a box of the offer is ordered or delivered)
- Box status: open → full → ordered → delivered
- Admin access controlled via ADMIN_USER_ID environment variable

## Environment Management

- **Test**: All messages prefixed with "TEST - "
- **Production**: Clean messages
- Admin commands and admin button taps in a group are answered in the admin's private chat in both environments, so
  text prompts (edit contexts) only ever exist in, and are only read from, the private chat
- Environment-specific configuration via Parameter Store

## Resource Naming

All resources follow: `ubbc-bot-{environment}-{resource-type}`

Examples:

- `ubbc-bot-test-webhook-handler`
- `ubbc-bot-prod-customers`
- `ubbc-bot-test-123456789-images`

## Success Criteria ✓

- [x] Deploy via AWS SAM to test and production
- [x] Accept Telegram webhooks with validation
- [x] Admin commands for supplier and offer management
- [x] Customer order processing with validation
- [x] Box status and capacity tracking
- [x] Persistent DynamoDB storage
- [x] Admin access control via environment variable
- [x] Resource naming convention and tagging
- [x] Environment-specific configuration
- [x] Order cancellation with inventory correction and customer notification
- [x] Notification message cleanup for sold out and cancelled offers
- [x] Order limits and duplicate order handling
- [x] Sold out status in group notifications