import logging
import os
import time
from decimal import Decimal
from typing import Any

from handlers.bin_messages import SKIP_ALL, draft_bin_section
from handlers.customer.pause_commands import running_pause
from models.entities import AuthorizationStatus, Box, Offer, OfferStatus
from services.bin_matching import matches_for_offer
from services.box_status_manager import BoxStatusManager
from utils.offer_name import clean_offer_name

from .base import OfferBaseHandler

logger = logging.getLogger()


class OfferCreationHandler(OfferBaseHandler):
    """Handler for offer creation and publishing"""

    def __init__(self, db, admin_user_id: int, environment: str, telegram_token: str):
        super().__init__(db, admin_user_id, environment, telegram_token)
        self.box_status_manager = BoxStatusManager(db)

    def handle_create_offer(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /create_offer command - creates draft offer"""
        if len(args) < 4:
            self._send_message(chat_id, self._t("usage_create_offer"))
            return {"status": "invalid_args"}

        try:
            supplier_name = args[0]
            price = float(args[-2])
            box_size = int(args[-1])

            # Validate and sanitize name
            name = clean_offer_name(" ".join(args[1:-2]))
            is_valid, error_key = self._validate_offer_name(name)
            if not is_valid:
                self._send_message(chat_id, self._t(error_key))
                return {"status": "invalid_name"}

            # Validate box size
            if not self._validate_box_size(box_size):
                self._send_message(chat_id, self._t("invalid_box_size", sizes=self.VALID_BOX_SIZES))
                return {"status": "invalid_box_size"}

            # Check supplier exists and is active
            is_valid, error_key = self._validate_supplier(supplier_name)
            if not is_valid:
                if error_key == "supplier_retired_cannot_use":
                    self._send_message(chat_id, self._t(error_key, name=supplier_name))
                else:
                    self._send_message(chat_id, self._t(error_key))
                return {"status": error_key}

            # Create draft offer
            offer = Offer(
                supplier_name=supplier_name,
                name=name,
                price_per_unit=Decimal(str(price)),
                wholesale_box_size=box_size,
                status=OfferStatus.DRAFT.value,
            )

            if self.db.create_offer(offer):
                # Show confirmation that the draft was created
                self._send_message(
                    chat_id,
                    self._t(
                        "draft_offer_created",
                        offer_id=offer.offer_id,
                        name=offer.name,
                        price=offer.price_per_unit,
                        box_size=offer.wholesale_box_size,
                        status=offer.status,
                    ),
                )

                # Immediately show the full edit interface (otherwise a click away)
                return self._show_edit_interface(chat_id, offer)
            else:
                self._send_message(chat_id, self._t("failed_create_offer"))
                return {"status": "error"}

        except ValueError, IndexError:
            self._send_message(chat_id, self._t("invalid_format"))
            return {"status": "invalid_format"}

    def _show_edit_interface(self, chat_id: int, offer) -> dict[str, Any]:
        """Show the full edit interface for a draft offer immediately after creation"""
        message = self._t(
            "edit_offer_details",
            offer_id=offer.offer_id,
            name=offer.name,
            price=offer.price_per_unit,
            box_size=offer.wholesale_box_size,
            status=offer.status,
            supplier=offer.supplier_name,
            description=offer.description or self._t("not_set"),
            image_count=len(offer.images),
        )
        bin_text, bin_rows = draft_bin_section(self, offer, chat_id, html=False)
        if bin_text:
            message += "\n\n" + bin_text

        keyboard = {
            "inline_keyboard": [
                [{"text": self._t("edit_name"), "callback_data": f"edit_offer_name_{offer.offer_id}"}],
                [{"text": self._t("edit_price"), "callback_data": f"edit_offer_price_{offer.offer_id}"}],
                [{"text": self._t("edit_description"), "callback_data": f"edit_offer_description_{offer.offer_id}"}],
                [{"text": self._t("upload_image"), "callback_data": f"upload_offer_image_{offer.offer_id}"}],
                [{"text": self._t("clear_images"), "callback_data": f"clear_offer_images_{offer.offer_id}"}]
                if offer.images
                else [],
                *bin_rows,
                [{"text": self._t("publish_offer_btn"), "callback_data": f"publish_offer_{offer.offer_id}"}],
                [{"text": self._t("exit_edit_mode"), "callback_data": f"view_offer_{offer.offer_id}"}],
            ]
        }

        # Remove empty rows
        keyboard["inline_keyboard"] = [row for row in keyboard["inline_keyboard"] if row]

        self._send_message(chat_id, message, reply_markup=keyboard)
        return {"status": "success"}

    def handle_publish_offer(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /publish_offer command"""
        error = self._validate_args(args, 1, "usage_publish_offer", chat_id)
        if error:
            return error

        try:
            offer_id = int(args[0])
            offer = self.db.get_offer(offer_id)

            if not offer:
                self._send_message(chat_id, self._t("offer_not_found"))
                return {"status": "offer_not_found"}

            if offer.status != OfferStatus.DRAFT.value:
                # Silently ignore if offer is already published
                return {"status": "already_published"}

            box_size = offer.wholesale_box_size

            # Draft → active only while it is still a draft: of two publishes (a double tap) one wins, the other
            # does nothing
            published = self.db.publish_draft_offer(offer_id)
            if published is False:
                return {"status": "already_published"}
            if published:
                # Update offer object for announcement
                offer.status = OfferStatus.ACTIVE.value
                # Create initial box
                box = Box(offer_id=offer_id, max_capacity=box_size)
                created_box = self.db.create_box(box)

                if not created_box:
                    logger.error(f"Failed to create box for offer {offer_id}")
                    self._send_message(chat_id, self._t("failed_publish_offer"))
                    return {"status": "error"}

                # A published offer starts with an empty box: the admin orders like anyone else

                # BIN: the matching rules buy before the offer is announced
                order_handler, bought, skipped = self._buy_bin_matches(chat_id, offer)
                if bought:
                    offer = self.db.get_offer(offer_id) or offer  # the buys may have changed its status

                # Announce offer to default group and subscribers
                self._announce_offer(offer)
                # Then the BIN buys, so the group never reads about an order for an offer it has not seen yet
                # (not for guests, not for the admin's own orders)
                for customer, placed in bought:
                    order_handler.announce_order_for(customer, offer, placed)
                # Customers left out are told after the announcement, so they can order like anyone else
                for customer, match in skipped:
                    self._tell_bin_skipped(customer, offer, match)
                self._send_message(chat_id, self._t("offer_published_announced", offer_id=offer_id))
                return {"status": "success"}
            else:
                self._send_message(chat_id, self._t("failed_publish_offer"))
                return {"status": "error"}

        except ValueError:
            self._send_message(chat_id, self._t("invalid_offer_id"))
            return {"status": "invalid_format"}

    def _buy_bin_matches(self, chat_id: int, offer) -> tuple[Any, list[tuple[Any, int]], list[tuple[Any, Any]]]:
        """Place an order for every BIN match of a just published offer, oldest rule first, one buy per customer
        with the highest quantity of their matching rules. Customers left out for the offer, and rules of a customer
        record that no longer exists, buy nothing; a customer who is not approved buys nothing and is named in the
        admin summary. A buy is at most 3 (the rule's quantity, see services/bin_rule_parser.py); there is no cap on
        the total across customers: the offer gets the boxes it needs. Should the room still run out (execute_order
        cannot open a box), what does not fit is the shortfall, and older rules have had their turn first. Each
        customer is told (guests and the admin are not); the admin gets one summary. Approved customers left out for
        the offer (one by one, or all) buy nothing and are named in the summary. Returns the order handler, the buys
        (customer, units placed), which the caller announces in the group after the offer itself, and the customers
        left out (customer, match), whom the caller tells after the announcement."""
        from handlers.customer.order_commands import CustomerOrderCommands

        order_handler = CustomerOrderCommands(self.db, self.admin_user_id, self.environment, self.telegram_token)
        rules = self.db.list_bin_rules()
        if rules is None:
            self._send_message(chat_id, self._t("bin_publish_read_failed", chat_id, offer_id=offer.offer_id))
            return order_handler, [], []
        skip = set(offer.bin_skip or [])
        all_left_out = SKIP_ALL in skip

        bought: list[tuple[Any, int]] = []
        short: list[tuple[Any, int, int]] = []
        not_approved: list[Any] = []
        failed: list[Any] = []
        skipped: list[tuple[Any, Any]] = []
        paused: list[Any] = []
        now = time.time()
        for match in matches_for_offer(offer, rules):
            customer = self.db.get_customer(match.customer_id)
            if not customer:
                continue  # rules of a customer record that no longer exists buy nothing
            approved = customer.authorization_status == AuthorizationStatus.APPROVED.value
            if approved and running_pause(customer, now) is not None:
                # The customer paused their orders (/pause): their rules buy nothing, and an "order it yourself"
                # message would offer them what they cannot do
                paused.append(customer)
                continue
            if all_left_out or match.customer_id in skip:
                if approved:
                    skipped.append((customer, match))
                continue
            if not approved:
                not_approved.append(customer)
                continue

            result = order_handler.execute_order(
                chat_id,
                customer.telegram_user_id,
                match.quantity,
                offer,
                customer,
                placed_by_admin=True,
                bin_rule_id=match.rule.rule_id,
            )
            if result["status"] == "sold_out":
                short.append((customer, match.quantity, 0))
                continue
            if result["status"] != "success":
                failed.append(customer)
                continue

            orders = result["orders"]
            placed = sum(order.quantity for order in orders)
            bought.append((customer, placed))
            if placed < match.quantity:
                short.append((customer, match.quantity, placed))
            logger.info(f"BIN rule {match.rule.rule_id} bought {placed} of offer {offer.offer_id}")
            if not self._is_admin(customer.telegram_user_id):
                self._tell_bin_buyer(customer, offer, match, orders)

        if bought or short or not_approved or failed or skipped or paused:
            self._send_bin_summary(chat_id, offer, bought, short, not_approved, failed, skipped, all_left_out, paused)
        return order_handler, bought, skipped

    def _tell_bin_skipped(self, customer, offer, match) -> None:
        """A customer whose rule matched an offer that was published without their BIN buy (left out by the admin):
        so they can still order it themselves, with an order button for the rule's quantity. Not for guests (no
        Telegram) or the admin."""
        if customer.is_guest or customer.telegram_user_id <= 0 or self._is_admin(customer.telegram_user_id):
            return
        reader = customer.telegram_user_id
        text = self._t(
            "bin_skipped",
            reader,
            rule=self._escape_html(match.rule.text),
            offer_id=offer.offer_id,
            name=self._escape_html(offer.name),
        )
        button = {
            "text": self._t("bin_skipped_order_btn", reader, quantity=match.quantity),
            "callback_data": f"order_{offer.offer_id}_{match.quantity}",
        }
        self._send_message(reader, text, parse_mode="HTML", reply_markup={"inline_keyboard": [[button]]})

    def _tell_bin_buyer(self, customer, offer, match, orders: list) -> None:
        """The customer's message: which rule bought what, for how much; BIN orders are final"""
        placed = sum(order.quantity for order in orders)
        params = {
            "rule": self._escape_html(match.rule.text),
            "quantity": placed,
            "offer_id": offer.offer_id,
            "name": self._escape_html(offer.name),
            "total": float(sum(order.total_price for order in orders)),
        }
        if placed < match.quantity:
            self._notify_customer(customer, "bin_bought_partly", parse_mode="HTML", requested=match.quantity, **params)
        else:
            self._notify_customer(customer, "bin_bought", parse_mode="HTML", **params)

    def _send_bin_summary(
        self,
        chat_id: int,
        offer,
        bought: list,
        short: list,
        not_approved: list,
        failed: list,
        skipped: list,
        all_left_out: bool,
        paused: list | None = None,
    ):
        """One message for the admin: who bought how many, what did not fit, who bought nothing, who was left
        out (they are told themselves) and who paused their orders (/pause)"""
        name = self._html_customer_name
        parts = [self._t("bin_summary_header", chat_id, offer_id=offer.offer_id, name=self._escape_html(offer.name))]
        if bought:
            lines = [self._t("bin_summary_bought", chat_id)]
            lines += [f"• {name(customer)} — {placed}×" for customer, placed in bought]
            parts.append("\n".join(lines))
        if short:
            lines = [self._t("bin_summary_short", chat_id)]
            lines += [
                self._t("bin_summary_short_line", chat_id, name=name(customer), requested=requested, placed=placed)
                for customer, requested, placed in short
            ]
            parts.append("\n".join(lines))
        if not_approved:
            lines = [self._t("bin_summary_not_approved", chat_id)]
            lines += [f"• {name(customer)}" for customer in not_approved]
            parts.append("\n".join(lines))
        if failed:
            lines = [self._t("bin_summary_failed", chat_id)]
            lines += [f"• {name(customer)}" for customer in failed]
            parts.append("\n".join(lines))
        if skipped:
            key = "bin_summary_all_left_out" if all_left_out else "bin_summary_left_out"
            lines = [self._t(key, chat_id)]
            lines += [f"• {name(customer)} — {match.quantity}×" for customer, match in skipped]
            parts.append("\n".join(lines))
        if paused:
            lines = [self._t("bin_summary_paused", chat_id)]
            lines += [f"• {name(customer)}" for customer in paused]
            parts.append("\n".join(lines))
        self._send_message(chat_id, "\n\n".join(parts), parse_mode="HTML")

    def _announce_offer(self, offer):
        """Announce new offer to default group and subscribers using rich format"""
        # Event-based export expiry: piggyback on the publish
        self.expire_exports()

        default_group_id = os.environ.get("DEFAULT_GROUP_ID")

        # Send rich offer message to default group (with order buttons)
        if default_group_id:
            self._send_rich_offer_message(int(default_group_id), offer, force_group=True, include_buttons=True)

        # Send to subscribers in batches
        self._notify_subscribers_rich(offer)
