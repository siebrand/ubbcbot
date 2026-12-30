import logging
import re
from typing import Any

from models.entities import Offer, Packaging

from .base import OfferBaseHandler

logger = logging.getLogger()

# How many offers the /bottle list holds: the newest ones
PACKAGING_LIST_SIZE = 10

PACKAGING_ICONS = {Packaging.CAN.value: "🥫", Packaging.BOTTLE.value: "🍾"}


class OfferPackagingHandler(OfferBaseHandler):
    """/bottle: what the beer of an offer comes in (can or bottle; a new offer is a can)"""

    def _packaging_label(self, packaging: str, reader: int) -> str:
        """The packaging (can or bottle) in the reader's language; anything else counts as a can"""
        if packaging != Packaging.BOTTLE.value:
            packaging = Packaging.CAN.value
        return self._t(f"packaging_{packaging}", reader)

    @staticmethod
    def _packaging_icon(offer: Offer) -> str:
        return PACKAGING_ICONS.get(offer.packaging, PACKAGING_ICONS[Packaging.CAN.value])

    def _newest_offers(self, newest_offer_id: int | None = None) -> list[Offer]:
        """The newest PACKAGING_LIST_SIZE offers, newest first; with ``newest_offer_id`` only those up to that one"""
        offers = [o for o in self.db.list_offers() if newest_offer_id is None or int(o.offer_id) <= newest_offer_id]
        return sorted(offers, key=lambda o: int(o.offer_id), reverse=True)[:PACKAGING_LIST_SIZE]

    def _set_packaging(self, offer_ids: list[int], packaging: str) -> tuple[list[Offer], list[int], list[int]]:
        """Set the packaging of these offers: (the offers done, the IDs not found, the IDs that failed)"""
        done, missing, failed = [], [], []
        for offer_id in offer_ids:
            offer = self.db.get_offer(offer_id)
            if offer is None:
                missing.append(offer_id)
            elif offer.packaging == packaging or self.db.update_offer(offer_id, {"packaging": packaging}):
                done.append(offer)
            else:
                failed.append(offer_id)
        return done, missing, failed

    def _send_packaging_list(self, chat_id: int) -> dict[str, Any]:
        """The newest offers with their packaging, and a button per offer that changes it (🍾: to bottle, 🥫: back
        to can), and one that sets them all to bottle"""
        offers = self._newest_offers()
        if not offers:
            self._send_message(chat_id, self._t("packaging_no_offers", chat_id))
            return {"status": "no_offers"}

        lines = [
            f"{self._packaging_icon(o)} {o.offer_id} {o.name} ({self._packaging_label(o.packaging, chat_id)})"
            for o in offers
        ]
        buttons = [
            {"text": f"🍾 {o.offer_id}", "callback_data": f"offer_pack_bottle_{o.offer_id}"}
            if o.packaging != Packaging.BOTTLE.value
            else {"text": f"🥫 {o.offer_id}", "callback_data": f"offer_pack_can_{o.offer_id}"}
            for o in offers
        ]
        rows = [buttons[i : i + 5] for i in range(0, len(buttons), 5)]
        # The newest offer in the list: "all" means these offers, also when a newer one was made in the meantime
        newest_offer_id = offers[0].offer_id
        rows.append(
            [
                {
                    "text": self._t("packaging_all_bottle_btn", chat_id, count=len(offers)),
                    "callback_data": f"offer_pack_all_{newest_offer_id}",
                }
            ]
        )
        text = self._t("packaging_list_title", chat_id, count=len(offers)) + "\n\n" + "\n".join(lines)
        self._send_message(chat_id, text, reply_markup={"inline_keyboard": rows})
        return {"status": "list_shown", "offers": [o.offer_id for o in offers]}

    def _report(self, chat_id: int, done: list[Offer], missing: list[int], failed: list[int], packaging: str) -> None:
        """What changed, with the ID and name of each offer, so the chat keeps a record of every change (the list it
        was tapped in is replaced by a new one): one line for one offer, else a line per offer under a heading"""
        parts = []
        if done:
            label = self._packaging_label(packaging, chat_id)
            offers = "\n".join(f"{o.offer_id} {o.name}" for o in done)
            key = "packaging_set" if len(done) == 1 else "packaging_set_many"
            parts.append(self._t(key, chat_id, offers=offers, packaging=label))
        if missing:
            parts.append(self._t("packaging_not_found", chat_id, offers=", ".join(str(i) for i in missing)))
        if failed:
            parts.append(self._t("packaging_failed", chat_id, offers=", ".join(str(i) for i in failed)))
        if parts:
            self._send_message(chat_id, "\n".join(parts))

    def handle_bottle(self, chat_id: int, args: list) -> dict[str, Any]:
        """/bottle: the newest offers with a button each to change their packaging.
        /bottle <offer_id> [offer_id ...]: set these offers to bottle (IDs separated by spaces or commas)."""
        if not args:
            return self._send_packaging_list(chat_id)

        words = [word for word in re.split(r"[\s,]+", " ".join(args)) if word]
        if not words or not all(word.isdigit() for word in words):
            self._send_message(chat_id, self._t("usage_bottle", chat_id))
            return {"status": "invalid_args"}

        offer_ids = list(dict.fromkeys(int(word) for word in words))  # each once, in the order given
        done, missing, failed = self._set_packaging(offer_ids, Packaging.BOTTLE.value)
        self._report(chat_id, done, missing, failed, Packaging.BOTTLE.value)
        done_ids = [int(o.offer_id) for o in done]
        logger.info(f"Packaging set to bottle for offers {done_ids}")
        return {"status": "done", "done": done_ids, "not_found": missing, "failed": failed}

    def handle_set_packaging(self, chat_id: int, offer_id: int, packaging: str) -> dict[str, Any]:
        """🍾/🥫 under the /bottle list: set one offer to bottle or back to can, then the list again"""
        if packaging not in PACKAGING_ICONS:
            self._send_message(chat_id, self._t("usage_bottle", chat_id))
            return {"status": "invalid_args"}
        done, missing, failed = self._set_packaging([offer_id], packaging)
        self._report(chat_id, done, missing, failed, packaging)
        self._send_packaging_list(chat_id)
        return {"status": "done" if done else "not_done", "offer_id": offer_id, "packaging": packaging}

    def handle_bottle_all(self, chat_id: int, newest_offer_id: int) -> dict[str, Any]:
        """The all-to-bottle button under the /bottle list: the offers of that list (the newest up to
        ``newest_offer_id``)"""
        offer_ids = [int(o.offer_id) for o in self._newest_offers(newest_offer_id)]
        done, missing, failed = self._set_packaging(offer_ids, Packaging.BOTTLE.value)
        self._report(chat_id, done, missing, failed, Packaging.BOTTLE.value)
        self._send_packaging_list(chat_id)
        return {"status": "done", "done": [int(o.offer_id) for o in done], "not_found": missing, "failed": failed}
