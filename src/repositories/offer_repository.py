import logging
from typing import Any

import boto3
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from models.entities import Box, BoxStatus, Offer, Order, OrderStatus, Packaging, SplitKind, SplitRole
from repositories.base_repository import BaseRepository
from repositories.system_repository import SystemRepository
from services.offer_cache import OfferCache
from services.offer_split import MAX_TRANSACTION_ITEMS, SplitState, SplitWrite
from utils.offer_name import name_says_bottle

logger = logging.getLogger(__name__)


def _bottle_by_name(offer: Offer) -> None:
    """An offer with a bottle size in its name (75cl, 37,5cl) is a bottle"""
    if name_says_bottle(offer.name):
        offer.packaging = Packaging.BOTTLE.value


class OfferRepository(BaseRepository):
    def __init__(self, system_repo: SystemRepository):
        super().__init__("offers")
        self.system_repo = system_repo

    def create_offer(self, offer: Offer) -> bool:
        try:
            # Get next offer ID if not set
            if offer.offer_id == 0:
                offer.offer_id = self.system_repo.get_next_id("offer_id")
            _bottle_by_name(offer)

            item = self._prepare_item(offer.__dict__)
            self.table.put_item(Item=item)

            # Invalidate cache
            OfferCache.invalidate_cache()

            return True
        except Exception as e:
            logger.error(f"Error creating offer: {e}")
            return False

    def create_with_box_and_order(self, offer: Offer, box: Box, order: Order) -> bool:
        """Write a new offer, its box and its first order in one transaction: all three or none.

        The offer gets the next offer ID (a gap after a failed write is harmless); the box and the order point at
        it, and the order at the box. The box is written with its quantity already set. Each item only when its key
        does not exist yet. Returns False when the transaction was rejected or failed.
        """
        try:
            offer.offer_id = self.system_repo.get_next_id("offer_id")
            _bottle_by_name(offer)
            box.offer_id = order.offer_id = offer.offer_id
            order.box_id = box.box_id

            serializer = TypeSerializer()

            def put(table: str, entity, key: str) -> dict[str, Any]:
                item = {k: serializer.serialize(v) for k, v in self._prepare_item(entity.__dict__).items()}
                return {
                    "Put": {
                        "TableName": f"{self.table_prefix}-{table}",
                        "Item": item,
                        "ConditionExpression": f"attribute_not_exists({key})",
                    }
                }

            # A plain low-level client, as in OrderRepository.create_with_box_increment
            boto3.client("dynamodb").transact_write_items(
                TransactItems=[
                    put("offers", offer, "offer_id"),
                    put("boxes", box, "box_id"),
                    put("orders", order, "order_id"),
                ]
            )
        except ClientError as e:
            logger.error(
                f"Creating offer {offer.offer_id} with its box and order failed: {e.response['Error']['Code']}"
            )
            return False
        except Exception as e:
            logger.error(f"Creating offer {offer.offer_id} with its box and order failed: {type(e).__name__}")
            return False
        OfferCache.invalidate_cache()
        return True

    def _put(self, table: str, entity, key: str) -> dict[str, Any]:
        """A transaction item that writes ``entity`` to ``table``, only while its key does not exist yet"""
        serializer = TypeSerializer()
        item = {k: serializer.serialize(v) for k, v in self._prepare_item(entity.__dict__).items()}
        return {
            "Put": {
                "TableName": f"{self.table_prefix}-{table}",
                "Item": item,
                "ConditionExpression": f"attribute_not_exists({key})",
            }
        }

    def _start_split_item(self, original: Offer, kind: str, copy_id: int, box_ids: list[str]) -> dict[str, Any]:
        """The transaction item that records a split on the original (offer-split-design.md, D4): only while no split
        is pending on it and its status and name are as read. Its name is kept for the customer message (B3)."""
        serializer = TypeSerializer()
        values = {
            ":kind": kind,
            ":partner": copy_id,
            ":role": SplitRole.ORIGINAL.value,
            ":true": True,
            ":false": False,
            ":boxes": box_ids,
            ":read_status": original.status,
            ":read_name": original.name,
        }
        return {
            "Update": {
                "TableName": self.table_name,
                "Key": {"offer_id": {"N": str(original.offer_id)}},
                "UpdateExpression": (
                    "SET split_kind = :kind, split_partner = :partner, split_role = :role, split_pending = :true, "
                    "split_box_ids = :boxes, split_old_name = :read_name REMOVE split_finishing"
                ),
                "ConditionExpression": (
                    "(attribute_not_exists(split_pending) OR split_pending = :false) "
                    "AND #status = :read_status AND #name = :read_name"
                ),
                "ExpressionAttributeNames": {"#status": "status", "#name": "name"},
                "ExpressionAttributeValues": {k: serializer.serialize(v) for k, v in values.items()},
            }
        }

    def _write_split(self, items: list[dict[str, Any]], offer_id: int, what: str) -> SplitWrite:
        """Write the items of a split in one transaction (all or nothing), at most MAX_TRANSACTION_ITEMS (D11)"""
        if len(items) > MAX_TRANSACTION_ITEMS:
            logger.warning(f"{what} of offer {offer_id} needs {len(items)} writes: refused")
            return SplitWrite.TOO_LARGE
        try:
            # A plain low-level client, as in OrderRepository.create_with_box_increment
            boto3.client("dynamodb").transact_write_items(TransactItems=items)
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
                logger.warning(f"{what} of offer {offer_id} rejected: it changed since it was read")
                return SplitWrite.CHANGED
            logger.error(f"{what} of offer {offer_id} failed: {code}")
            return SplitWrite.FAILED
        except Exception as e:
            logger.error(f"{what} of offer {offer_id} failed: {type(e).__name__}")
            return SplitWrite.FAILED
        OfferCache.invalidate_cache()
        return SplitWrite.DONE

    def create_split_copy(
        self,
        original: Offer,
        copy: Offer,
        box_pairs: list[tuple[Box, Box]],
        order_pairs: list[tuple[Order, Order]],
    ) -> SplitWrite:
        """/split_offer, phase 1 (offer-split-design.md, OS-3; D6, D7, D11): write the copy, its boxes and orders, and
        record the split on the original, in one transaction.

        Each new item only when its key does not exist yet; the original only while no split is pending on it and its
        status and name are as read; each copied box only while it is still ordered, of the original and holds what
        was read; each copied order only while it is still ordered, in its box, with the quantity read. Every check
        is a transaction item of its own, so the transaction holds 2 + 2 × (boxes + orders) items (B4).
        """
        names = {"#status": "status"}
        items = [
            self._put("offers", copy, "offer_id"),
            self._start_split_item(original, SplitKind.COPY.value, copy.offer_id, [box.box_id for box, _ in box_pairs]),
        ]
        for box, copied in box_pairs:
            items.append(
                {
                    "ConditionCheck": {
                        "TableName": f"{self.table_prefix}-boxes",
                        "Key": {"box_id": {"S": box.box_id}},
                        "ConditionExpression": "#status = :ordered AND offer_id = :offer AND current_quantity = :qty",
                        "ExpressionAttributeNames": names,
                        "ExpressionAttributeValues": {
                            ":ordered": {"S": BoxStatus.ORDERED.value},
                            ":offer": {"N": str(original.offer_id)},
                            ":qty": {"N": str(box.current_quantity)},
                        },
                    }
                }
            )
            items.append(self._put("boxes", copied, "box_id"))
        for order, copied in order_pairs:
            items.append(
                {
                    "ConditionCheck": {
                        "TableName": f"{self.table_prefix}-orders",
                        "Key": {"order_id": {"S": order.order_id}},
                        "ConditionExpression": "#status = :ordered AND box_id = :box AND quantity = :qty",
                        "ExpressionAttributeNames": names,
                        "ExpressionAttributeValues": {
                            ":ordered": {"S": OrderStatus.ORDERED.value},
                            ":box": {"S": order.box_id},
                            ":qty": {"N": str(order.quantity)},
                        },
                    }
                }
            )
            items.append(self._put("orders", copied, "order_id"))
        return self._write_split(items, original.offer_id, "Copying for a split")

    def move_boxes_to_copy(
        self, original: Offer, copy: Offer, boxes: list[Box], orders: list[Order], kept_box_ids: list[str]
    ) -> SplitWrite:
        """/move_boxes, phase 1 (offer-split-design.md, OS-4; D8, D11): write the copy, give ``boxes`` and every order
        in them (``orders``, cancelled ones too) its offer_id, and record the split on the original (the boxes that
        stay in the split: ``kept_box_ids``), in one transaction of 2 + boxes + orders items.

        Each box only while it is still ordered, of the original and holds what was read (an order moved into it in
        the meantime would stay behind); each order only while it is still of the original, in its box, with the
        status read.
        """
        names = {"#status": "status"}
        copy_id = {"N": str(copy.offer_id)}
        original_id = {"N": str(original.offer_id)}
        items = [
            self._put("offers", copy, "offer_id"),
            self._start_split_item(original, SplitKind.MOVE.value, copy.offer_id, kept_box_ids),
        ]
        items += [
            {
                "Update": {
                    "TableName": f"{self.table_prefix}-boxes",
                    "Key": {"box_id": {"S": box.box_id}},
                    "UpdateExpression": "SET offer_id = :copy",
                    "ConditionExpression": "offer_id = :original AND #status = :ordered AND current_quantity = :qty",
                    "ExpressionAttributeNames": names,
                    "ExpressionAttributeValues": {
                        ":copy": copy_id,
                        ":original": original_id,
                        ":ordered": {"S": BoxStatus.ORDERED.value},
                        ":qty": {"N": str(box.current_quantity)},
                    },
                }
            }
            for box in boxes
        ]
        items += [
            {
                "Update": {
                    "TableName": f"{self.table_prefix}-orders",
                    "Key": {"order_id": {"S": order.order_id}},
                    "UpdateExpression": "SET offer_id = :copy",
                    "ConditionExpression": "offer_id = :original AND #status = :read_status AND box_id = :box",
                    "ExpressionAttributeNames": names,
                    "ExpressionAttributeValues": {
                        ":copy": copy_id,
                        ":original": original_id,
                        ":read_status": {"S": order.status},
                        ":box": {"S": order.box_id},
                    },
                }
            }
            for order in orders
        ]
        return self._write_split(items, original.offer_id, "Moving boxes for a split")

    def cancel_split(self, state: SplitState) -> SplitWrite:
        """Undo a pending split (offer-split-design.md, OS-5; D12) in one transaction: with a copy (A) the copy, its
        boxes and orders are deleted; with moved boxes (B) the boxes and their orders go back to the original and the
        copy is deleted. The split fields of the original are cleared; its name, price and description stay.

        Only while the split is still pending between these two offers, every box of the copy is still ordered, of
        the copy and holds what was read, every order of the copy still has the status and box read, and every box of
        the original that takes part is still ordered (a delivery changes the status of the box and its orders).
        """
        original, copy = state.original, state.copy
        names = {"#status": "status"}
        original_id = {"N": str(original.offer_id)}
        copy_id = {"N": str(copy.offer_id)}
        true = {"BOOL": True}
        items: list[dict[str, Any]] = [
            {
                "Delete": {
                    "TableName": self.table_name,
                    "Key": {"offer_id": copy_id},
                    "ConditionExpression": "split_pending = :true AND split_partner = :original",
                    "ExpressionAttributeValues": {":true": true, ":original": original_id},
                }
            },
            {
                "Update": {
                    "TableName": self.table_name,
                    "Key": {"offer_id": original_id},
                    "UpdateExpression": (
                        "SET split_pending = :false "
                        "REMOVE split_kind, split_partner, split_role, split_box_ids, split_old_name"
                    ),
                    "ConditionExpression": (
                        "split_pending = :true AND split_partner = :copy "
                        "AND (attribute_not_exists(split_finishing) OR split_finishing = :false)"
                    ),
                    "ExpressionAttributeValues": {":true": true, ":false": {"BOOL": False}, ":copy": copy_id},
                }
            },
        ]
        moving_back = state.kind == SplitKind.MOVE.value

        def back_or_delete(table: str, key: dict[str, Any], condition: str, values: dict[str, Any]) -> dict[str, Any]:
            """B: give the item the offer_id of the original again; A: delete it. Both only on ``condition``."""
            item: dict[str, Any] = {
                "TableName": f"{self.table_prefix}-{table}",
                "Key": key,
                "ConditionExpression": condition,
                "ExpressionAttributeNames": names,
                "ExpressionAttributeValues": {":copy": copy_id, **values},
            }
            if not moving_back:
                return {"Delete": item}
            item["UpdateExpression"] = "SET offer_id = :original"
            item["ExpressionAttributeValues"][":original"] = original_id
            return {"Update": item}

        items += [
            back_or_delete(
                "boxes",
                {"box_id": {"S": box.box_id}},
                "offer_id = :copy AND #status = :ordered AND current_quantity = :qty",
                {":ordered": {"S": BoxStatus.ORDERED.value}, ":qty": {"N": str(box.current_quantity)}},
            )
            for box in state.copy_boxes
        ]
        items += [
            back_or_delete(
                "orders",
                {"order_id": {"S": order.order_id}},
                "offer_id = :copy AND #status = :read_status AND box_id = :box",
                {":read_status": {"S": order.status}, ":box": {"S": order.box_id}},
            )
            for order in state.copy_orders
        ]
        items += [
            {
                "ConditionCheck": {
                    "TableName": f"{self.table_prefix}-boxes",
                    "Key": {"box_id": {"S": box.box_id}},
                    "ConditionExpression": "offer_id = :original AND #status = :ordered",
                    "ExpressionAttributeNames": names,
                    "ExpressionAttributeValues": {":original": original_id, ":ordered": {"S": BoxStatus.ORDERED.value}},
                }
            }
            for box in state.original_boxes
            if box.box_id in state.original_box_ids
        ]
        return self._write_split(items, original.offer_id, "Cancelling the split")

    def claim_split_finish(self, original: Offer, copy_id: int) -> bool:
        """Mark that finishing the split began (offer-split-design.md, B9): only while the split with ``copy_id`` is
        pending and nobody began finishing it. True when this call set the mark; False when it was already set, the
        split is no longer pending, or the write failed."""
        try:
            self.table.update_item(
                Key={"offer_id": original.offer_id},
                UpdateExpression="SET split_finishing = :true",
                ConditionExpression=(
                    "split_pending = :true AND split_partner = :copy "
                    "AND (attribute_not_exists(split_finishing) OR split_finishing = :false)"
                ),
                ExpressionAttributeValues={":true": True, ":false": False, ":copy": copy_id},
            )
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                logger.error(f"Finishing the split of offer {original.offer_id} failed: {e.response['Error']['Code']}")
            return False
        except Exception as e:
            logger.error(f"Finishing the split of offer {original.offer_id} failed: {type(e).__name__}")
            return False
        OfferCache.invalidate_cache()
        return True

    def update_during_split(self, original_id: int, offer_id: int, updates: dict[str, Any]) -> bool:
        """Change the name, price or description of an offer of a pending split (the split screen, D14): only while
        the split is pending and nobody began finishing it (B9), so a change cannot come after the new prices were
        written. One transaction: the offer, and a check of the original when the offer is the copy."""
        serializer = TypeSerializer()
        guard = "split_pending = :true AND (attribute_not_exists(split_finishing) OR split_finishing = :false)"
        flags = {":true": {"BOOL": True}, ":false": {"BOOL": False}}
        names = {f"#u{n}": attribute for n, attribute in enumerate(updates)}
        values = {f":u{n}": serializer.serialize(value) for n, value in enumerate(updates.values())}
        update: dict[str, Any] = {
            "TableName": self.table_name,
            "Key": {"offer_id": {"N": str(offer_id)}},
            "UpdateExpression": "SET " + ", ".join(f"#u{n} = :u{n}" for n in range(len(updates))),
            "ExpressionAttributeNames": names,
        }
        if offer_id == original_id:
            update["ConditionExpression"] = guard
            update["ExpressionAttributeValues"] = {**values, **flags}
            items = [{"Update": update}]
        else:
            update["ConditionExpression"] = "split_pending = :true AND split_partner = :original"
            update["ExpressionAttributeValues"] = {
                **values,
                ":true": flags[":true"],
                ":original": {"N": str(original_id)},
            }
            check = {
                "TableName": self.table_name,
                "Key": {"offer_id": {"N": str(original_id)}},
                "ConditionExpression": guard,
                "ExpressionAttributeValues": flags,
            }
            items = [{"Update": update}, {"ConditionCheck": check}]
        return self._write_split(items, offer_id, "Editing an offer of a split") is SplitWrite.DONE

    def close_split(self, original: Offer, copy: Offer) -> SplitWrite:
        """The last write of a finish (D4, D10): split_pending off on both offers, the boxes of the split and the
        finishing mark cleared; kind, partner and role stay. Only while finishing the split between these two offers
        is under way."""
        true, false = {"BOOL": True}, {"BOOL": False}
        items = [
            {
                "Update": {
                    "TableName": self.table_name,
                    "Key": {"offer_id": {"N": str(original.offer_id)}},
                    "UpdateExpression": (
                        "SET split_pending = :false, split_box_ids = :none REMOVE split_finishing, split_old_name"
                    ),
                    "ConditionExpression": (
                        "split_pending = :true AND split_finishing = :true AND split_partner = :copy"
                    ),
                    "ExpressionAttributeValues": {
                        ":true": true,
                        ":false": false,
                        ":none": {"L": []},
                        ":copy": {"N": str(copy.offer_id)},
                    },
                }
            },
            {
                "Update": {
                    "TableName": self.table_name,
                    "Key": {"offer_id": {"N": str(copy.offer_id)}},
                    "UpdateExpression": "SET split_pending = :false",
                    "ConditionExpression": "split_partner = :original",
                    "ExpressionAttributeValues": {":false": false, ":original": {"N": str(original.offer_id)}},
                }
            },
        ]
        return self._write_split(items, original.offer_id, "Closing the split")

    @staticmethod
    def _item_to_offer(item: dict[str, Any]) -> Offer:
        """An offer from a stored item. DynamoDB returns numbers as Decimal: the box size and the split partner are
        plain ints. An item stored before the split fields existed (offer-split-design.md, OS-1) gets their defaults
        from the dataclass."""
        if "wholesale_box_size" in item:
            item["wholesale_box_size"] = int(item["wholesale_box_size"])
        if item.get("split_partner") is not None:
            item["split_partner"] = int(item["split_partner"])
        for flag in ("split_pending", "split_finishing"):
            if flag in item:
                item[flag] = bool(item[flag])
        if "split_box_ids" in item:
            item["split_box_ids"] = list(item["split_box_ids"])
        # An offer stored before packaging existed, or with no known packaging, is a can
        if item.get("packaging") not in (Packaging.CAN.value, Packaging.BOTTLE.value):
            item["packaging"] = Packaging.CAN.value
        # Remove deprecated fields for backward compatibility
        item.pop("min_quantity_breakeven", None)
        return Offer(**item)

    def get_offer(self, offer_id: int) -> Offer | None:
        try:
            # Ensure offer_id is an integer (handle float inputs)
            offer_id = int(offer_id)
            response = self.table.get_item(Key={"offer_id": offer_id})
            if "Item" in response:
                return self._item_to_offer(response["Item"])
            return None
        except Exception as e:
            logger.error(f"Error getting offer: {e}")
            return None

    def list_offers(self) -> list[Offer]:
        """Get all offers with caching"""
        # Pass self as 'db' because OfferCache expects an object with _list_offers_uncached
        return OfferCache.get_offers(self)

    def _list_offers_uncached(self) -> list[Offer]:
        """Internal method to get offers without caching (called by OfferCache)"""
        try:
            offers = []
            for item in self._scan_items(ConsistentRead=True):
                offers.append(self._item_to_offer(item))
            return offers
        except Exception as e:
            logger.error(f"Error listing offers: {e}")
            return []

    def update_offer(self, offer_id: int, updates: dict[str, Any]) -> bool:
        try:
            # A new name with a bottle size (75cl, 37,5cl) makes the offer a bottle; a name without one changes nothing
            if "packaging" not in updates and name_says_bottle(updates.get("name")):
                updates = {**updates, "packaging": Packaging.BOTTLE.value}
            update_expression = "SET "
            expression_values = {}
            expression_names = {}

            for key, value in updates.items():
                update_expression += f"#{key} = :{key}, "
                expression_values[f":{key}"] = value
                expression_names[f"#{key}"] = key

            update_expression = update_expression.rstrip(", ")

            self.table.update_item(
                Key={"offer_id": offer_id},
                UpdateExpression=update_expression,
                ExpressionAttributeNames=expression_names,
                ExpressionAttributeValues=expression_values,
            )

            # Invalidate cache AFTER successful update
            OfferCache.invalidate_cache()

            return True
        except Exception as e:
            logger.error(f"Error updating offer: {e}")
            return False

    def publish_draft(self, offer_id: int, active_status: str, draft_status: str) -> bool | None:
        """Set a draft offer to active, only while it is still a draft (a conditional write).

        Returns True when this call published it, False when the offer was no longer a draft (another publish won),
        and None when the write failed for another reason.
        """
        try:
            self.table.update_item(
                Key={"offer_id": offer_id},
                UpdateExpression="SET #status = :active",
                ConditionExpression="#status = :draft",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={":active": active_status, ":draft": draft_status},
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            logger.error(f"Error publishing offer {offer_id}: {e.response['Error']['Code']}")
            return None
        except Exception as e:
            logger.error(f"Error publishing offer {offer_id}: {type(e).__name__}")
            return None
        OfferCache.invalidate_cache()
        return True

    def append_offer_image(self, offer_id: int, image_url: str) -> bool:
        """Atomically append an image to offer's images list"""
        try:
            self.table.update_item(
                Key={"offer_id": offer_id},
                UpdateExpression="SET images = list_append(if_not_exists(images, :empty_list), :new_image)",
                ExpressionAttributeValues={":new_image": [image_url], ":empty_list": []},
            )

            # Invalidate cache
            OfferCache.invalidate_cache()

            return True
        except Exception as e:
            logger.error(f"Error appending image to offer: {e}")
            return False

    def delete_offer(self, offer_id: int) -> bool:
        try:
            self.table.delete_item(Key={"offer_id": offer_id})
            OfferCache.invalidate_cache()
            return True
        except Exception as e:
            logger.error(f"Error deleting offer: {e}")
            return False
