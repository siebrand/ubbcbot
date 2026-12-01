import logging
import os
from decimal import Decimal
from typing import Any

from handlers.bin_messages import draft_bin_section
from models.entities import Box, Offer, OfferStatus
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

                # Announce offer to default group and subscribers
                self._announce_offer(offer)
                self._send_message(chat_id, self._t("offer_published_announced", offer_id=offer_id))
                return {"status": "success"}
            else:
                self._send_message(chat_id, self._t("failed_publish_offer"))
                return {"status": "error"}

        except ValueError:
            self._send_message(chat_id, self._t("invalid_offer_id"))
            return {"status": "invalid_format"}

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
