import logging
from decimal import Decimal
from typing import Any

from handlers.bin_messages import SKIP_ALL, draft_bin_section
from models.entities import OfferStatus
from utils.offer_name import clean_offer_name
from utils.telegram_entities import entities_to_html

from .base import OfferBaseHandler

logger = logging.getLogger()


class OfferEditingHandler(OfferBaseHandler):
    """Handler for offer editing operations"""

    VALID_STATUSES = {
        "import": (OfferStatus.IMPORT, [OfferStatus.DRAFT]),
        "active": (OfferStatus.ACTIVE, None),
        "soldout": (OfferStatus.SOLD_OUT, None),
        "completed": (OfferStatus.COMPLETED, None),
    }

    def handle_offer_status(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /offer_status command - change offer status"""
        if len(args) < 2:
            self._send_message(chat_id, self._t("usage_offer_status"))
            return {"status": "invalid_args"}

        offer, error = self._validate_and_get_offer(args, chat_id)
        if error:
            return error

        new_status = args[1].lower()

        if new_status not in self.VALID_STATUSES:
            return self._send_error(chat_id, "invalid_offer_status", "invalid_status", status=new_status)

        target_status, required_from = self.VALID_STATUSES[new_status]

        if required_from and OfferStatus(offer.status) not in required_from:
            return self._send_error(chat_id, "offer_status_must_be_draft", "wrong_status", current_status=offer.status)

        if self.db.update_offer(offer.offer_id, {"status": target_status.value}):
            # These statuses change the announcement (marker and order buttons).
            # The import status does not, so it does not sync.
            if target_status in (OfferStatus.SOLD_OUT, OfferStatus.ACTIVE, OfferStatus.COMPLETED):
                self.sync_offer_messages(offer.offer_id)
            return self._send_success(
                chat_id,
                "offer_status_changed",
                "success",
                offer_id=offer.offer_id,
                name=offer.name,
                new_status=target_status.value,
            )
        else:
            return self._send_error(chat_id, "failed_update_offer_status", "error")

    def handle_update_offer_name(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /update_offer_name command"""
        if len(args) < 2:
            self._send_message(chat_id, self._t("usage_update_offer_name"))
            return {"status": "invalid_args"}

        try:
            offer_id = int(args[0])
            new_name = clean_offer_name(" ".join(args[1:]))

            is_valid, error_key = self._validate_offer_name(new_name)
            if not is_valid:
                self._send_message(chat_id, self._t(error_key))
                return {"status": "invalid_name"}

            offer = self.db.get_offer(offer_id)
            if not offer:
                self._send_message(chat_id, self._t("offer_not_found"))
                return {"status": "offer_not_found"}

            if self.db.update_offer(offer_id, {"name": new_name}):
                self.sync_offer_messages(offer_id)
                # Send confirmation and return to edit interface
                message = self._t("offer_name_updated", old_name=offer.name, new_name=new_name)
                self._send_message(chat_id, message)

                # Return to edit interface
                return self.handle_edit_offer_interface(chat_id, offer_id)
            else:
                self._send_message(chat_id, self._t("failed_update_offer_name"))
                return {"status": "error"}

        except ValueError:
            self._send_message(chat_id, self._t("invalid_offer_id"))
            return {"status": "invalid_format"}

    def handle_update_offer_price(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /update_offer_price command"""
        if len(args) < 2:
            self._send_message(chat_id, self._t("usage_update_offer_price"))
            return {"status": "invalid_args"}

        try:
            offer_id = int(args[0])
            new_price = float(args[1])

            if new_price <= 0:
                self._send_message(chat_id, self._t("price_must_positive"))
                return {"status": "invalid_price"}

            offer = self.db.get_offer(offer_id)
            if not offer:
                self._send_message(chat_id, self._t("offer_not_found"))
                return {"status": "offer_not_found"}

            if self.db.update_offer(offer_id, {"price_per_unit": Decimal(str(new_price))}):
                self.sync_offer_messages(offer_id)
                # Send confirmation and return to edit interface
                message = self._t("offer_price_updated", old_price=offer.price_per_unit, new_price=new_price)
                self._send_message(chat_id, message)

                # Return to edit interface
                return self.handle_edit_offer_interface(chat_id, offer_id)
            else:
                self._send_message(chat_id, self._t("failed_update_offer_price"))
                return {"status": "error"}

        except ValueError:
            self._send_message(chat_id, self._t("invalid_price_format"))
            return {"status": "invalid_format"}

    def handle_edit_offer_interface(self, chat_id: int, offer_id) -> dict[str, Any]:
        """The admin's edit screen of an offer: its details, and a button per thing to change"""
        offer = self.db.get_offer(int(offer_id))
        if not offer:
            self._send_message(chat_id, self._t("offer_not_found", chat_id))
            return {"status": "offer_not_found"}

        message = self._t(
            "edit_offer_details",
            chat_id,
            offer_id=offer.offer_id,
            name=offer.name,
            price=offer.price_per_unit,
            box_size=offer.wholesale_box_size,
            status=offer.status,
            supplier=offer.supplier_name,
            description=offer.description or self._t("not_set", chat_id),
            image_count=len(offer.images),
        )
        offer_id = offer.offer_id
        rows = [
            [{"text": self._t("edit_name", chat_id), "callback_data": f"edit_offer_name_{offer_id}"}],
            [{"text": self._t("edit_price", chat_id), "callback_data": f"edit_offer_price_{offer_id}"}],
            [{"text": self._t("edit_description", chat_id), "callback_data": f"edit_offer_description_{offer_id}"}],
            [{"text": self._t("upload_image", chat_id), "callback_data": f"upload_offer_image_{offer_id}"}],
        ]
        if offer.images:
            rows.append([{"text": self._t("clear_images", chat_id), "callback_data": f"clear_offer_images_{offer_id}"}])
        if offer.status == OfferStatus.DRAFT.value:
            bin_text, bin_rows = draft_bin_section(self, offer, chat_id, html=False)
            if bin_text:
                message += "\n\n" + bin_text
            rows += bin_rows
        rows.append([{"text": self._t("exit_edit_mode", chat_id), "callback_data": f"view_offer_{offer_id}"}])

        self._send_message(chat_id, message, reply_markup={"inline_keyboard": rows})
        return {"status": "success"}

    def handle_bin_skip(self, chat_id: int, offer_id: str, customer_id: str) -> dict[str, Any]:
        """🚫 <name> in the BIN section of a draft (bin_skip_<offer_id>_<customer_id>): no BIN buy for this customer"""
        return self._change_bin_skip(chat_id, offer_id, add=customer_id)

    def handle_bin_unskip(self, chat_id: int, offer_id: str, customer_id: str) -> dict[str, Any]:
        """↩️ <name> (bin_unskip_<offer_id>_<customer_id>): the customer's BIN buy is back"""
        return self._change_bin_skip(chat_id, offer_id, remove=customer_id)

    def handle_bin_skip_all(self, chat_id: int, offer_id: str) -> dict[str, Any]:
        """🚫 No BIN for this offer (bin_skip_all_<offer_id>)"""
        return self._change_bin_skip(chat_id, offer_id, add=SKIP_ALL)

    def handle_bin_unskip_all(self, chat_id: int, offer_id: str) -> dict[str, Any]:
        """↩️ BIN for this offer (bin_unskip_all_<offer_id>): those left out one by one stay left out"""
        return self._change_bin_skip(chat_id, offer_id, remove=SKIP_ALL)

    def _change_bin_skip(
        self, chat_id: int, offer_id: str, add: str | None = None, remove: str | None = None
    ) -> dict[str, Any]:
        """Update Offer.bin_skip of a draft and draw the edit interface again"""
        offer = self.db.get_offer(int(offer_id))
        if not offer:
            self._send_message(chat_id, self._t("offer_not_found", chat_id))
            return {"status": "offer_not_found"}
        if offer.status != OfferStatus.DRAFT.value:
            self._send_message(chat_id, self._t("bin_skip_not_draft", chat_id, offer_id=offer.offer_id))
            return {"status": "not_draft"}

        skip = [entry for entry in (offer.bin_skip or []) if entry != remove]
        if add and add not in skip:
            skip.append(add)
        if not self.db.update_offer(offer.offer_id, {"bin_skip": skip}):
            self._send_message(chat_id, self._t("bin_skip_failed", chat_id))
            return {"status": "error"}
        return self.handle_edit_offer_interface(chat_id, offer.offer_id)

    def handle_offer_description_answer(self, chat_id: int, offer_id: str, text: str, entities: list) -> dict[str, Any]:
        """The description the admin typed after the prompt; its formatting (entities) is kept as HTML"""
        if entities:
            text = entities_to_html(text, entities)
            logger.info(f"Converted description: html_length={len(text)}, entity_count={len(entities)}")
        return self.handle_update_offer_description(chat_id, [offer_id, text])

    def handle_update_offer_description(self, chat_id: int, args: list) -> dict[str, Any]:
        """Handle /update_offer_description command"""
        if len(args) < 2:
            self._send_message(chat_id, self._t("usage_update_offer_description"))
            return {"status": "invalid_args"}

        try:
            offer_id = int(args[0])
            new_description = " ".join(args[1:]).strip()

            if len(new_description) > 1000:
                self._send_message(chat_id, self._t("description_too_long"))
                # Return to edit interface
                return self.handle_edit_offer_interface(chat_id, offer_id)

            # Validate HTML in description
            is_valid, error_key = self._validate_html_content(new_description)
            if not is_valid:
                self._send_message(chat_id, self._t(error_key))
                return {"status": "invalid_description"}

            offer = self.db.get_offer(offer_id)
            if not offer:
                self._send_message(chat_id, self._t("offer_not_found"))
                return {"status": "offer_not_found"}

            if self.db.update_offer(offer_id, {"description": new_description}):
                self.sync_offer_messages(offer_id)
                old_desc = offer.description or self._t("not_set")

                # Send confirmation and return to edit interface
                message = self._t("offer_description_updated", old_desc=old_desc, new_desc=new_description)
                self._send_message(chat_id, message)

                # Return to edit interface
                return self.handle_edit_offer_interface(chat_id, offer_id)
            else:
                self._send_message(chat_id, self._t("failed_update_offer_description"))
                return {"status": "error"}

        except ValueError:
            self._send_message(chat_id, self._t("invalid_offer_id"))
            return {"status": "invalid_format"}
