from typing import Any

from handlers.order_list import ORDER_STATUS_EMOJI
from models.entities import ACTIVE_ORDER_STATUSES, AuthorizationStatus, OfferStatus, OrderStatus, Packaging
from services.export_expiry import EXPORT_LIFETIME_SECONDS

from .base_order_handler import BaseOrderHandler

# The order statuses each /export_orders filter selects
_ALL_STATUSES = {status.value for status in OrderStatus}
EXPORT_FILTERS: dict[str, set[str]] = {
    "active": set(ACTIVE_ORDER_STATUSES),
    "all": _ALL_STATUSES,
    "full": _ALL_STATUSES,
    **{
        status.value: {status.value}
        for status in (
            OrderStatus.ORDERED,
            OrderStatus.READY_FOR_LABELING,
            OrderStatus.LABELING_COMPLETED,
            OrderStatus.AWAITING_PAYMENT,
            OrderStatus.COMPLETED,
            OrderStatus.CANCELLED,
        )
    },
}

# The export buttons of /export_orders, in their order
EXPORT_CHOICES = (
    OrderStatus.READY_FOR_LABELING.value,
    OrderStatus.LABELING_COMPLETED.value,
    OrderStatus.AWAITING_PAYMENT.value,
    OrderStatus.COMPLETED.value,
    "active",
    OrderStatus.CANCELLED.value,
    "all",
    "full",
)


class OrderViewing(BaseOrderHandler):
    """Handles order viewing and export functionality"""

    def handle_list_user_orders(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /user_orders command"""
        if not args:
            # Show button-based UI to ask for username
            message = self._t("enter_username_for_orders", chat_id)
            keyboard = {
                "inline_keyboard": [
                    [{"text": self._t("enter_username_btn", chat_id), "callback_data": "enter_username_orders"}]
                ]
            }
            self._send_message(chat_id, message, reply_markup=keyboard)
            return {"status": "awaiting_input"}

        identifier = " ".join(args)
        customer, error = self._find_customer_with_disambiguation(identifier, chat_id, "user_orders_select")

        if error:
            return error

        return self.show_user_orders(chat_id, customer)

    def show_user_orders(self, chat_id: int, customer, page: int = 1) -> dict[str, Any]:
        """Show orders for a specific customer with pagination"""
        return self.show_customer_orders(chat_id, customer, page, show_order_ids=False, user_id=self.admin_user_id)

    def handle_export_orders(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /all_orders command"""
        if not args:
            # Show status selection buttons
            buttons = [
                [
                    {
                        "text": self._export_label(status_filter, chat_id),
                        "callback_data": f"export_orders_{status_filter}",
                    }
                ]
                for status_filter in EXPORT_CHOICES
            ]
            buttons.append([{"text": self._t("back_to_admin", chat_id), "callback_data": "admin:main"}])
            keyboard = {"inline_keyboard": buttons}
            self._send_message(chat_id, self._t("select_order_status_export", user_id=chat_id), reply_markup=keyboard)
            return {"status": "selection_shown"}

        # Get filter from args
        status_filter = args[0].lower()
        return self._export_orders_by_status(chat_id, status_filter)

    def _export_label(self, status_filter: str, reader: int) -> str:
        """The name of an export choice: the order status it selects, or active, all or the full export"""
        if status_filter in ("active", "all", "full"):
            return self._t(f"export_orders_{status_filter}_btn", reader)
        return self._t(f"status_{status_filter}", reader).capitalize()

    def _export_orders_by_status(self, chat_id: int, status_filter: str) -> dict[str, Any]:
        """Export orders by status filter"""
        # An earlier export may have expired by now: clear it before creating a new one
        self.expire_exports(force=True)

        # Get all customers and their orders
        customers = self.db.get_customers_by_status(AuthorizationStatus.APPROVED.value)

        # An unknown filter selects nothing, and is answered with "no orders"
        selected = EXPORT_FILTERS.get(status_filter, set())
        all_orders = []
        for customer in customers:
            for order in self.db.get_orders_by_customer(customer.customer_id):
                if order.status in selected:
                    all_orders.append((customer, order))

        if not all_orders:
            keyboard = {
                "inline_keyboard": [[{"text": self._t("back_to_admin", chat_id), "callback_data": "admin:main"}]]
            }
            self._send_message(
                chat_id, self._t("no_orders_status", chat_id, status=status_filter), reply_markup=keyboard
            )
            return {"status": "no_orders"}

        # Sort by customer name for grouping
        all_orders.sort(key=lambda x: (x[0].first_name or "", x[0].last_name or ""))

        # Generate CSV based on export type
        if status_filter == "full":
            csv_content = self._generate_full_export_csv(all_orders)
        else:
            csv_content = self._generate_pick_list_csv(all_orders)

        # Add CET timestamp to filename
        from datetime import UTC, datetime

        from utils.timezone import to_cet_string

        timestamp = to_cet_string(datetime.now(UTC), "%Y%m%d_%H%M%S")
        csv_filename = f"orders_{self.environment}_{status_filter}_{timestamp}.csv"

        # The export holds customer data: it always goes to the admin's private chat, never to a
        # group, and is deleted again after an hour (see services/export_expiry.py).
        caption = (
            self._t(
                "pick_list_csv_caption",
                self.admin_user_id,
                status=self._export_label(status_filter, self.admin_user_id),
                count=len(all_orders),
            )
            + "\n"
            + self._t("export_expiry_notice", self.admin_user_id, minutes=EXPORT_LIFETIME_SECONDS // 60)
        )
        result = self._send_document_message(self.admin_user_id, csv_content, csv_filename, caption)

        if not result.get("success"):
            self._send_message(chat_id, self._t("export_failed", user_id=chat_id))
            return {"status": "error"}

        self.export_expiry.track(self.admin_user_id, result["message_id"])

        if chat_id != self.admin_user_id:
            self._send_message(chat_id, self._t("export_sent_privately", user_id=chat_id))

        return {"status": "success"}

    def _generate_pick_list_csv(self, orders_data: list) -> str:
        """Generate pick list CSV content with normalized quantities (1 unit per row). Voornaam is the first name on
        its own: the delivery labels (scripts/picklist_labels.py) cannot tell a first name of several words (Henk Jan)
        from the surname in Naam."""
        headers = ["Naam", "Voornaam", "Product", "Prijs", "Locatie", "Verpakking"]

        csv_content = ",".join(headers) + "\n"

        # Group by customer and sort
        customer_orders: dict[str, list[tuple]] = {}
        for customer, order in orders_data:
            customer_key = f"{customer.first_name or ''} {customer.last_name or ''}".strip() or self._t(
                "unknown", user_id=self.admin_user_id
            )
            if customer_key not in customer_orders:
                customer_orders[customer_key] = []
            customer_orders[customer_key].append((customer, order))

        # Generate CSV data with normalized quantities
        for customer_name in sorted(customer_orders.keys()):
            for customer, order in customer_orders[customer_name]:
                offer = self.db.get_offer(order.offer_id)
                offer_name = offer.name if offer else self._t("unknown", user_id=self.admin_user_id)
                packaging = self._packaging_name(offer)
                location_prefix = (customer.location or "")[:5]
                first_name = (customer.first_name or "").strip()

                # Expand order quantity to individual rows
                for _ in range(int(order.quantity)):
                    csv_content += (
                        f'"{customer_name}","{first_name}","{offer_name}",€{order.unit_price:.2f},'
                        f'"{location_prefix}","{packaging}"\n'
                    )

        return csv_content

    def _packaging_name(self, offer) -> str:
        """What the offer comes in, in the admin's language: can (also for an offer stored before packaging existed)
        or bottle; empty when the offer is gone"""
        if offer is None:
            return ""
        packaging = Packaging.BOTTLE.value if offer.packaging == Packaging.BOTTLE.value else Packaging.CAN.value
        return self._t(f"packaging_{packaging}", self.admin_user_id)

    def _generate_full_export_csv(self, orders_data: list) -> str:
        """Generate full export CSV with all order fields"""
        if not orders_data:
            return ""

        # Get headers dynamically from Order dataclass
        from models.entities import Order

        headers = list(Order.__dataclass_fields__.keys())

        # The order fields, then the packaging of its offer ("can" or "bottle"; empty when the offer is gone)
        csv_content = ",".join([*headers, "packaging"]) + "\n"

        # Generate CSV data with all fields
        for _customer, order in orders_data:
            offer = self.db.get_offer(order.offer_id)

            from utils.timezone import to_cet_string

            # Build row dynamically
            row_values = []
            for field in headers:
                value = getattr(order, field)

                # Format datetime fields
                if field in ["created_at", "update_date"] and value:
                    value = to_cet_string(value, "%Y-%m-%d %H:%M:%S")
                elif value is None:
                    value = ""

                # Quote string fields
                if isinstance(value, str):
                    row_values.append(f'"{value}"')
                else:
                    row_values.append(str(value))

            row_values.append(f'"{offer.packaging if offer else ""}"')
            csv_content += ",".join(row_values) + "\n"

        return csv_content

    def handle_list_offer_orders(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /offer_orders command"""
        if not args:
            # Show button-based UI to select offer
            return self._show_offer_selection_for_orders(chat_id)

        try:
            offer_id = int(args[0])
            return self._show_orders_for_offer(chat_id, offer_id)
        except ValueError:
            self._send_message(chat_id, self._t("invalid_offer_id", chat_id))
            return {"status": "invalid_format"}

    def _show_offer_selection_for_orders(self, chat_id: int, page: int = 1) -> dict[str, Any]:
        """Show paginated list of offers for order viewing"""
        offers = [
            o
            for o in self.db.list_offers()
            if o.status in [OfferStatus.ACTIVE.value, OfferStatus.SOLD_OUT.value, OfferStatus.INACTIVE.value]
        ]

        if not offers:
            keyboard = {
                "inline_keyboard": [[{"text": self._t("back_to_admin", chat_id), "callback_data": "admin:main"}]]
            }
            self._send_message(chat_id, self._t("no_offers_available", chat_id), reply_markup=keyboard)
            return {"status": "no_offers"}

        # Sort by offer_id descending (newest first)
        offers.sort(key=lambda x: x.offer_id, reverse=True)

        # Paginate results
        page_offers, total_pages = self._paginate_list(offers, page, 10)

        message = self._t("select_offer_for_orders", chat_id, page=page, total_pages=total_pages) + "\n\n"
        keyboard_buttons = []

        for offer in page_offers:
            supplier = self.db.get_supplier_by_name(offer.supplier_name)
            supplier_name = supplier.name if supplier else self._t("unknown", user_id=chat_id)

            # Get order count for this offer
            orders = self.db.get_orders_by_offer(offer.offer_id)
            order_count = len(orders)

            button_text = f"🍺 {offer.name} - €{offer.price_per_unit:.2f} ({supplier_name}) [{order_count} orders]"
            keyboard_buttons.append([{"text": button_text, "callback_data": f"offer_orders_{offer.offer_id}"}])

        # Add pagination if needed
        if total_pages > 1:
            nav_buttons = []
            if page > 1:
                nav_buttons.append(
                    {"text": self._t("previous", chat_id), "callback_data": f"offer_orders_page_{page - 1}"}
                )
            nav_buttons.append(
                {
                    "text": self._t("page_indicator", chat_id, page=page, total_pages=total_pages),
                    "callback_data": "page_info",
                }
            )
            if page < total_pages:
                nav_buttons.append({"text": self._t("next", chat_id), "callback_data": f"offer_orders_page_{page + 1}"})
            keyboard_buttons.append(nav_buttons)

        # Add back to admin button
        keyboard_buttons.append([{"text": self._t("back_to_admin", chat_id), "callback_data": "admin:main"}])

        keyboard = {"inline_keyboard": keyboard_buttons}
        self._send_message(chat_id, message, reply_markup=keyboard)
        return {"status": "success"}

    def _show_orders_for_offer(self, chat_id: int, offer_id: int, page: int = 1) -> dict[str, Any]:
        """Show paginated orders for a specific offer"""
        offer = self.db.get_offer(offer_id)
        if not offer:
            self._send_message(chat_id, self._t("offer_not_found", chat_id))
            return {"status": "offer_not_found"}

        orders = self.db.get_orders_by_offer(offer_id)
        if not orders:
            keyboard = {
                "inline_keyboard": [[{"text": self._t("back_to_admin", chat_id), "callback_data": "admin:main"}]]
            }
            self._send_message(
                chat_id, self._t("no_orders_for_offer", chat_id, offer_name=offer.name), reply_markup=keyboard
            )
            return {"status": "no_orders"}

        # Sort by creation date (oldest first)
        orders.sort(key=lambda x: x.created_at)

        # Paginate results
        page_orders, total_pages = self._paginate_list(orders, page, 10)

        # Calculate totals
        active_orders = [o for o in orders if o.status in ACTIVE_ORDER_STATUSES]
        total_quantity = sum(o.quantity for o in orders)
        active_quantity = sum(o.quantity for o in active_orders)
        total_value = sum(o.total_price for o in orders)
        active_value = sum(o.total_price for o in active_orders)

        message = (
            self._t(
                "offer_orders_header",
                chat_id,
                offer_name=offer.name,
                offer_id=offer_id,
                page=page,
                total_pages=total_pages,
                total_orders=len(orders),
                active_orders=len(active_orders),
                total_quantity=total_quantity,
                active_quantity=active_quantity,
                total_value=total_value,
                active_value=active_value,
            )
            + "\n\n"
        )

        for i, order in enumerate(page_orders):
            customer = self.db.get_customer(order.customer_id)
            customer_name = (
                f"{customer.first_name} {customer.last_name}" if customer else self._t("unknown", user_id=chat_id)
            )

            from utils.timezone import to_cet_string

            order_date = to_cet_string(order.created_at, "%Y-%m-%d")

            status_emoji = ORDER_STATUS_EMOJI.get(order.status, "❓")

            # Alternate diamond icons for better readability
            line_icon = "🔸" if i % 2 == 0 else "🔹"
            message += (
                f"{line_icon} [{order_date}] {customer_name} {order.quantity}x €{order.total_price:.2f} "
                f"{status_emoji} - {order.order_id[:8]}\n"
            )

        # Add pagination keyboard if needed
        keyboard_buttons = []
        if total_pages > 1:
            nav_buttons = []
            if page > 1:
                nav_buttons.append(
                    {
                        "text": self._t("previous", chat_id),
                        "callback_data": f"offer_orders_detail_{offer_id}_{page - 1}",
                    }
                )
            nav_buttons.append(
                {
                    "text": self._t("page_indicator", chat_id, page=page, total_pages=total_pages),
                    "callback_data": "page_info",
                }
            )
            if page < total_pages:
                nav_buttons.append(
                    {"text": self._t("next", chat_id), "callback_data": f"offer_orders_detail_{offer_id}_{page + 1}"}
                )
            keyboard_buttons.append(nav_buttons)

        # Add back to admin button
        keyboard_buttons.append([{"text": self._t("back_to_admin", chat_id), "callback_data": "admin:main"}])
        keyboard = {"inline_keyboard": keyboard_buttons}

        self._send_message(chat_id, message, reply_markup=keyboard)
        return {"status": "success"}

    def handle_list_user_orders_select(self, chat_id: int, customer_id: str) -> dict[str, Any]:
        """Handle user selection from disambiguation buttons for user_orders"""
        customer = self.db.get_customer(customer_id)

        if not customer:
            self._send_message(chat_id, self._t("user_not_found", chat_id, identifier=customer_id))
            return {"status": "user_not_found"}

        return self.show_user_orders(chat_id, customer)

    def handle_list_offer_orders_select(self, chat_id: int, offer_id: str) -> dict[str, Any]:
        """Handle offer selection from buttons for offer_orders"""
        try:
            return self._show_orders_for_offer(chat_id, int(offer_id))
        except ValueError:
            self._send_message(chat_id, self._t("invalid_offer_id", chat_id))
            return {"status": "invalid_format"}

    def handle_list_offer_orders_page(self, chat_id: int, page: int) -> dict[str, Any]:
        """Handle pagination for offer selection"""
        return self._show_offer_selection_for_orders(chat_id, page)

    def handle_list_offer_orders_detail_page(self, chat_id: int, offer_id: str, page: int) -> dict[str, Any]:
        """Handle pagination for offer orders detail"""
        try:
            return self._show_orders_for_offer(chat_id, int(offer_id), page)
        except ValueError:
            self._send_message(chat_id, self._t("invalid_offer_id", chat_id))
            return {"status": "invalid_format"}

    def handle_export_orders_callback(self, chat_id: int, status_filter: str) -> dict[str, Any]:
        """Handle export orders callback"""
        return self._export_orders_by_status(chat_id, status_filter)
