import logging
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from models.entities import Box, BoxStatus, Order, OrderStatus
from repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)

# Global secondary indexes of the orders table (template.yaml)
STATUS_INDEX = "status-index"
BOX_INDEX = "box-index"

INDEX_UNAVAILABLE_CODES = ("ValidationException", "ResourceNotFoundException")


class OrderRepository(BaseRepository):
    def __init__(self):
        super().__init__("orders")

    def _query_index(
        self,
        index_name: str,
        key_name: str,
        value: Any,
        projection: str | None = None,
        names: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """The items whose ``key_name`` equals ``value``, read through the index ``index_name``.

        While the index does not exist yet or is still being built (the deploy that adds it), the same items are
        found with a scan: slower, but the same answer, so a deploy never makes a list come out empty.
        Every other database error is raised.
        """
        params: dict[str, Any] = {
            "ExpressionAttributeNames": {"#key": key_name, **(names or {})},
            "ExpressionAttributeValues": {":value": value},
        }
        if projection:
            params["ProjectionExpression"] = projection
        try:
            return self._query_items(IndexName=index_name, KeyConditionExpression="#key = :value", **params)
        except ClientError as e:
            error = e.response.get("Error", {})
            # DynamoDB says "ValidationException: The table does not have the specified index" or "Cannot read from
            # backfilling global secondary index"; the test database says "ResourceNotFoundException: Invalid index".
            # The index name in the message keeps a missing table or other errors out of this.
            index_unavailable = error.get("Code") in INDEX_UNAVAILABLE_CODES and index_name in error.get("Message", "")
            if not index_unavailable:
                raise
            logger.warning(f"Index {index_name} is not available yet, scanning the table instead: {error['Message']}")
            return self._scan_items(FilterExpression="#key = :value", **params)

    def create_with_box_increment(self, order: Order, box_id: str, quantity: int, max_capacity: int) -> bool:
        """Write the order and add its quantity to the box in one transaction: both or neither.

        The box update keeps the capacity guard, so a transaction that would overfill the box is rejected as a
        whole. Returns False when it was rejected or failed.
        """
        serializer = TypeSerializer()
        order_item = {k: serializer.serialize(v) for k, v in self._prepare_item(order.__dict__).items()}

        # A plain low-level client: the resource's client applies its own (de)serialization, which would
        # double-wrap the already-serialized items.
        client = boto3.client("dynamodb")
        try:
            client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self.table_name,
                            "Item": order_item,
                            "ConditionExpression": "attribute_not_exists(order_id)",
                        }
                    },
                    {
                        "Update": {
                            "TableName": f"{self.table_prefix}-boxes",
                            "Key": {"box_id": {"S": box_id}},
                            "UpdateExpression": "ADD current_quantity :delta",
                            "ConditionExpression": "attribute_exists(box_id) AND current_quantity <= :threshold",
                            "ExpressionAttributeValues": {
                                ":delta": {"N": str(quantity)},
                                ":threshold": {"N": str(max_capacity - quantity)},
                            },
                        }
                    },
                ]
            )
            return True
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
                logger.warning(f"Order+box transaction rejected for box {box_id}: {e}")
            else:
                logger.error(f"Order+box transaction failed for box {box_id}: {e}")
            return False
        except Exception as e:
            logger.error(f"Order+box transaction failed for box {box_id}: {e}")
            return False

    def create_with_boxes(
        self, orders: list[Order], new_boxes: list[Box], increments: list[tuple[str, int, int]]
    ) -> bool:
        """Write the orders of one request, the new boxes they need and the increments of the existing boxes
        (box id, units, capacity) in one transaction: all or nothing.

        The new boxes are written with their quantity already set, so a rejected request leaves no empty box behind.
        Each increment keeps the capacity guard: when another request took the room in the meantime, the whole
        transaction is rejected and False is returned (the caller can read the boxes again). A transaction holds at
        most 100 items; with the order limit a request has far fewer.
        """
        serializer = TypeSerializer()

        def put(table_name: str, entity, key: str) -> dict[str, Any]:
            item = {k: serializer.serialize(v) for k, v in self._prepare_item(entity.__dict__).items()}
            return {
                "Put": {"TableName": table_name, "Item": item, "ConditionExpression": f"attribute_not_exists({key})"}
            }

        items = [put(f"{self.table_prefix}-boxes", box, "box_id") for box in new_boxes]
        items += [put(self.table_name, order, "order_id") for order in orders]
        items += [
            {
                "Update": {
                    "TableName": f"{self.table_prefix}-boxes",
                    "Key": {"box_id": {"S": box_id}},
                    "UpdateExpression": "ADD current_quantity :delta",
                    "ConditionExpression": "attribute_exists(box_id) AND current_quantity <= :threshold",
                    "ExpressionAttributeValues": {
                        ":delta": {"N": str(units)},
                        ":threshold": {"N": str(capacity - units)},
                    },
                }
            }
            for box_id, units, capacity in increments
        ]
        try:
            boto3.client("dynamodb").transact_write_items(TransactItems=items)
            return True
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
                logger.warning(f"Order request of {len(orders)} orders rejected: {code}")
            else:
                logger.error(f"Order request of {len(orders)} orders failed: {code}")
            return False
        except Exception as e:
            logger.error(f"Order request of {len(orders)} orders failed: {type(e).__name__}")
            return False

    def move_to_box(
        self,
        order_id: str,
        quantity: int,
        from_box_id: str,
        to_box_id: str,
        to_max_capacity: int,
        box_statuses: tuple[str, ...],
        order_status: str = OrderStatus.PENDING.value,
    ) -> bool:
        """Move an order (pending, unless ``order_status`` says otherwise) to another box, with the quantities of
        both boxes, in one transaction.

        Rejected as a whole when the order no longer has ``order_status`` and ``quantity`` in ``from_box_id``, the
        new box would overfill, or either box is no longer in one of ``box_statuses`` (ordered at the wholesaler in
        the meantime).
        """
        from datetime import UTC, datetime

        statuses = {f":box_status_{i}": {"S": status} for i, status in enumerate(box_statuses)}
        in_statuses = f"#status IN ({', '.join(statuses)})"
        client = boto3.client("dynamodb")
        try:
            client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": {"order_id": {"S": order_id}},
                            "UpdateExpression": "SET box_id = :to, update_date = :now",
                            "ConditionExpression": "box_id = :from AND #status = :order_status AND quantity = :qty",
                            "ExpressionAttributeNames": {"#status": "status"},
                            "ExpressionAttributeValues": {
                                ":to": {"S": to_box_id},
                                ":from": {"S": from_box_id},
                                ":order_status": {"S": order_status},
                                ":qty": {"N": str(quantity)},
                                ":now": {"S": datetime.now(UTC).isoformat()},
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": f"{self.table_prefix}-boxes",
                            "Key": {"box_id": {"S": to_box_id}},
                            "UpdateExpression": "ADD current_quantity :quantity",
                            "ConditionExpression": f"current_quantity <= :threshold AND {in_statuses}",
                            "ExpressionAttributeNames": {"#status": "status"},
                            "ExpressionAttributeValues": {
                                ":quantity": {"N": str(quantity)},
                                ":threshold": {"N": str(to_max_capacity - quantity)},
                                **statuses,
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": f"{self.table_prefix}-boxes",
                            "Key": {"box_id": {"S": from_box_id}},
                            "UpdateExpression": "ADD current_quantity :minus",
                            "ConditionExpression": f"current_quantity >= :quantity AND {in_statuses}",
                            "ExpressionAttributeNames": {"#status": "status"},
                            "ExpressionAttributeValues": {
                                ":minus": {"N": str(-quantity)},
                                ":quantity": {"N": str(quantity)},
                                **statuses,
                            },
                        }
                    },
                ]
            )
            return True
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
                logger.warning(f"Moving order {order_id} to box {to_box_id} was rejected: {code}")
            else:
                logger.error(f"Moving order {order_id} to box {to_box_id} failed: {code}")
            return False
        except Exception as e:
            logger.error(f"Moving order {order_id} to box {to_box_id} failed: {type(e).__name__}")
            return False

    def cancel_items(self, order: Order) -> list[dict[str, Any]]:
        """The transaction items that cancel ``order`` and take its units off its box.

        The order is only cancelled while it still has the status, box and quantity it was read with, so a
        second cancel (an old confirmation tapped again, a retried webhook) changes nothing; the box only while it
        holds the units.
        """
        from datetime import UTC, datetime

        return [
            {
                "Update": {
                    "TableName": self.table_name,
                    "Key": {"order_id": {"S": order.order_id}},
                    "UpdateExpression": "SET #status = :cancelled, update_date = :now",
                    "ConditionExpression": (
                        "#status = :status AND #status <> :cancelled AND box_id = :box AND quantity = :quantity"
                    ),
                    "ExpressionAttributeNames": {"#status": "status"},
                    "ExpressionAttributeValues": {
                        ":cancelled": {"S": OrderStatus.CANCELLED.value},
                        ":now": {"S": datetime.now(UTC).isoformat()},
                        ":status": {"S": order.status},
                        ":box": {"S": order.box_id},
                        ":quantity": {"N": str(order.quantity)},
                    },
                }
            },
            {
                "Update": {
                    "TableName": f"{self.table_prefix}-boxes",
                    "Key": {"box_id": {"S": order.box_id}},
                    "UpdateExpression": "ADD current_quantity :minus",
                    "ConditionExpression": "current_quantity >= :quantity",
                    "ExpressionAttributeValues": {
                        ":minus": {"N": str(-order.quantity)},
                        ":quantity": {"N": str(order.quantity)},
                    },
                }
            },
        ]

    def cancel_with_box(self, order: Order) -> bool:
        """Cancel the order and take its units off its box in one transaction (see cancel_items). False when the
        order changed since it was read (already cancelled), the box does not hold the units, or the write failed."""
        try:
            boto3.client("dynamodb").transact_write_items(TransactItems=self.cancel_items(order))
            return True
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
                logger.warning(f"Cancelling order {order.order_id} was rejected: it changed since it was read")
            else:
                logger.error(f"Cancelling order {order.order_id} failed: {code}")
            return False
        except Exception as e:
            logger.error(f"Cancelling order {order.order_id} failed: {type(e).__name__}")
            return False

    def price_item(self, order: Order, unit_price: Decimal, total_price: Decimal, credit_applied: Decimal) -> dict:
        """The transaction item that gives ``order`` a new price and credit, only while it still has the status,
        quantity and credit it was read with (a payment or the delivery overview in between refuses it)"""
        from datetime import UTC, datetime

        read_credit = order.credit_applied or Decimal("0")
        credit_condition = "credit_applied = :read_credit"
        if read_credit == 0:
            credit_condition = f"(attribute_not_exists(credit_applied) OR {credit_condition})"
        return {
            "Update": {
                "TableName": self.table_name,
                "Key": {"order_id": {"S": order.order_id}},
                "UpdateExpression": (
                    "SET unit_price = :unit, total_price = :total, credit_applied = :credit, update_date = :now"
                ),
                "ConditionExpression": f"#status = :read_status AND quantity = :read_qty AND {credit_condition}",
                "ExpressionAttributeNames": {"#status": "status"},
                "ExpressionAttributeValues": {
                    ":unit": {"N": str(unit_price)},
                    ":total": {"N": str(total_price)},
                    ":credit": {"N": str(credit_applied)},
                    ":now": {"S": datetime.now(UTC).isoformat()},
                    ":read_status": {"S": order.status},
                    ":read_qty": {"N": str(order.quantity)},
                    ":read_credit": {"N": str(read_credit)},
                },
            }
        }

    def set_price_as_read(self, order: Order, unit_price: Decimal, total_price: Decimal) -> bool:
        """Give the order a new price, its credit unchanged, only while it is as it was read (see price_item).
        False when it changed in the meantime or the write failed."""
        item = self.price_item(order, unit_price, total_price, order.credit_applied or Decimal("0"))
        try:
            boto3.client("dynamodb").transact_write_items(TransactItems=[item])
            return True
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
                logger.warning(f"Price of order {order.order_id} not set: it changed since it was read")
            else:
                logger.error(f"Setting the price of order {order.order_id} failed: {code}")
            return False
        except Exception as e:
            logger.error(f"Setting the price of order {order.order_id} failed: {type(e).__name__}")
            return False

    def set_prices_as_read(self, prices: list[tuple[Order, Decimal, Decimal]]) -> bool:
        """Give each order its new unit and total price, its credit unchanged, each only while it is as it was read
        (see price_item), in transactions of at most 100 orders (offer-split-design.md, D10). Writing the same price
        again changes nothing, so after a failure the whole list can be written again. False when a part was refused
        or failed: the parts after it are not written."""
        for start in range(0, len(prices), 100):
            part = prices[start : start + 100]
            items = [
                self.price_item(order, unit, total, order.credit_applied or Decimal("0")) for order, unit, total in part
            ]
            try:
                boto3.client("dynamodb").transact_write_items(TransactItems=items)
            except ClientError as e:
                code = e.response["Error"]["Code"]
                if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
                    logger.warning(f"New prices for {len(part)} orders rejected: an order changed since it was read")
                else:
                    logger.error(f"New prices for {len(part)} orders failed: {code}")
                return False
            except Exception as e:
                logger.error(f"New prices for {len(part)} orders failed: {type(e).__name__}")
                return False
        return True

    def update_as_read(self, order: Order, updates: dict[str, Any], box_delta: int = 0) -> bool:
        """Set ``updates`` on the order only while it still has the status, box and quantity it was read with, and
        add ``box_delta`` to its box's count in the same transaction (a negative delta only while the box holds
        those units). False when the order changed in the meantime or the write failed."""
        from datetime import UTC, datetime

        serializer = TypeSerializer()
        updates = {**updates, "update_date": datetime.now(UTC).isoformat()}
        names = {"#status": "status", **{f"#u{n}": attribute for n, attribute in enumerate(updates)}}
        values = {f":u{n}": serializer.serialize(value) for n, value in enumerate(updates.values())}
        items: list[dict[str, Any]] = [
            {
                "Update": {
                    "TableName": self.table_name,
                    "Key": {"order_id": {"S": order.order_id}},
                    "UpdateExpression": "SET " + ", ".join(f"#u{n} = :u{n}" for n in range(len(updates))),
                    "ConditionExpression": "#status = :read_status AND box_id = :read_box AND quantity = :read_qty",
                    "ExpressionAttributeNames": names,
                    "ExpressionAttributeValues": {
                        **values,
                        ":read_status": {"S": order.status},
                        ":read_box": {"S": order.box_id},
                        ":read_qty": {"N": str(order.quantity)},
                    },
                }
            }
        ]
        if box_delta:
            items.append(
                {
                    "Update": {
                        "TableName": f"{self.table_prefix}-boxes",
                        "Key": {"box_id": {"S": order.box_id}},
                        "UpdateExpression": "ADD current_quantity :delta",
                        "ConditionExpression": "current_quantity >= :least",
                        "ExpressionAttributeValues": {
                            ":delta": {"N": str(box_delta)},
                            ":least": {"N": str(max(-box_delta, 0))},
                        },
                    }
                }
            )
        try:
            boto3.client("dynamodb").transact_write_items(TransactItems=items)
            return True
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
                logger.warning(f"Order {order.order_id} was not updated: it changed since it was read")
            else:
                logger.error(f"Updating order {order.order_id} failed: {code}")
            return False
        except Exception as e:
            logger.error(f"Updating order {order.order_id} failed: {type(e).__name__}")
            return False

    def split(self, order: Order, kept_quantity: int, kept_status: str, rest: Order) -> bool:
        """Split an order in one transaction: it keeps ``kept_quantity`` units (all received, at its unit price,
        with ``kept_status``), and ``rest`` is written as an order of its own with the other units.

        Only while the order still has the status and quantity it was read with, so a second delivery cannot split
        it again. The box keeps its quantity: the units stay in it. Returns False when rejected or failed.
        """
        serializer = TypeSerializer()
        rest_item = {k: serializer.serialize(v) for k, v in self._prepare_item(rest.__dict__).items()}
        client = boto3.client("dynamodb")  # plain low-level client, as in create_with_box_increment
        try:
            client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": {"order_id": {"S": order.order_id}},
                            "UpdateExpression": (
                                "SET quantity = :kept, received_quantity = :kept, total_price = :total, "
                                "#status = :kept_status"
                            ),
                            "ConditionExpression": "#status = :status AND quantity = :quantity",
                            "ExpressionAttributeNames": {"#status": "status"},
                            "ExpressionAttributeValues": {
                                ":kept": {"N": str(kept_quantity)},
                                ":total": {"N": str(order.unit_price * kept_quantity)},
                                ":kept_status": {"S": kept_status},
                                ":status": {"S": order.status},
                                ":quantity": {"N": str(order.quantity)},
                            },
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.table_name,
                            "Item": rest_item,
                            "ConditionExpression": "attribute_not_exists(order_id)",
                        }
                    },
                ]
            )
            return True
        except ClientError as e:
            logger.error(f"Splitting order {order.order_id} failed: {e.response['Error']['Code']}")
            return False
        except Exception as e:
            logger.error(f"Splitting order {order.order_id} failed: {type(e).__name__}")
            return False

    def revert_delivery(
        self, offer_id: int, offer_status: str, new_offer_status: str, box_ids: list[str], orders: list[Order]
    ) -> bool:
        """Set a delivery back to waiting for the wholesaler in one transaction: the delivered boxes ``box_ids``
        become ordered again, each of ``orders`` becomes ordered with nothing received, and the offer gets
        ``new_offer_status``.

        Only while everything is as it was read: each box still delivered, each order still with its status and box,
        the offer still with ``offer_status``. Otherwise nothing is written and False is returned. A transaction
        holds at most 100 items: a larger delivery is refused as a whole.
        """
        from datetime import UTC, datetime

        now = {"S": datetime.now(UTC).isoformat()}
        names = {"#status": "status"}
        items: list[dict[str, Any]] = [
            {
                "Update": {
                    "TableName": f"{self.table_prefix}-boxes",
                    "Key": {"box_id": {"S": box_id}},
                    "UpdateExpression": "SET #status = :ordered",
                    "ConditionExpression": "#status = :delivered",
                    "ExpressionAttributeNames": names,
                    "ExpressionAttributeValues": {
                        ":ordered": {"S": BoxStatus.ORDERED.value},
                        ":delivered": {"S": BoxStatus.DELIVERED.value},
                    },
                }
            }
            for box_id in box_ids
        ]
        items += [
            {
                "Update": {
                    "TableName": self.table_name,
                    "Key": {"order_id": {"S": order.order_id}},
                    "UpdateExpression": "SET #status = :ordered, received_quantity = :none, update_date = :now",
                    "ConditionExpression": "#status = :status AND box_id = :box",
                    "ExpressionAttributeNames": names,
                    "ExpressionAttributeValues": {
                        ":ordered": {"S": OrderStatus.ORDERED.value},
                        ":none": {"N": "0"},
                        ":now": now,
                        ":status": {"S": order.status},
                        ":box": {"S": order.box_id},
                    },
                }
            }
            for order in orders
        ]
        items.append(
            {
                "Update": {
                    "TableName": f"{self.table_prefix}-offers",
                    "Key": {"offer_id": {"N": str(offer_id)}},
                    "UpdateExpression": "SET #status = :new",
                    "ConditionExpression": "#status = :old",
                    "ExpressionAttributeNames": names,
                    "ExpressionAttributeValues": {":new": {"S": new_offer_status}, ":old": {"S": offer_status}},
                }
            }
        )
        if len(items) > 100:
            logger.warning(f"Reverting the delivery of offer {offer_id} needs {len(items)} writes: refused")
            return False
        try:
            boto3.client("dynamodb").transact_write_items(TransactItems=items)
            return True
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("TransactionCanceledException", "ConditionalCheckFailedException"):
                logger.warning(f"Reverting the delivery of offer {offer_id} rejected: it changed since it was read")
            else:
                logger.error(f"Reverting the delivery of offer {offer_id} failed: {code}")
            return False
        except Exception as e:
            logger.error(f"Reverting the delivery of offer {offer_id} failed: {type(e).__name__}")
            return False

    def create_order(self, order: Order) -> Order | None:
        try:
            item = self._prepare_item(order.__dict__)
            self.table.put_item(Item=item)
            return order
        except Exception as e:
            logger.error(f"Error creating order: {e}")
            return None

    def get_order(self, order_id: str) -> Order | None:
        try:
            response = self.table.get_item(Key={"order_id": order_id})
            if "Item" in response:
                return Order(**response["Item"])
            return None
        except Exception as e:
            logger.error(f"Error getting order: {e}")
            return None

    def get_orders_by_customer(self, customer_id: str, strict: bool = False) -> list[Order]:
        """Orders of a customer. ``strict`` re-raises database errors instead of returning an empty list,
        for callers (the data export) that must not mistake a failed read for "no orders"."""
        try:
            # Every page: a data export must contain every order, not just the first 1 MB
            items = self._query_items(
                IndexName="customer-index", KeyConditionExpression=Key("customer_id").eq(customer_id)
            )
            return [Order(**item) for item in items]
        except Exception as e:
            logger.error(f"Error getting orders by customer: {e}")
            if strict:
                raise
            return []

    def get_orders_by_offer(self, offer_id: int) -> list[Order]:
        try:
            items = self._query_items(IndexName="offer-index", KeyConditionExpression=Key("offer_id").eq(offer_id))
            return [Order(**item) for item in items]
        except Exception as e:
            logger.error(f"Error getting orders by offer: {e}")
            return []

    def get_orders_by_box(self, box_id: str) -> list[Order]:
        try:
            return [Order(**item) for item in self._query_index(BOX_INDEX, "box_id", box_id)]
        except Exception as e:
            logger.error(f"Error getting orders by box: {e}")
            return []

    def get_orders_by_status(self, status: str) -> list[Order]:
        """All orders with this status, whatever the offer, box or customer"""
        try:
            return [Order(**item) for item in self._query_index(STATUS_INDEX, "status", status)]
        except Exception as e:
            logger.error(f"Error getting orders by status: {e}")
            return []

    def get_all_orders(self, statuses: list[str] | None = None) -> list[Order]:
        projection = "order_id, offer_id, quantity, #status, customer_id, box_id, unit_price, total_price"
        try:
            if statuses:
                items: list[dict[str, Any]] = []
                for status in dict.fromkeys(statuses):  # each status once, in the order given
                    items.extend(self._query_index(STATUS_INDEX, "status", status, projection, {"#status": "status"}))
            else:
                items = self._scan_items(
                    ProjectionExpression=projection, ExpressionAttributeNames={"#status": "status"}
                )
            return [Order(**item) for item in items]
        except Exception as e:
            logger.error(f"Error getting all orders: {e}")
            return []

    def update_order(self, order_id: str, updates: dict[str, Any]) -> bool:
        try:
            from datetime import UTC, datetime

            updates = updates.copy()
            updates["update_date"] = datetime.now(UTC).isoformat()

            update_expression = "SET "
            expression_values = {}
            expression_names = {}

            for key, value in updates.items():
                update_expression += f"#{key} = :{key}, "
                expression_values[f":{key}"] = value
                expression_names[f"#{key}"] = key

            update_expression = update_expression.rstrip(", ")

            self.table.update_item(
                Key={"order_id": order_id},
                UpdateExpression=update_expression,
                ExpressionAttributeNames=expression_names,
                ExpressionAttributeValues=expression_values,
            )
            return True
        except Exception as e:
            logger.error(f"Error updating order: {e}")
            return False

    def delete_order(self, order_id: str) -> bool:
        try:
            self.table.delete_item(Key={"order_id": order_id})
            return True
        except Exception as e:
            logger.error(f"Error deleting order: {e}")
            return False

    def batch_get_orders(self, order_ids: list[str]) -> list[Order]:
        """Batch fetch orders using batch_get_item. Returns list of orders."""
        try:
            import boto3

            dynamodb = boto3.resource("dynamodb")
            orders = []

            # Process in batches of 100 (DynamoDB limit)
            for i in range(0, len(order_ids), 100):
                batch = order_ids[i : i + 100]
                response = dynamodb.batch_get_item(
                    RequestItems={self.table.name: {"Keys": [{"order_id": oid} for oid in batch]}}
                )
                items = response.get("Responses", {}).get(self.table.name, [])
                orders.extend([Order(**item) for item in items])

            return orders
        except Exception as e:
            logger.error(f"Error batch getting orders: {e}")
            return []

    def batch_update_order_status(
        self, order_ids: list[str], status: str, from_status: str | None = None, also: dict[str, Any] | None = None
    ) -> list[str]:
        """Set the status of many orders. Returns the ids of the orders that were updated.

        With ``from_status`` an order is only updated while it still has that status: one that was cancelled, paid
        or moved since its id was collected keeps its status and is left out of the result. ``also`` are other
        attributes set in the same write.
        """
        try:
            from datetime import UTC, datetime

            updated: list[str] = []
            update_date = datetime.now(UTC).isoformat()
            condition: dict[str, Any] = {}
            values: dict[str, Any] = {":status": status, ":update_date": update_date}
            names = {"#status": "status", "#update_date": "update_date"}
            expression = "SET #status = :status, #update_date = :update_date"
            for n, (attribute, value) in enumerate((also or {}).items()):
                names[f"#also{n}"] = attribute
                values[f":also{n}"] = value
                expression += f", #also{n} = :also{n}"
            if from_status:
                condition = {"ConditionExpression": "#status = :from_status"}
                values[":from_status"] = from_status

            # Process in smaller batches to avoid throttling
            for i in range(0, len(order_ids), 10):
                batch = order_ids[i : i + 10]

                for order_id in batch:
                    try:
                        self.table.update_item(
                            Key={"order_id": order_id},
                            UpdateExpression=expression,
                            ExpressionAttributeNames=names,
                            ExpressionAttributeValues=values,
                            **condition,
                        )
                        updated.append(order_id)
                    except ClientError as batch_error:
                        if batch_error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                            logger.info(f"Order {order_id} is no longer {from_status}: left as it is")
                        else:
                            logger.error(f"Batch update error for {order_id}: {batch_error.response['Error']['Code']}")
                    except Exception as batch_error:
                        logger.error(f"Batch update error for {order_id}: {type(batch_error).__name__}")

            return updated
        except Exception as e:
            logger.error(f"Error in batch update: {type(e).__name__}")
            return []
