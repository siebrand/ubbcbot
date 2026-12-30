from typing import Any

from handlers.base_handler import BaseHandler


class ChangelogCommands(BaseHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.changelog_entries = [
            {
                "title": "From 2026-12-01",
                "content": """<b>User-Facing Updates</b>
• <b>Offers Delivered in Parts</b> - When an offer you ordered is delivered in two parts, or not all of it arrived, the admin can split it in two offers. You get one message with what you had, what you have now and the new total
• <b>New: /pause</b> - Take a break from ordering: <code>/pause &lt;days&gt;</code> (1 to 30) stops every order of yours, also your BIN rules (except a subscription), after you confirm. A new pause can only make it longer; only the admin can end it early

<b>Admin-Facing Updates</b>
• <b>New /remove_pause Command</b> - End a customer's pause early: <code>/remove_pause &lt;customer&gt;</code> matches only paused customers (a button each when there are several) and asks for a confirmation; the customer is told. You get a ⚠️ message for every pause, and <code>/list_pause</code> lists the paused customers: until when, the days left and what their BIN rules do, with a button to end each pause. A paused customer's BIN rules are not shown in the draft or <code>/bin_test</code> and buy nothing, except a subscription: a rule with ABO in it (<code>style:abo</code>) or in its note still buys an offer with (ABO) in its name
• <b>/process_delivery: a Box Without Orders</b> - An ordered box with no orders left in it (all cancelled, or moved with /refill_boxes force) can be handled: Cancel removes it (it does not come), Full Delivery delivers it (its room can be ordered at once), Delayed keeps it ordered. The box buttons count only the ordered units, without cancelled orders
• <b>/refill_boxes … force</b> - <code>/refill_boxes &lt;offer&gt; force</code> also refills boxes that are already ordered at the wholesaler, with their ordered orders; those boxes stay, also when empty. Without force, the answer says when force would move something
• <b>Short Admin Commands</b> - <code>/erl</code> (<code>/export_orders ready_for_labeling</code>), <code>/luo</code> (<code>/list_user_orders</code>), <code>/loo</code> (<code>/list_offer_orders</code>), <code>/co</code> (<code>/cancel_order</code>) and <code>/uu</code> (<code>/update_user</code>) do the same as the long command
• <b>Can or Bottle</b> - Every offer has a packaging: can (the default, also for older offers) or bottle. <code>/bottle</code> lists the newest 10 offers with a button each to set it to bottle or back to can, and one to set them all to bottle; <code>/bottle 101 102 103</code> sets those offers to bottle. The order export has the packaging too: a Verpakking column in the pick list, packaging in the full export
• <b>First Name in the Pick List</b> - The pick list has a Voornaam column after Naam, so the delivery labels write a first name of several words in full (Henk Jan E)
• <b>New /delete_box Command</b> - <code>/delete_box &lt;box_id&gt;</code> deletes an empty box that is not ordered at the wholesaler yet. The short id from /list_boxes (at least 8 characters) is enough; when more boxes start with it, you get the first ten and how many more
• <b>/order_for up to 20</b> - The admin can order up to 20 units of an offer for one customer (was 10)
• <b>/credit for Names of Several Words</b> - <code>/credit frank k 17.40</code> works: the customer runs up to the first number, which is the amount. A name with a number in it goes between quotes: <code>/credit "frank 2" 5</code>
• <b>Better /bins Pages</b> - After removing a rule you see the same list again (that customer's rules, or all) at the same page; pages replace the list instead of adding messages, with buttons for the first and last page
• <b>New /split_offer and /move_boxes Commands</b> - Split an offer that is delivered in two parts (a copy with the same customers), or move the last ordered boxes of an offer that was not delivered in full to a copy. After a preview, a split screen shows both offers and every customer's old and new total; change the name, price and description of both, then finish (with or without telling the customers) or cancel. Until it is finished neither offer takes orders and the payment request leaves them out. Finish a /move_boxes split before /process_delivery""",
            },
            {
                "title": "Up to 2026-12-01",
                "content": """<b>User-Facing Updates</b>
• <b>New: BIN (buy it now)</b> - Tell the bot which beers you always want, and it orders every new offer that matches before the offer is announced: <code>/bin_add 2x folkingebrew style:ipa</code>. Rules look at the offer name (words, sizes such as <code>33cl</code>, <code>style:</code>, <code>not:</code>, <code>price:</code> and <code>*</code>), buy at most 3 units each, and the oldest rule is ordered first. An offer with several styles (IPA / DIPA / TIPA, or (BA)STOUT: a bastout and a stout) only matches when <code>style:</code> covers all of them. A match is a purchase: BIN orders are final. You get a message for every buy
• <b>Your Rules</b> - <code>/bin</code> lists your rules, 10 per page, with a 🗑 button to remove one; <code>/bin_add</code> shows how the bot understood a new rule and which recent offers it would have bought. <code>/bin_help</code> links to the explanation, with examples
• <b>Your Data</b> - Your BIN rules are in your <code>/my_data</code> export and are removed with your account; the privacy statement explains how they are used
• <b>New: /bug and /idea</b> - Report a bug or send an idea to the admin. You are also told when the admin adds or removes a BIN rule of yours
• <b>Shorter Order Confirmations</b> - Your own order, and an order the admin placed for you, are confirmed in one line: quantity, offer number, the name in bold, the amount and the order numbers
• <b>/fomo by Style</b> - <code>/fomo</code> groups the offers you have not ordered yet by style (IPA and the like, smoothie/sour, dark, spontaneous/mixed fermentation, other), lowest offer number first; a long list comes in several messages

<b>Admin-Facing Updates</b>
• <b>BIN for Customers and Guests</b> - <code>/bin_for &lt;customer&gt; &lt;rule&gt; [note: &lt;text&gt;]</code> adds a rule for a customer or guest, with a note the customer sees; <code>/bins [customer]</code> lists every rule with a 🗑 (also the BIN button in the Users section of <code>/admin</code>); <code>/bin_test &lt;offer_id&gt;</code> shows who would buy an offer, without ordering. You get a message whenever a customer adds or removes a rule themselves. Several matching customers: a button each
• <b>New /feedback Command</b> - Customers' bug reports and ideas: ✅ done or 🚫 rejected (the customer is told), 🗑 delete
• <b>BIN in the Draft</b> - A draft offer shows who BIN would buy it for; leave out one customer, or all of BIN, before publishing. Customers left out get a message with an order button, and your summary names them. Publishing buys the matches before the announcement and sends you one summary, also naming customers who are not approved (they buy nothing)
• <b>Your Own Orders Stay Quiet</b> - Orders for the admin's own account are no longer announced in the group
• <b>Publish Once</b> - Tapping publish twice no longer publishes an offer twice
• <b>New /offer_overview Command</b> - The active offers as one list to edit and pin in the group, grouped by style, each with its number (a link to the offer), name, price and the stock left; sent to you only, also the 📌 button in the Offers section of <code>/admin</code>
• <b>New /revert_delivery Command</b> - A delivery that did not really arrive (the wrong product) goes back to waiting for the wholesaler: its delivered boxes and their orders become ordered again with nothing received. After a confirmation, refused once a payment was requested; customers are not messaged
• <b>Delivery and Labeling Checklists</b> - Pages of at most 25 offers, so a supplier with many offers can be processed again; shorter rows with only the box count; the back button no longer leads to a supplier with nothing left
• <b>Delivery Fixes</b> - Only orders that are still ordered count when a box is delivered (not cancelled or already delivered ones), a box whose orders were all delivered can now be closed, and <code>/finalize_import</code> keeps delivered boxes delivered
• <b>Import Offers Stay Import</b> - <code>/order_for</code> on an import offer no longer makes it active or announces the order in the group; <code>/finalize_import</code> does that
• <b>Order For in One Line</b> - The <code>/order_for</code> confirmation has the same single order line under the customer's name
• <b>No Quotes in Offer Names</b> - Quotes at the start and end of a name are removed in <code>/create_offer</code>, <code>/update_offer_name</code> and <code>/instant_order</code>, whatever quote marks are used; existing names keep them until renamed""",
            },
            {
                "title": "Up to 2026-11-22",
                "content": """<b>User-Facing Updates</b>
• <b>Order What Is There</b> - If fewer units are left than you asked for, you get what is left and are told how many could be ordered; with nothing left the offer is sold out. You get one confirmation for the whole order
• <b>Partial Payments</b> - When you pay for some of your open orders, you get a message with what was received and what is still to pay
• <b>Later or Not at All</b> - You are told when wholesale units of your order come later, or not at all
• <b>Instant Offers</b> - A beer the admin already has can be ordered at once; the group post shows how many units are still available, and says "Prijs incl. eventueel statiegeld."
• <b>Shorter Help</b> - <code>/start</code> no longer lists the admin commands
• <b>All Your Order Numbers</b> - <code>/my_orders id</code> shows the number of every order on a combined line, not only the first

<b>Admin-Facing Updates</b>
• <b>Partial Payments</b> - In <code>/process_payment</code> the 💶 button asks for the amount a customer paid and proposes the oldest open orders that add up to it exactly; confirm to mark those paid. The new <code>/list_open_payments</code> shows who still has to pay, how much, and for how long
• <b>New /instant_order Command</b> - Sell beer you already have in one step: <code>/instant_order &lt;supplier&gt; &lt;name&gt; &lt;price&gt; &lt;customer&gt; [box_size]</code> creates the offer, a delivered box and the customer's order, ready for labeling. With a box size of 2 to 6 the offer is announced in the group and others can order the rest. Without arguments, or with the button in the Offers menu, the bot asks for each part in turn
• <b>New /list_credits Command</b> - Every customer with credit (highest first) or a negative balance (most negative first), each with its total; also the 💰 button in the Users section of <code>/admin</code>
• <b>Sales Per Weekday</b> - <code>/report_sales_by_period weekday</code> shows Monday to Sunday with the average per occurrence of each day; a button in the Reports section. The granularity words are <code>day</code>, <code>week</code>, <code>month</code> and <code>weekday</code> only
• <b>Checklists</b> - <code>/process_delivery</code> and <code>/process_labeling</code> let you tick several offers and process them at once
• <b>Customer Status</b> - The <code>/update_user</code> screen changes a customer's status, also for guests; <code>/reject_user</code> picks the right customer from the list and asks for a confirmation when there are open orders
• <b>Order For</b> - <code>/order_for</code> matches only approved customers, spreads a request over several boxes like a customer's order, and confirms in one message that says how many of the request could be ordered
• <b>Safer Cancelling and Editing</b> - An order is cancelled once, with its box in one write; an order ready for labeling can be cancelled, a delivered box is never reopened; <code>/edit_order</code> offers only statuses that keep the box and the money right, moves an order to another box in one write, and changes a price only while no payment is recorded (credit above a lowered price goes back to the balance); <code>/cancel_offer</code> cancels each order with its box, keeps boxes that still hold orders, and refuses an offer with delivered boxes
• <b>Money Fixes</b> - Credit is used once per delivery overview, delayed units are booked in, only the amount of the orders actually marked paid is confirmed, and payment links must be https
• <b>Your Language</b> - The payment, import and order screens follow the admin's language

<b>Behind the Scenes</b>
• <b>One Write Per Request</b> - All orders, new boxes and box quantities of one request are written in one transaction that only succeeds while each box still has the room, so two people ordering the last units at the same time never get more than there is
• <b>Box Status From the Real Quantity</b> - Full and open follow the quantity a box holds after each change, written only while it still applies""",
            },
            {
                "title": "Up to 2026-11-19",
                "content": """<b>User-Facing Updates</b>
• <b>Your Own Language</b> - <code>/start</code>, <code>/help</code>, <code>/list_offers</code>, <code>/view_offer</code> and the order buttons are now in the language you chose, as are the messages about an order that was cut or cancelled
• <b>Offer Messages Show Correctly</b> - Offer names with "&amp;" or formatting look the same in the first message you get and after every update, and an offer without a description no longer shows "None"
• <b>Unknown Filters</b> - <code>/list_offers</code> with a word it does not know now says so and points to <code>/list_offers help</code>
• <b>Room in the Box</b> - Orders cut or cancelled by wholesale processing give their units back to the box, so the offer shows the room it really has

<b>Admin-Facing Updates</b>
• <b>Report Options</b> - <code>/report_top_customers</code> shows the top 10's share of the total and has an <code>anon</code> switch (made-up beer names instead of customers); a few customers are left out of the top-customer and sales reports
• <b>Order For Works Again</b> - Placing an order for a customer no longer ends in an error: the order is announced in the group and you get your confirmation; guests are never messaged
• <b>Box Audit Fixed</b> - Cancelling the excess orders from <code>/audit_offer</code> works again
• <b>Missed Approvals</b> - You are told when a user could not be sent their approval
• <b>Edit Screen</b> - The edit screen of an offer is admin-only; <code>/view_offer &lt;id&gt; edit</code> shows the offer with its edit button
• <b>Translated Prompts and Buttons</b> - Delivery buttons, paging labels and the hints of the reason, payment link and quantity prompts are translated

<b>Behind the Scenes</b>
• <b>Complete Reads</b> - Every database scan and query now follows every page, so long lists are never cut off
• <b>Fewer Reads</b> - Box lists, workflow lookups and wholesale processing read the database far less often
• <b>Privacy and Secrets</b> - The bot token is masked in logs and failure reports, photo links are logged by host only, and errors no longer return their message text
• <b>Cleaner Code</b> - Typed answers to prompts go through one table, Bot API calls through one client, and wholesale processing is a tested plan with small steps""",
            },
            {
                "title": "Up to 2026-11-18",
                "content": """<b>Admin-Facing Updates</b>
• <b>New Purchase Reports</b> - <code>/report_top_customers</code> ranks customers by amount paid, <code>/report_sales_by_period</code> shows orders (or payments) per day, week or month with a bar per period, and <code>/report_customer</code> shows what one customer paid per month and the amount of their orders not paid yet. Each takes a year, a start date or two dates (default: this year), and the new Reports section of <code>/admin</code> has buttons for this year
• <b>Names in Reports</b> - Customers appear as "Firstname L", like in the group; a deleted customer shows as ✗ with the short customer ID

<b>Behind the Scenes</b>
• <b>Complete History Reads</b> - Reading the purchase history now follows every page, so long periods are never cut off""",
            },
            {
                "title": "Up to 2026-11-15",
                "content": """<b>User-Facing Updates</b>
• <b>New /my_data Command</b> - Download all the data the bot has about you as a zip with JSON files (profile, orders, credit, purchase history and a README). Available once every 30 days, sent to your private chat and removed again after about an hour, so save it first
• <b>Order Buttons in the Group</b> - Offer announcements in the group carry order buttons again; tapping one continues your order in your private chat, so the group itself stays quiet
• <b>Announcements Stay Accurate</b> - Announcements are now also updated when wholesale processing sells an offer out, when a new box reopens a sold-out offer, when an admin changes the status by hand, and after an audit; cancelled and completed offers no longer show order buttons
• <b>Privacy</b> - The privacy statement (<code>/privacy</code>) now explains how to request access and deletion of your data, and names, usernames and typed text are no longer written to the logs
• <b>Ordering in the Group</b> - Typing <code>/order</code> or <code>/confirm_order</code> in the group now sends you to the private chat, where the bot can answer you
• <b>Command Suggestions</b> - Typing <code>/</code> now suggests only what works: just <code>/fomo</code> in the group, and in a private chat the customer commands in alphabetical order

<b>Admin-Facing Updates</b>
• <b>New /delete_user Command</b> - Delete a customer record (right to be forgotten) after a confirmation. Refused while the customer has orders that are not delivered and paid, or a credit balance. Orders, credit transactions and purchase history are kept, without a name
• <b>New /export_user_data and /clear_data_export Commands</b> - Build the data export for a customer who asked by email (sent to you privately), and reset a customer's 30-day limit when needed
• <b>Customer ID Lookup</b> - <code>/update_user</code>, <code>/approve_user</code>, <code>/reject_user</code> and <code>/user_status</code> also accept a full or partial (8+ characters) customer ID, like order IDs
• <b>Private, Expiring Order Exports</b> - <code>/export_orders</code> now always sends the file to your private chat, also when asked in a group, and the file is removed from the chat again after about an hour
• <b>Safer Offer Texts</b> - Offer names and descriptions with HTML tags that Telegram does not support are rejected up front with a hint, instead of failing when the offer is announced
• <b>Clearer Admin Messages</b> - Customers without a name show as "Unknown" instead of "None", wholesale delivery buttons always give feedback, and a successful order update is no longer reported as failed
• <b>Buttons Fixed</b> - Tapping an order in the <code>/cancel_order</code> list works again, as do the <code>/list_boxes</code> page buttons, and <code>/list_guests</code> no longer fails
• <b>/test_user_message</b> - Finds a customer by name, username or customer ID (approved only) and always answers
• <b>/update_supplier_full_name</b> - Now also works as a typed command
• <b>Safer CSV Import</b> - If a name in the file fits more than one customer, the whole file is refused and those lines are listed with the matching customers; nothing is imported
• <b>Paging Fixed</b> - The next-page button of <code>/list_offers sold_out</code> works again
• <b>Admin Command Menu</b> - Typing <code>/</code> in your private chat with the bot now suggests every admin command, in alphabetical order

<b>Behind the Scenes</b>
• <b>Data Export Service</b> - A separate DataExporter function builds the exports, backed by a new customer index on the purchase history
• <b>Log Hygiene</b> - A central filter masks personal data in logs, and production logs only warnings and errors
• <b>Quality Checks</b> - CI now runs type checking (blocking), security scanning and dependency auditing next to the tests, and dependency and tool updates are automated
• <b>One Router, One Admin Check</b> - Every button and every typed command now goes through one router with a single admin check, and tests try each of them as every kind of user (admin, customer, not approved) in private chats and groups
• <b>Group Member Check</b> - The group analysis script lists unapproved group members through the admin account""",
            },
            {
                "title": "Up to 2026-11-06",
                "content": """<b>User-Facing Updates</b>
• <b>Offer Announcements Stay Up To Date</b> - When an offer sells out, is cancelled, or becomes available again, the announcement in the group and the one sent to you is updated automatically: a 🔴 marker appears for sold out, ⛔ for cancelled, and the order buttons are removed so you can't tap "order" on something that's gone
• <b>Live Price & Detail Changes</b> - If an admin updates an offer's name, price, or description, the already-sent announcements are refreshed to show the new information
• <b>Clearer Delivery & Payment Overviews</b> - Order lines in delivery overviews, payment reminders and <code>/payment_info</code> are now grouped per offer (multiple orders of the same beer become one line with the combined quantity and total), sorted alphabetically, and tagged with the offer id
• <b>New /privacy Command</b> - View the privacy statement as a nicely formatted message at any time

<b>Admin-Facing Updates</b>
• <b>New /edit_order Command</b> - Edit an existing order interactively: move it to another box, change its unit price (0 allowed for free items), or change its status, all via buttons with a confirmation step
• <b>A unit price of 0 (free) is now accepted when editing an order</b>

<b>Behind the Scenes</b>
• <b>Purchase Analytics</b> - Order history was reduced to purchase analytics events (order created / payment received), with transaction records retained for 8 years to meet fiscal retention, and the analytics tables slimmed down to a single index
• <b>Tighter Secret Access</b> - The Telegram session secret is now read only by the message sender
• <b>Reliability & Maintenance</b> - Removed an unused order status and dead code, and kept dependencies current with automated updates""",
            },
            {
                "title": "Up to 2026-11-01",
                "content": """<b>User-Facing Updates</b>
• <b>New /fomo Command</b> - See the active offers you haven't ordered yet; in the group it reacts 👍 and sends your list in a private chat
• <b>More Reliable Ordering</b> - Each order is now saved together with its box update in one atomic step, so a failed order can't leave the stock count out of sync
• <b>No Accidental Overfilling</b> - A box can no longer be pushed past capacity when several people order at the same moment
• <b>No Duplicate Orders on Retry</b> - If Telegram re-sends the same action after a hiccup, it's processed only once
• <b>Clearer Order Confirmations</b> - Improved confirmation messages when an admin orders on your behalf
• <b>Consistent Cancelled Status</b> - Cancelled orders now use a single, clearer status
• <b>Less Noise</b> - Trimmed overly verbose messages

<b>Admin-Facing Updates</b>
• <b>Faster Offer Editing</b> - The edit menu now opens immediately after creating an offer, with the draft view consolidated into one action menu
• <b>Bulk Offer Deletion</b> - <code>/delete_offer</code> now accepts multiple offer IDs at once
• <b>More Offer Status Options</b> - <code>/offer_status</code> now supports active, soldout and completed
• <b>Button-Based Payments</b> - <code>/process_payment</code> now shows customers as buttons, and the stale list message is cleared after marking someone paid
• <b>Accurate Wholesale Delivery</b> - Cancelled orders are excluded from wholesale delivery processing
• <b>Accurate Credit Balances</b> - Credit adjustments are applied atomically so simultaneous changes can't overwrite each other
• <b>Boxes in Order</b> - Boxes are now listed by creation time (oldest first)
• <b>Discounts Removed</b> - The unused, incomplete discount feature and its commands (<code>/create_discount</code>, <code>/cancel_discount</code>, <code>/view_discount</code>) and admin menu have been removed

<b>Behind the Scenes</b>
• <b>Security Hardening</b> - Incoming webhooks are verified as genuinely from Telegram, admin/approval checks are enforced on inline buttons, and image links are host-validated before use
• <b>Public Offers API</b> - New read-only <code>GET /offers</code> endpoint (1-hour cached) for listing active offers
• <b>Least-Privilege Access</b> - Tightened the bot's AWS permissions (logs and database scoped per function)
• <b>Reliability & Maintenance</b> - Warm-start reuse for faster handling, consistent error logging, pinned dependencies with automated updates, CI with automated testing and linting, and a cleaned-up codebase""",
            },
            {
                "title": "Up to 2026-04-01",
                "content": """<b>User-Facing Updates</b>
• <b>Fairer Offer Notifications</b> - Subscribers are now notified in random order when a new offer is published, so the same people are no longer always first
• <b>Order Notifications in Group</b> - Every order is now announced in the group chat, keeping everyone informed in real time

<b>Admin-Facing Updates</b>
• <b>Import Offer Orders</b> - Orders can now be placed on offers with IMPORT status, both by admins (<code>/order_for</code>) and via the customer order flow
• <b>Batch Payment Processing</b> - Payment link processing now uses batch DynamoDB operations, reducing execution time from ~30s to ~3-5s and fixing timeouts for large order sets
• <b>Guest User Message Safety</b> - Messages are no longer attempted to guest users without a Telegram account; admin is notified of any failures instead
• <b>Message Throttling</b> - Added 0.5s delay between message batches to stay within Telegram rate limits
• <b>Subscriber Management Consolidated</b> - <code>/list_subscribers</code> retired; subscribed users now shown in <code>/list_users subscribers</code> with a 🔔 indicator
• <b>Group Command Cleanup</b> - All bot commands removed from group chats; all interactions now happen in private chat
• <b>Payment Workflow Navigation</b> - Pagination position is preserved after processing a payment or sending a payment reminder
• <b>Payment Reminder in Workflow Menu</b> - <code>/send_payment_reminder</code> added to the workflow admin menu after process payment
• <b>Payment Notifications via Admin Account</b> - Payment received confirmations are now sent from the admin's personal account for consistency with delivery messages
• <b>Reliable Admin Messaging</b> - Fixed Telethon "entity not found" errors by resolving users before sending; improved error messages when admin has not interacted with a user
• <b>Concurrent Message Sending</b> - Admin messages now processed in batches of 5 to prevent Lambda timeouts for large deliveries
• <b>Order Export Enhancement</b> - Added location column (first 5 characters) to order export CSV for delivery planning
• <b>Box Cleanup on Offer Deletion</b> - All related boxes are now deleted when an offer is deleted, preventing orphaned data
• <b>Order Data Consistency</b> - <code>received_quantity</code> now correctly set on delivery; <code>OrderStatus</code> enum used consistently throughout order creation
• <b>Resilient Batch Updates</b> - A single failure in a batch order status update no longer aborts the remaining orders in the batch
• <b>User List Display Fix</b> - Removed double spaces in user list entries""",
            },
            {
                "title": "Up to 2026-01-21",
                "content": """<b>User-Facing Updates</b>
• <b>Payment Information Access</b> - New <code>/payment_info</code> command to view payment details for delivered orders
• <b>Enhanced Delivery Messages</b> - Improved HTML formatting with cleaner link previews and better readability
• <b>Better Order Status Display</b> - Added status emoji indicators in order lists for quick visual reference

<b>Admin-Facing Updates</b>
• <b>Admin-to-Customer Messaging</b> - New user client system sends messages from admin's personal account (not bot) enabling direct customer replies
• <b>Payment Reminder System</b> - New <code>/send_payment_reminder</code> command with paginated customer list, reuses payment links from delivery overviews
• <b>Async Delivery Overviews</b> - Delivery messages now sent asynchronously from admin account via dedicated MessageSender Lambda (300s timeout, 512MB memory)
• <b>Smart Labeling Navigation</b> - After completing labeling, automatically shows "Back to boxes" or "Back to offers" based on remaining work
• <b>Enhanced Workflow Navigation</b> - Alphabetically sorted offers in delivery workflow, improved back navigation with i18n support throughout
• <b>Consistent Terminology</b> - Standardized terminology across payment workflows
• <b>Test Suite Optimization</b> - Parallel test execution with pytest-xdist reduces test runtime from 60s to 24s
• <b>System Reliability</b> - Fixed offer cache consistency issues, JSON serialization errors""",
            },
            {
                "title": "Up to 2026-01-18",
                "content": """<b>User-Facing Updates</b>
• <b>Credit System</b> - New <code>/my_credit</code> command for customers to view their account balance
• <b>Command Standardization</b> - Renamed /offer_details to <code>/view_offer</code> for consistency
• <b>Improved Deep Links</b> - Offer links now use the standardized <code>view_offer</code> format

<b>Admin-Facing Updates</b>
• <b>Credit Management</b> - Complete system for issuing credits/charges (<code>/credit</code>) with automatic application to deliveries
• <b>Process Command Standardization</b> - Renamed workflow commands: <code>/process_payment</code> (was process_payment), <code>/process_delivery</code> (was wholesale_delivery), and <code>/process_labeling</code> (was labeling_completed)
• <b>Callback Router Infrastructure</b> - Replaced monolithic callback handling with modular <code>CallbackRouter</code> (Phases 0-3 complete)
• <b>Database Architecture</b> - Completed migration to Repository pattern (Phases 4-8), slimming down core DatabaseService
• <b>Codebase Refactoring</b> - Completed massive refactoring of 23 command handlers and internal routing logic
• <b>Enhanced Wholesale</b> - Added pagination and alphabetical sorting to <code>/process_wholesale</code>
• <b>Legacy Cleanup</b> - Removed deprecated methods and updated test suites (179+ routing tests passing)""",
            },
            {
                "title": "Up to 2025-01-13",
                "content": """<b>User-Facing Updates</b>
• <b>Enhanced Order Display</b> - Localized dates with month abbreviations (e.g., "11 jan 26"), clickable offer links in order lists
• <b>Smart Subtotals</b> - Category subtotals with grand total (excludes cancelled/completed orders)
• <b>Visual Improvements</b> - Alternating diamond icons (🔸🔹) improve readability in long order lists
• <b>Better Offer Access</b> - Non-admins can view sold-out/completed offers if they have orders
• <b>Improved Notifications</b> - Restored availability display in group order announcements
• <b>Delivery & Payment Redesign</b> - Fancy HTML-formatted messages with pickup location
• <b>Bug Fixes</b> - Availability calculation restored, pagination fixed

<b>Admin-Facing Updates</b>
• <b>Command Naming Standardization</b> - 23 commands renamed to consistent action-object pattern (create_, list_, view_, update_, process_), permanent aliases for /order, /my_orders, /order_for
• <b>Order History & Audit Trail</b> - Complete audit system with automatic logging, financial tracking for payments/credits, 5-year retention, database-level enforcement
• <b>Delivered Box Availability</b> - Smart box prioritization places orders in delivered boxes first, prevents unnecessary box creation, orders automatically marked ready_for_labeling
• <b>Streamlined Admin Panel</b> - Reduced from 9 to 7 categories with logical grouping, process next offer button for continuous workflows
• <b>Enhanced Workflows</b> - Return to admin menu after completing all deliveries/labeling/payments, complete help system with discounts/import/system sections
• <b>Centralized Configuration</b> - Admin user ID from environment variable (no hardcoding)
• <b>Order Display Consolidation</b> - Unified my_orders and user_orders logic reduces duplication
• <b>Data Correction Tools</b> - Script to fix import order status bugs, removed CONFIRMED status (simplified to pending → ordered → ready_for_labeling)
• <b>Improved Automatic Testing</b> - 212 passing tests (151 routing + 61 integration) with TDD approach for newly implemented features""",
            },
            {
                "title": "Up to 2025-01-12",
                "content": """<b>User-Facing Updates</b>
• <b>Enhanced Pagination</b> - Added pagination to /my_orders (20 lines per page) and /list_offers (20 offers per page) to prevent message length errors
• <b>Improved Offer Display</b> - Active offers now sorted newest-first for customers, making latest offers easier to find
• <b>Cleaner Offer Lists</b> - Removed availability reporting for completed and inactive offers, showing only relevant data
• <b>Performance Optimization</b> - Implemented caching for multiple entities, improving response times and reducing queries over 90%.

<b>Admin-Facing Updates</b>
• <b>Guest User System</b> - Added /add_guest and /list_guests commands for managing non-Telegram customers
• <b>Comprehensive Pagination System</b> - Enhanced pagination with first/last/jump buttons for /my_orders, /list_offers, /user_orders, /process_payment, and /box_status
• <b>Order Import Feature</b> - New /import_orders command for CSV-based legacy order migration with validation and error reporting
• <b>Enhanced Box Status</b> - Added offer_id filter, logical sorting (by offer/status/box), and help option to /box_status
• <b>Offer Management</b> - Streamlined editing UX with auto-return to edit mode, prevented duplicate images on concurrent uploads
• <b>Performance Optimization</b> - Implemented offer caching with 5-minute TTL and batch loading, reducing queries by over 90%
• <b>Centralized Services</b> - Created BoxStatusManager and BoxDeletionService for consistent box operations across codebase
• <b>Improved Order Exports</b> - Added full export option with all fields, normalized CSV format for Google Sheets
• <b>Better Payment Tracking</b> - Enhanced /process_payment with pagination, alphabetical sorting, and auto-return to list after confirmation
• <b>Delivery Overview Improvements</b> - Guest users processed last with different message format, no failed Telegram attempts
• <b>Box Status Refinements</b> - Boxes marked ORDERED based on fulfilled orders, not box count, preventing incorrect status
• <b>HTML Validation</b> - Added HTMLParser validation for offer names and descriptions to prevent Telegram parse errors
• <b>Code Quality</b> - Refactored order commands into focused modules, eliminated duplicate logic, improved test coverage
• <b>Internationalization</b> - Fixes i18n for admin UI placeholders, headers, and labels
• <b>System Reliability</b> - Fixed pagination callback parsing, process_payment tests, box deletion logic, and offer sold-out detection
• <b>Workflow Simplification</b> - Removed MINIMUM_REACHED status and breakeven fields, simplified to open→full→ordered→delivered
• <b>Filter Enhancements</b> - Added status filtering to /list_offers (all, draft, active, soldout, completed, inactive, archived, import)
• <b>Legacy Support</b> - Added script to update legacy customers with missing location and is_guest fields""",
            },
            {
                "title": "Up to 2025-01-08",
                "content": """<b>User-Facing Updates</b>
• <b>Enhanced Offer Notifications</b> - Clickable offer links in group order announcements for quick access to offer details
• <b>Improved Order Display</b> - Chronological order listing in /offer_orders (oldest to newest) for better tracking
• <b>Cleaner Offer Announcements</b> - Removed capacity display from notifications, simplified to show only name and price
• <b>Improved Message Flow</b> - New offer announcements sent before images for clearer communication
• <b>Consistent Internationalization</b> - SOLD OUT status and order notifications now properly translated in group messages
• <b>Consistent Order Views</b> - Status headers always shown in /my_orders and /user_orders for clarity
• <b>Better Sold Out Detection</b> - Offers correctly transition between ACTIVE and SOLD_OUT based on actual capacity

<b>Admin-Facing Updates</b>
• <b>Modular Order Management</b> - Refactored 1000+-line order_commands.py files into focused modules (cancellation, placement, viewing, status, maintenance) for better maintainability
• <b>Comprehensive Test Coverage</b> - Added full test suite for refactored admin order handlers with test runner script
• <b>Performance Optimization</b> - Implemented comprehensive user caching system with smart invalidation, eliminating repeated DynamoDB scans
• <b>Reduced API Costs</b> - SSM parameter caching reduces repeated API calls across Lambda container reuse
• <b>Async Notification System</b> - Dedicated notification sender Lambda with 5-minute timeout prevents timeouts for large subscriber lists (scales to hundreds)
• <b>Smart Notification Routing</b> - Sync delivery for ≤10 subscribers, async for >10 with pre-generated S3 URLs
• <b>Better Wholesale Ordering</b> - Preserves existing ordered boxes during wholesale process, only updates non-ordered boxes
• <b>Improved Box Status Management</b> - Local box status updated after database changes for consistency
• <b>Single-Box Order Constraint</b> - Orders validated to fit within single boxes, preventing multi-box spanning
• <b>Enhanced Order Placement</b> - Admin orders from sold out offers now show clear sold out message with offer name
• <b>Consolidated Order Logic</b> - Refactored handle_confirm_order to reuse handle_order, eliminating ~40 lines of duplicate code
• <b>Better Offer Status Logic</b> - Fixed premature sold_out transitions, offers only marked sold out when boxes ordered AND no capacity
• <b>Consistent Customer Matching</b> - Extracted shared customer matching logic to ValidationUtils for single source of truth
• <b>Improved Internationalization</b> - Replaced hardcoded "Unknown" strings with i18n translation
• <b>Enhanced Debugging</b> - Detailed logging for Telegram token retrieval and SSM parameter access
• <b>Customer Management Tool</b> - New script to check customers against group members
• <b>Better Status Consistency</b> - Orders added to wholesale-ordered boxes now correctly show 'ordered' status""",
            },
            {
                "title": "Up to 2025-01-05",
                "content": """<b>User-Facing Updates</b>
• <b>Improved Order Management</b> - Added /delete_completed command to remove completed orders from personal register
• <b>Complete Order Visibility</b> - All order statuses now display properly including completed, ready_for_labeling, labeling_completed, and awaiting_payment
• <b>Better Status Display</b> - Improved status consistency with uppercase formatting and visual indicators (📦🍺) for ordered offers
• <b>Improved Internationalization</b> - Fewer hardcoded strings. Status icons (✅ ⚠️ ❌), and unit pluralization now use proper translation system
• <b>Enhanced Order Processing</b> - Orders prevented from spanning multiple boxes for simpler inventory management
• <b>Improved Wholesale Visibility</b> - All pending orders shown in wholesale summaries without artificial limits

<b>Admin-Facing Updates</b>
• <b>Enhanced Order Display</b> - Truncated order IDs to 8 characters in /my_orders for better readability
• <b>Enhanced Order Management</b> - Renamed /delete_old_cancelled to /delete_old to handle both cancelled and completed orders older than 7 days
• <b>Improved CSV Exports</b> - Added order status field to /all_orders CSV with streamlined column structure (removed username and box_id)
• <b>Better Order Cancellation</b> - Enhanced /cancel_order with customer name display, proper parameter handling, and comprehensive notifications
• <b>Advanced Wholesale Management</b> - Added "Complete Delivery" and "Complete Labeling" buttons for streamlined bulk processing with confirmation dialogs
• <b>Enhanced Order Processing</b> - FIFO (first-in-first-out) order processing ensures fair distribution in wholesale ordering
• <b>Improved Delivery Workflow</b> - Better box filtering showing 'ordered' status boxes, alphabetically sorted suppliers, and proper workflow continuation
• <b>Customer Data Enhancement</b> - Added default delivery location field to customer entity with default Venster, Utrecht (incomplete)
• <b>System Reliability</b> - Fixed parameter handling in notifications, customer lookup errors, database method calls, and callback validation
• <b>Better Admin Interface</b> - Enhanced admin panel with 🔄 Workflow button grouping core business process commands
• <b>Enhanced Offer Management</b> - New /delete_offer command for removing completed/inactive offers with proper status ordering
• <b>Improved Error Handling</b> - Fixed decimal conversion issues, missing translation keys, and parameter validation across all commands""",
            },
            {
                "title": "Up to 2025-12-31",
                "content": """<b>User-Facing Updates</b>
• <b>Enhanced Order Display</b> - Added offer ID to each line in /my_orders for better identification
• <b>Improved Order Management</b> - Added /delete_cancelled command to remove cancelled orders from personal register
• <b>Better Operation Control</b> - New /cancel command to clear pending operations and text input prompts
• <b>Cleaner Group Experience</b> - Removed order buttons from default channel offer announcements

<b>Admin-Facing Updates</b>
• <b>Enhanced Order Cancellation</b> - Improved /cancel_order with better detection logic and detailed confirmation dialogs
• <b>Advanced Order Tracking</b> - Updated /user_orders to match /my_orders format with short order IDs for easier reference
• <b>Partial Order ID Support</b> - /cancel_order now matches on first 8 characters of order ID for faster cancellation
• <b>Comprehensive Order Management</b> - Added cancellation reasons to all order cancellation workflows
• <b>System Maintenance</b> - New /delete_old_cancelled command to remove cancelled orders older than 7 days
• <b>Data Integrity</b> - Added /audit_orders command to fix orders missing update_date timestamps
• <b>Enhanced Offer Management</b> - New /offer_orders command with paginated button workflow to view all orders for specific offers
• <b>Improved Box Management</b> - Better wholesale ordering precision and box status filtering with custom quantity options
• <b>Advanced Auditing</b> - New /audit_offer command to check and fix order/box capacity discrepancies
• <b>Better Error Handling</b> - Improved race condition prevention and capacity management
• <b>Streamlined Workflows</b> - Enhanced button-based interfaces for /cancel_order, /user_orders, and /order_for commands
• <b>Interactive Order Placement</b> - New button-based workflow for /order_for: username → offer selection → quantity (1/2/Other)
• <b>Flexible Quantity Input</b> - Added "Other" quantity option with text input for /order_for command
• <b>Enhanced User Management</b> - Improved user disambiguation and filtering for approve_user command
• <b>Comprehensive Admin Panel</b> - Enhanced interactive workflows with supplier full name support
• <b>System Reliability</b> - Automatic order update_date setting, better database consistency, and duplicate string removal""",
            },
            {
                "title": "Up to 2025-12-29",
                "content": """<b>User-Facing Updates</b>
• <b>Enhanced Order Management</b> - Improved order display with better formatting and status indicators
• <b>Better Error Messages</b> - More descriptive messages when offers are sold out or unavailable
• <b>Improved Order Notifications</b> - Clearer status updates and better formatting in order confirmations

<b>Admin-Facing Updates</b>
• <b>Button-Based Admin Workflows</b> - Interactive UI for /user_orders, /cancel_order, and /order_for commands
• <b>Enhanced Customer Search</b> - Unified search with disambiguation for partial name matches across all commands
• <b>Comprehensive Admin Panel</b> - New /admin command with organized button interface for all admin functions
• <b>Improved Order Cancellation</b> - Step-by-step workflow with user selection and order listing with cancel option
• <b>Enhanced User Management</b> - Better customer search and editing with consolidated methods
• <b>Streamlined Order Placement</b> - /order_for now uses button workflow: username → offer selection → quantity (1/2/Other)
• <b>Better Delivery Management</b> - Enhanced wholesale delivery and labeling completion workflows
• <b>Improved Box Status Tracking</b> - Better status transitions and capacity management
• <b>Enhanced CSV Exports</b> - Improved order exports with better formatting and status filtering
• <b>Comprehensive Help System</b> - Organized help sections with detailed command documentation""",
            },
            {
                "title": "Up to 2025-12-26",
                "content": """<b>User-Facing Updates</b>
• <b>Enhanced Privacy Protection</b> - Group order announcements now show abbreviated names ("Firstname L.") instead of full names for privacy
• <b>Improved Offer Browsing</b> - New <code>/list_offers sold_out</code> parameter to view recently sold out offers from the last 7 days
• <b>Better availability indicators</b> - Order announcements show "sufficient available" vs specific counts
• <b>Bold formatting</b> - Offer IDs and names in listings for better readability
• <b>Cleaner offer displays</b> - Removed square brackets around IDs
• <b>Multiple Image Support</b> - Offers with multiple images now display as media groups instead of single photos
• <b>Complete Internationalization</b> - Full Dutch and English language support throughout the bot with proper translation system

<b>Admin-Facing Updates</b>
• <b>Enhanced Order Management</b> - PM notification status feedback when private messages to users fail with clear explanations
• <b>Improved order placement workflow</b> - Better error handling and user feedback for order limits
• <b>Advanced User Management</b> - Improved user pagination with 20 users per page and enhanced navigation
• <b>Better user search and filtering</b> - Enhanced user approval process with streamlined edit workflow
• <b>Offer Management Improvements</b> - Consolidated offer editing interface with full functionality in <code>/view_offer</code>
• <b>Edit Offer button</b> - Direct access from offer details view for quick editing
• <b>Seamless editing workflow</b> - Return to edit menu after field updates with maintained context
• <b>System Reliability</b> - Improved HTTP request handling with proper timeouts and better error handling
• <b>Modular service architecture</b> - Better maintainability with reduced code duplication and improved callback handling""",
            },
            {
                "title": "Up to 2025-12-25",
                "content": """<b>User-Facing Updates</b>
• <b>New /view_offer command</b> - View detailed offer information with images and descriptions
• <b>Interactive order buttons</b> - Click buttons to place orders instead of typing commands
• <b>Rich offer displays</b> - Offers now show images, detailed descriptions, and better formatting
• <b>Cleaner interface</b> - Simplified offer titles and improved readability
• <b>Better help system</b> - Enhanced help with clickable links and better organization

<b>Admin-Facing Updates</b>
• <b>Staged offer publishing</b> - Create draft offers, add details/images, then publish when ready
• <b>Interactive offer creation</b> - Button-based workflow for creating and editing offers
• <b>Multiple image uploads</b> - Add multiple images to offers with S3 storage
• <b>Enhanced offer preview</b> - Preview how offers appear to users before publishing
• <b>Continue editing buttons</b> - Seamless workflow after uploading images or updating descriptions
• <b>User search functionality</b> - Search users by name in /list_users command
• <b>Draft offer management</b> - Select and preview draft offers before publishing
• <b>Improved offer editing</b> - Interactive buttons for editing offer details""",
            },
        ]

    def handle_changelog(self, chat_id: int, user_id: int, page: int = 1) -> dict[str, Any]:
        """Handle /changelog command with pagination"""
        if not self.changelog_entries:
            self._send_message(chat_id, "No changelog entries available.")
            return {"status": "no_entries"}

        # Paginate entries (1 entry per page for readability)
        page_entries, total_pages = self._paginate_list(self.changelog_entries, page, 1)

        if not page_entries:
            self._send_message(chat_id, "Invalid page number.")
            return {"status": "invalid_page"}

        entry = page_entries[0]
        message = f"📋 <b>UBBC Bot Changelog</b>\n\n<b>{entry['title']}</b>\n\n{entry['content']}"

        # Add pagination keyboard if needed
        keyboard = None
        if total_pages > 1:
            keyboard = self._build_pagination_keyboard(page, total_pages, "changelog")

        self._send_message(chat_id, message, parse_mode="HTML", reply_markup=keyboard)
        return {"status": "success"}
