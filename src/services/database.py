import logging
import os
from datetime import datetime
from decimal import Decimal
from typing import Any

from models.entities import (
    AuthorizationStatus,
    BinRule,
    Box,
    BoxStatus,
    Customer,
    Feedback,
    Offer,
    OfferStatus,
    Order,
    OrderStatus,
    SplitRole,
    Supplier,
)
from repositories.bin_rule_repository import BinRuleRepository
from repositories.box_repository import BoxRepository
from repositories.credit_repository import CreditRepository
from repositories.customer_repository import CustomerRepository
from repositories.edit_context_repository import EditContextRepository
from repositories.feedback_repository import FeedbackRepository
from repositories.notification_repository import NotificationRepository
from repositories.offer_repository import OfferRepository
from repositories.order_history_repository import OrderHistoryRepository
from repositories.order_repository import OrderRepository
from repositories.pending_member_repository import PendingMemberRepository
from repositories.processed_update_repository import ProcessedUpdateRepository
from repositories.supplier_repository import SupplierRepository
from repositories.system_repository import SystemRepository
from services.box_refill import REFILLABLE_BOX_STATUSES
from services.image_store import ImageStore
from services.offer_cache import OfferCache
from services.offer_split import (
    MAX_TRANSACTION_ITEMS,
    FinishResult,
    SplitState,
    SplitWrite,
    boxes_to_move,
    build_move_copy,
    build_split_copy,
    copy_transaction_size,
    involved_orders,
    move_transaction_size,
    ordered_boxes,
)
from services.purchase_events import PurchaseEvents

logger = logging.getLogger(__name__)


class DynamoDBService:
    def __init__(self):
        self.table_prefix = os.environ.get("DYNAMODB_TABLE_PREFIX", "ubbc-bot-test")
        self.images = ImageStore()

        # Initialize repositories
        self.system_repo = SystemRepository()
        self.supplier_repo = SupplierRepository()
        self.offer_repo = OfferRepository(self.system_repo)
        self.customer_repo = CustomerRepository(self.system_repo)
        self.box_repo = BoxRepository()
        self.order_repo = OrderRepository()
        self.order_history_repo = OrderHistoryRepository()
        self.credit_repo = CreditRepository()
        self.notification_repo = NotificationRepository()
        self.edit_context_repo = EditContextRepository()
        self.bin_rule_repo = BinRuleRepository()
        self.feedback_repo = FeedbackRepository()
        self.processed_update_repo = ProcessedUpdateRepository()
        self.pending_member_repo = PendingMemberRepository()
        self.purchase_events = PurchaseEvents(self.order_history_repo, self.offer_repo)

    def _get_next_offer_id(self) -> int:
        """Get next auto-incrementing offer ID"""
        return self.system_repo.get_next_id("offer_id")

    def get_next_guest_id(self) -> int:
        """Get next auto-incrementing guest ID"""
        return self.system_repo.get_next_id("guest_id")

    # Supplier operations
    def create_supplier(self, supplier: Supplier) -> bool:
        return self.supplier_repo.create_supplier(supplier)

    def get_supplier(self, supplier_id: str) -> Supplier | None:
        return self.supplier_repo.get_supplier(supplier_id)

    def get_supplier_by_name(self, name: str) -> Supplier | None:
        return self.supplier_repo.get_supplier_by_name(name)

    def update_supplier(self, supplier_id: str, updates: dict[str, Any]) -> bool:
        return self.supplier_repo.update_supplier(supplier_id, updates)

    def list_suppliers(self) -> list[Supplier]:
        return self.supplier_repo.list_suppliers()

    # Offer operations
    def create_offer(self, offer: Offer) -> bool:
        return self.offer_repo.create_offer(offer)

    def create_instant_offer(self, offer: Offer, box: Box, order: Order) -> bool:
        """An offer, its delivered box and its first order in one write (see OfferRepository.create_with_box_and_order),
        then the ORDER_CREATED event, as for every new order"""
        if not self.offer_repo.create_with_box_and_order(offer, box, order):
            return False
        try:
            self.purchase_events.order_created(order)
        except Exception as e:
            logger.error(f"Instant offer {offer.offer_id} created but the analytics event failed: {type(e).__name__}")
        return True

    def create_split_copy(
        self, original: Offer, boxes: list[Box], orders: list[Order]
    ) -> tuple[SplitWrite, int | None]:
        """/split_offer, phase 1 (offer-split-design.md, OS-3): copy the offer with its ordered boxes and the orders
        in them that are not cancelled, in one transaction (see OfferRepository.create_split_copy).

        ``boxes`` and ``orders`` may be all of the offer: delivered rounds (D3) and cancelled orders are left out here.
        No ORDER_CREATED event: the copies are not new purchases (D7). Returns the outcome and the id of the copy.
        """
        split_boxes = ordered_boxes(boxes)
        box_ids = {box.box_id for box in split_boxes}
        split_orders = involved_orders(orders, box_ids)
        if copy_transaction_size(len(split_boxes), len(split_orders)) > MAX_TRANSACTION_ITEMS:
            return SplitWrite.TOO_LARGE, None
        copy, box_pairs, order_pairs = build_split_copy(original, self._get_next_offer_id(), split_boxes, split_orders)
        result = self.offer_repo.create_split_copy(original, copy, box_pairs, order_pairs)
        return result, copy.offer_id if result is SplitWrite.DONE else None

    def move_boxes_to_copy(
        self, original: Offer, boxes: list[Box], orders: list[Order], count: int
    ) -> tuple[SplitWrite, int | None]:
        """/move_boxes, phase 1 (offer-split-design.md, OS-4): the last ``count`` ordered boxes, with every order in
        them, go to a new copy of the offer in one transaction (see OfferRepository.move_boxes_to_copy).

        ``boxes`` and ``orders`` may be all of the offer. Both offers keep at least one ordered box (D5): another
        count is refused (FAILED) without writing. Returns the outcome and the id of the copy.
        """
        split_boxes = ordered_boxes(boxes)
        if not 1 <= count < len(split_boxes):
            logger.warning(f"Moving {count} of the {len(split_boxes)} ordered boxes of offer {original.offer_id}")
            return SplitWrite.FAILED, None
        moved = boxes_to_move(split_boxes, count)
        moved_ids = {box.box_id for box in moved}
        moved_orders = [order for order in orders if order.box_id in moved_ids]
        if move_transaction_size(len(moved), len(moved_orders)) > MAX_TRANSACTION_ITEMS:
            return SplitWrite.TOO_LARGE, None
        kept = [box.box_id for box in split_boxes if box.box_id not in moved_ids]
        copy = build_move_copy(original, self._get_next_offer_id())
        result = self.offer_repo.move_boxes_to_copy(original, copy, moved, moved_orders, kept)
        return result, copy.offer_id if result is SplitWrite.DONE else None

    def read_split(self, offer_id: int) -> SplitState | None:
        """Both offers of the split of ``offer_id`` (the original or the copy), with all their boxes and orders; None
        when the offer was never split or its partner no longer exists (offer-split-design.md, D4)"""
        offer = self.get_offer(offer_id)
        if not offer or not offer.split_kind or offer.split_partner is None:
            return None
        partner = self.get_offer(offer.split_partner)
        if not partner:
            return None
        original, copy = (offer, partner) if offer.split_role == SplitRole.ORIGINAL.value else (partner, offer)
        if original.split_partner != copy.offer_id or copy.split_partner != original.offer_id:
            return None  # an earlier split of this offer: its partner went on to another split
        return SplitState(
            original=original,
            copy=copy,
            original_boxes=self.get_boxes_by_offer(original.offer_id),
            copy_boxes=self.get_boxes_by_offer(copy.offer_id),
            original_orders=self.get_orders_by_offer(original.offer_id),
            copy_orders=self.get_orders_by_offer(copy.offer_id),
        )

    def cancel_split(self, offer_id: int) -> SplitWrite:
        """Undo the pending split of ``offer_id`` (the original or the copy): see cancel_split_as_read"""
        state = self.read_split(offer_id)
        if not state:
            return SplitWrite.NOT_PENDING
        return self.cancel_split_as_read(state)

    def cancel_split_as_read(self, state: SplitState) -> SplitWrite:
        """Undo a pending split as read (offer-split-design.md, OS-5; D12): only while every box and every order of
        the split that is not cancelled is still ordered, in one transaction (see OfferRepository.cancel_split). Then
        the images of the copy are removed; a failure there is logged and does not undo the cancel."""
        if not state.pending:
            return SplitWrite.NOT_PENDING
        if state.original.split_finishing:
            return SplitWrite.FINISHING
        if state.not_ordered() or not state.all_boxes_ordered():
            return SplitWrite.NOT_ORDERED
        result = self.offer_repo.cancel_split(state)
        if result is SplitWrite.DONE and not self.delete_offer_images(state.copy.offer_id):
            logger.error(f"Split of offer {state.original.offer_id} cancelled, the images of the copy stay")
        return result

    def update_split_offer(self, state: SplitState, offer_id: int, updates: dict[str, Any]) -> bool:
        """Change one offer of a pending split from the split screen, without announcing it (D14): only while the
        split is pending and not being finished (see OfferRepository.update_during_split)"""
        return self.offer_repo.update_during_split(state.original.offer_id, offer_id, updates)

    def finish_split(self, state: SplitState) -> FinishResult:
        """Finish a split as read (offer-split-design.md, OS-6; D10): every order of the split that is not cancelled
        gets the price of its offer, then split_pending goes off on both offers.

        Refused (PAYMENT_REQUESTED, nothing written) when an order of the split awaits payment or was paid. Otherwise
        the finish is first marked on the original (B9): ``first`` says whether this call set the mark; a finish after
        one that stopped halfway completes it with ``first`` False. The prices are written in parts (see
        OrderRepository.set_prices_as_read); when a part is refused the split stays pending and the finish can be
        tried again after reading the split again.
        """
        if not state.pending:
            return FinishResult(SplitWrite.NOT_PENDING)
        blocking = state.payment_requested()
        if blocking:
            return FinishResult(SplitWrite.PAYMENT_REQUESTED, blocking=blocking)
        first = self.offer_repo.claim_split_finish(state.original, state.copy.offer_id)
        if not first:
            current = self.get_offer(state.original.offer_id)
            if not current or not current.split_pending or not current.split_finishing:
                return FinishResult(SplitWrite.NOT_PENDING)
        if not self.order_repo.set_prices_as_read(state.new_prices()):
            return FinishResult(SplitWrite.CHANGED, first=first)
        return FinishResult(self.offer_repo.close_split(state.original, state.copy), first=first)

    def get_offer(self, offer_id: int) -> Offer | None:
        return self.offer_repo.get_offer(offer_id)

    def list_offers(self) -> list[Offer]:
        """Get all offers with caching"""
        return self.offer_repo.list_offers()

    def update_offer(self, offer_id: int, updates: dict[str, Any]) -> bool:
        return self.offer_repo.update_offer(offer_id, updates)

    def publish_draft_offer(self, offer_id: int) -> bool | None:
        """Draft → active in one conditional write: True when this call published it, False when it was no longer a
        draft, None when the write failed"""
        return self.offer_repo.publish_draft(offer_id, OfferStatus.ACTIVE.value, OfferStatus.DRAFT.value)

    def append_offer_image(self, offer_id: int, image_url: str) -> bool:
        """Atomically append an image to offer's images list"""
        return self.offer_repo.append_offer_image(offer_id, image_url)

    def delete_box(self, box_id: str) -> bool:
        return self.box_repo.delete_box(box_id)

    def delete_box_if_empty(self, box_id: str, statuses: tuple[str, ...] = REFILLABLE_BOX_STATUSES) -> bool:
        """Delete a box in one of ``statuses`` (by default: not yet ordered), only while it holds nothing"""
        return self.box_repo.delete_box_if_empty(box_id, statuses)

    # Customer operations
    def create_customer(self, customer: Customer) -> Customer | None:
        """Create customer and invalidate cache"""
        return self.customer_repo.create_customer(customer)

    def get_customer_by_telegram_id(self, telegram_user_id: int) -> Customer | None:
        """Get customer by telegram ID with caching"""
        return self.customer_repo.get_customer_by_telegram_id(telegram_user_id)

    # Box operations
    def create_box(self, box: Box) -> Box | None:
        return self.box_repo.create_box(box)

    def get_boxes_by_offer(self, offer_id: int) -> list[Box]:
        return self.box_repo.get_boxes_by_offer(offer_id)

    def update_box(self, box_id: str, updates: dict[str, Any]) -> bool:
        return self.box_repo.update_box(box_id, updates)

    def increment_box_quantity(self, box_id: str, delta: int, max_capacity: int) -> bool:
        return self.box_repo.increment_box_quantity(box_id, delta, max_capacity)

    def add_to_box_quantity(self, box_id: str, delta: int, max_capacity: int) -> int | None:
        """The quantity after the change, or None when it was rejected (see BoxRepository.add_to_box_quantity)"""
        return self.box_repo.add_to_box_quantity(box_id, delta, max_capacity)

    def mark_box_full_if_at_capacity(self, box_id: str) -> bool:
        return self.box_repo.mark_full_if_at_capacity(box_id)

    def reopen_box_if_below_capacity(self, box_id: str) -> bool:
        return self.box_repo.reopen_if_below_capacity(box_id)

    # Order operations
    def create_order(self, order: Order, admin_id: int = 0) -> Order | None:
        """Create order (records an ORDER_CREATED analytics event)"""
        try:
            result = self.order_repo.create_order(order)
            if result:
                self.purchase_events.order_created(order)
            return result
        except Exception as e:
            logger.error(f"Error creating order: {e}")
            return None

    def split_order(self, order: Order, kept_quantity: int, kept_status: str, rest: Order) -> bool:
        """Split an order in two in one transaction (see OrderRepository.split). No purchase event: the units were
        counted when the order was placed, and they stay ordered."""
        return self.order_repo.split(order, kept_quantity, kept_status, rest)

    def create_order_with_box_increment(
        self, order: Order, box_id: str, quantity: int, max_capacity: int, admin_id: int = 0
    ) -> Order | None:
        """Create an order and increment its box in a single DynamoDB transaction.

        Previously the order Put and the box quantity Update were two separate writes;
        if the second failed, an order could exist without its box being updated (or
        vice versa). TransactWriteItems makes both all-or-nothing, and the box Update
        keeps the capacity guard so a transaction that would overfill is rejected
        atomically. Audit logging runs only after the transaction commits.

        Returns the created Order on success, or None if the transaction failed
        (including the capacity guard rejecting it).
        """
        if not self.order_repo.create_with_box_increment(order, box_id, quantity, max_capacity):
            return None

        # The analytics event only after the atomic write has committed.
        try:
            self.purchase_events.order_created(order)
        except Exception as e:
            logger.error(f"Order created but the analytics event failed for {order.order_id}: {e}")

        return order

    def create_orders_in_boxes(
        self, orders: list[Order], new_boxes: list[Box], increments: list[tuple[str, int, int]]
    ) -> bool:
        """The orders of one request, its new boxes and the increments of the existing boxes in one transaction (see
        OrderRepository.create_with_boxes), then an ORDER_CREATED event per order"""
        if not self.order_repo.create_with_boxes(orders, new_boxes, increments):
            return False
        for order in orders:
            try:
                self.purchase_events.order_created(order)
            except Exception as e:
                logger.error(f"Order created but the analytics event failed for {order.order_id}: {type(e).__name__}")
        return True

    def move_order_to_box(
        self,
        order_id: str,
        quantity: int,
        from_box_id: str,
        to_box_id: str,
        to_max_capacity: int,
        order_status: str = OrderStatus.PENDING.value,
        box_statuses: tuple[str, ...] = REFILLABLE_BOX_STATUSES,
    ) -> bool:
        """Move an order between two boxes in one transaction: by default a pending order between boxes that are not
        yet ordered (see box_refill); /edit_order also moves an ordered order between ordered boxes"""
        return self.order_repo.move_to_box(
            order_id, quantity, from_box_id, to_box_id, to_max_capacity, box_statuses, order_status
        )

    def update_order_as_read(self, order: Order, updates: dict[str, Any], box_delta: int = 0) -> bool:
        """Update an order only while it is as it was read, with ``box_delta`` added to its box in the same write
        (see OrderRepository.update_as_read). No purchase event: not for payments."""
        return self.order_repo.update_as_read(order, updates, box_delta)

    def get_orders_by_customer(self, customer_id: str, strict: bool = False) -> list[Order]:
        return self.order_repo.get_orders_by_customer(customer_id, strict=strict)

    def get_orders_by_offer(self, offer_id: int) -> list[Order]:
        return self.order_repo.get_orders_by_offer(offer_id)

    def get_all_boxes(self) -> list[Box]:
        """Scan all boxes from DynamoDB with minimal fields for list_offers"""
        return self.box_repo.get_all_boxes()

    def get_all_orders(self, statuses: list[str] | None = None) -> list[Order]:
        """Scan all orders with minimal fields for list_offers"""
        return self.order_repo.get_all_orders(statuses)

    def get_orders_by_customer_and_offer(self, customer_id: str, offer_id: int) -> list[Order]:
        """Get orders for a specific customer and offer combination"""
        try:
            orders = self.get_orders_by_offer(offer_id)
            return [order for order in orders if order.customer_id == customer_id]
        except Exception as e:
            logger.error(f"Error getting orders by customer and offer: {e}")
            return []

    def get_orders_by_customer_and_status(self, customer_id: str, status: str) -> list[Order]:
        """Get orders for a specific customer with specific status"""
        try:
            orders = self.get_orders_by_customer(customer_id)
            return [order for order in orders if order.status == status]
        except Exception as e:
            logger.error(f"Error getting orders by customer and status: {e}")
            return []

    def get_orders_by_box(self, box_id: str) -> list[Order]:
        """Get all orders for a specific box"""
        return self.order_repo.get_orders_by_box(box_id)

    def get_order(self, order_id: str) -> Order | None:
        return self.order_repo.get_order(order_id)

    def get_customer(self, customer_id: str) -> Customer | None:
        return self.customer_repo.get_customer(customer_id)

    def get_box(self, box_id: str) -> Box | None:
        return self.box_repo.get_box(box_id)

    def delete_order(self, order_id: str) -> bool:
        return self.order_repo.delete_order(order_id)

    def update_order(self, order_id: str, updates: dict[str, Any], admin_id: int = 0, reason: str = "") -> bool:
        """Update an order; a payment (awaiting_payment -> completed) records a PAYMENT_RECEIVED analytics event"""
        try:
            old_order = self.get_order(order_id)
            if not old_order:
                return False

            if not self.order_repo.update_order(order_id, updates):
                return False

            # Read the order back only for a payment: the event holds the amount as stored
            if self.purchase_events.is_payment(old_order.status, updates.get("status", old_order.status)):
                paid_order = self.get_order(order_id)
                if paid_order:
                    self.purchase_events.payment_received(paid_order)

            return True
        except Exception as e:
            logger.error(f"Error updating order: {e}")
            return False

    def batch_update_order_status(
        self,
        order_ids: list[str],
        status: str,
        admin_id: int = 0,
        from_status: str | None = None,
        also: dict[str, Any] | None = None,
    ) -> list[str]:
        """Set the status of many orders (and the attributes in ``also``); with ``from_status`` only of those that
        still have it. Returns the ids of the orders that were updated."""
        # Read before the update: the old status of each order decides whether it is a payment
        orders = self.order_repo.batch_get_orders(order_ids)
        updated = set(self.order_repo.batch_update_order_status(order_ids, status, from_status, also))

        if updated:
            self.purchase_events.payments_received(
                [
                    order
                    for order in orders
                    if order.order_id in updated and self.purchase_events.is_payment(order.status, status)
                ]
            )
        return [order_id for order_id in order_ids if order_id in updated]

    def get_customers_by_status(self, status: str) -> list[Customer]:
        """Get customers by status with caching"""
        return self.customer_repo.get_customers_by_status(status)

    def get_approved_customers_with_orders(self, order_status: str) -> list[tuple[Customer, list[Order]]]:
        """The approved customers that have orders with this status, each with those orders, in the order of the
        approved customers. One query for the orders (status-index), not one per customer."""
        orders_by_customer: dict[str, list[Order]] = {}
        for order in self.order_repo.get_orders_by_status(order_status):
            orders_by_customer.setdefault(order.customer_id, []).append(order)
        return [
            (customer, orders_by_customer[customer.customer_id])
            for customer in self.get_customers_by_status(AuthorizationStatus.APPROVED.value)
            if customer.customer_id in orders_by_customer
        ]

    def get_all_customers(self) -> list[Customer]:
        """Every customer, whatever their approval status (cached)"""
        return self.customer_repo.get_all_customers()

    def get_customer_by_username(self, username: str) -> Customer | None:
        return self.customer_repo.get_customer_by_username(username)

    def get_customer_by_name(self, name: str) -> Customer | None:
        """Search customer by name (first + last)"""
        return self.customer_repo.get_customer_by_name(name)

    def update_customer(self, customer_id: str, updates: dict[str, Any]) -> bool:
        return self.customer_repo.update_customer(customer_id, updates)

    def delete_customer(self, customer_id: str) -> bool:
        return self.customer_repo.delete_customer(customer_id)

    def claim_data_export(self, customer_id: str, now: int, min_interval_seconds: int):
        return self.customer_repo.claim_data_export(customer_id, now, min_interval_seconds)

    def release_data_export_claim(self, customer_id: str, claimed_at: int, previous: int | None) -> bool:
        return self.customer_repo.release_data_export_claim(customer_id, claimed_at, previous)

    def clear_data_export(self, customer_id: str) -> bool:
        return self.customer_repo.clear_data_export(customer_id)

    def get_subscribers(self) -> list[Customer]:
        """Get subscribers with caching"""
        return self.customer_repo.get_subscribers()

    # Notification message operations
    def create_notification_message(self, notification) -> bool:
        return self.notification_repo.create_notification_message(notification)

    def get_notification_messages_by_offer(self, offer_id: int):
        return self.notification_repo.get_notification_messages_by_offer(offer_id)

    def delete_notification_message(self, notification_id: str) -> bool:
        return self.notification_repo.delete_notification_message(notification_id)

    def create_edit_context(self, context) -> bool:
        return self.edit_context_repo.create_edit_context(context)

    def mark_update_processed(self, update_id: int) -> bool:
        """Return True if this update_id is seen for the first time (see repository)."""
        return self.processed_update_repo.mark_processed(update_id)

    # New group members who still have to tap the button of their welcome message
    def add_pending_member(self, chat_id: int, user_id: int, welcome_message_id: int, name: str) -> bool:
        return self.pending_member_repo.add(chat_id, user_id, welcome_message_id, name)

    def get_pending_member(self, chat_id: int, user_id: int) -> dict[str, Any] | None:
        return self.pending_member_repo.get(chat_id, user_id)

    def claim_pending_member(self, chat_id: int, user_id: int) -> dict[str, Any] | None:
        """Remove the pending member and return the record; None when someone else claimed it first"""
        return self.pending_member_repo.claim(chat_id, user_id)

    def get_edit_context_by_chat_id(self, chat_id: int):
        return self.edit_context_repo.get_edit_context_by_chat_id(chat_id)

    def delete_edit_context(self, context_id: str) -> bool:
        return self.edit_context_repo.delete_edit_context(context_id)

    def cleanup_old_edit_contexts(self) -> int:
        return self.edit_context_repo.cleanup_old_edit_contexts()

    # BIN rule operations
    def create_bin_rule(self, rule: BinRule) -> bool:
        return self.bin_rule_repo.create_rule(rule)

    def get_bin_rule(self, rule_id: str) -> BinRule | None:
        return self.bin_rule_repo.get_rule(rule_id)

    def list_bin_rules_by_customer(self, customer_id: str) -> list[BinRule] | None:
        """The rules of a customer, oldest first; None when they could not be read"""
        return self.bin_rule_repo.list_rules_by_customer(customer_id)

    def list_bin_rules(self) -> list[BinRule] | None:
        """Every rule, oldest first; None when they could not be read"""
        return self.bin_rule_repo.list_rules()

    def delete_bin_rule(self, rule_id: str) -> bool:
        return self.bin_rule_repo.delete_rule(rule_id)

    def delete_bin_rules_by_customer(self, customer_id: str) -> bool:
        """Delete every rule of a customer; False when they could not all be read or deleted"""
        return self.bin_rule_repo.delete_rules_by_customer(customer_id)

    # Feedback (bug reports and ideas) operations
    def create_feedback(self, feedback: Feedback) -> bool:
        return self.feedback_repo.create(feedback)

    def get_feedback(self, feedback_id: str) -> Feedback | None:
        return self.feedback_repo.get(feedback_id)

    def list_feedback(self) -> list[Feedback] | None:
        """All feedback, newest first; None when it could not be read"""
        return self.feedback_repo.list_all()

    def list_feedback_by_customer(self, customer_id: str) -> list[Feedback] | None:
        """The feedback of a customer, oldest first; None when it could not be read"""
        return self.feedback_repo.list_by_customer(customer_id)

    def close_feedback(self, feedback_id: str, status: str) -> str:
        """Close open feedback as done or rejected: "closed", "not_open" or "error" """
        return self.feedback_repo.close(feedback_id, status)

    def delete_feedback(self, feedback_id: str) -> bool:
        return self.feedback_repo.delete(feedback_id)

    def delete_feedback_by_customer(self, customer_id: str) -> bool:
        """Delete all feedback of a customer; False when it could not all be read or deleted"""
        return self.feedback_repo.delete_by_customer(customer_id)

    # Offer images (S3): see services/image_store.py
    def upload_image_to_s3(self, file_content: bytes, file_name: str, offer_id: int) -> str | None:
        return self.images.upload(file_content, file_name, offer_id)

    def get_presigned_url(self, s3_url: str, expiration: int = 3600) -> str | None:
        return self.images.presigned_url(s3_url, expiration)

    # The delivery and labeling workflows: which suppliers and offers have boxes or orders in a status. The offers
    # are read once (the cached list) and the suppliers once, instead of one read per offer and per supplier name.
    def _offers_with_ids(self, offer_ids: set) -> list[Offer]:
        return [offer for offer in self.list_offers() if offer.offer_id in offer_ids]

    def _suppliers_of(self, offers: list[Offer]) -> list[Supplier]:
        names = {offer.supplier_name.strip() for offer in offers if offer.supplier_name}
        return [supplier for supplier in self.list_suppliers() if supplier.name in names]

    def _offer_ids_with_boxes_in(self, box_status: str) -> set:
        return {box.offer_id for box in self.box_repo.get_boxes_by_status(box_status)}

    def _offer_ids_with_orders_in(self, order_status: str) -> set:
        return {order.offer_id for order in self.order_repo.get_orders_by_status(order_status)}

    def get_suppliers_with_boxes_by_status(self, box_status: str) -> list[Supplier]:
        """Get suppliers that have boxes with specified status"""
        try:
            return self._suppliers_of(self._offers_with_ids(self._offer_ids_with_boxes_in(box_status)))
        except Exception as e:
            logger.error(f"Error getting suppliers with {box_status} boxes: {e}")
            return []

    def get_offers_by_supplier_and_box_status(self, supplier_name: str, box_status: str) -> list[Offer]:
        """Get offers for a supplier that have boxes with specified status"""
        try:
            offers = self._offers_with_ids(self._offer_ids_with_boxes_in(box_status))
            return [offer for offer in offers if offer.supplier_name == supplier_name]
        except Exception as e:
            logger.error(f"Error getting {box_status} offers by supplier: {e}")
            return []

    def get_suppliers_with_ordered_offers(self) -> list[Supplier]:
        """Get suppliers that have boxes with ORDERED status"""
        return self.get_suppliers_with_boxes_by_status(BoxStatus.ORDERED.value)

    def get_ordered_offers_by_supplier(self, supplier_name: str) -> list[Offer]:
        """Get offers for a supplier that have boxes with ORDERED status"""
        return self.get_offers_by_supplier_and_box_status(supplier_name, BoxStatus.ORDERED.value)

    def get_boxes_by_offer_with_orders(self, offer_id: int) -> list[Box]:
        """Get boxes for an offer that have orders"""
        return self.get_boxes_by_offer_with_order_status(offer_id, None)

    def get_suppliers_with_ready_for_labeling_offers(self) -> list[Supplier]:
        """Get suppliers that have orders with READY_FOR_LABELING status"""
        return self.get_suppliers_with_orders_by_status(OrderStatus.READY_FOR_LABELING.value)

    def get_ready_for_labeling_offers_by_supplier(self, supplier_name: str) -> list[Offer]:
        """Get offers for a supplier that have orders with READY_FOR_LABELING status"""
        return self.get_offers_by_supplier_and_order_status(supplier_name, OrderStatus.READY_FOR_LABELING.value)

    def get_boxes_by_offer_with_ready_orders(self, offer_id: int) -> list[Box]:
        """Get boxes for an offer that have orders with READY_FOR_LABELING status"""
        return self.get_boxes_by_offer_with_order_status(offer_id, OrderStatus.READY_FOR_LABELING.value)

    def get_suppliers_with_orders_by_status(self, order_status: str) -> list[Supplier]:
        """Get suppliers that have orders with specified status"""
        try:
            return self._suppliers_of(self._offers_with_ids(self._offer_ids_with_orders_in(order_status)))
        except Exception as e:
            logger.error(f"Error getting suppliers with {order_status} orders: {e}")
            return []

    def get_offers_by_supplier_and_order_status(self, supplier_name: str, order_status: str) -> list[Offer]:
        """Get offers for a supplier that have orders with specified status"""
        try:
            offers = self._offers_with_ids(self._offer_ids_with_orders_in(order_status))
            return [offer for offer in offers if offer.supplier_name == supplier_name]
        except Exception as e:
            logger.error(f"Error getting {order_status} offers by supplier: {e}")
            return []

    def get_boxes_by_offer_with_order_status(self, offer_id: int, order_status: str | None) -> list[Box]:
        """Get boxes for an offer that have orders with specified status (None: any order)

        The orders of the offer are read once (offer-index), not per box: an order is always in a box of its own offer.
        """
        try:
            box_ids = {
                o.box_id for o in self.get_orders_by_offer(offer_id) if order_status is None or o.status == order_status
            }
            return [box for box in self.get_boxes_by_offer(offer_id) if box.box_id in box_ids]
        except Exception as e:
            logger.error(f"Error getting boxes with {order_status} orders: {e}")
            return []

    def delete_offer(self, offer_id: int) -> bool:
        return self.offer_repo.delete_offer(offer_id)

    def delete_offer_images(self, offer_id: int) -> bool:
        return self.images.delete_offer_images(offer_id)

    def copy_split_images(self, original: Offer, copy_id: int) -> bool:
        """Give the copy of a split its own copies of the images of the original (offer-split-design.md, OS-7; D9).
        False when copying or saving failed: the copy then has no images (the split goes on); objects that were
        copied before the failure stay under the prefix of the copy and go with it."""
        if not original.images:
            return True
        urls = self.images.copy_offer_images(list(original.images), original.offer_id, copy_id)
        if urls is None:
            return False
        return self.update_offer(copy_id, {"images": urls})

    # Order history (purchase analytics) operations
    def create_order_history(self, history) -> bool:
        return self.order_history_repo.create_order_history(history)

    def get_events_by_type(
        self,
        event_type: str,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        strict: bool = False,
    ) -> list:
        return self.order_history_repo.get_events_by_type(event_type, start_date, end_date, strict=strict)

    def get_order_history_by_customer(
        self, customer_id: str, start_date: datetime | None = None, end_date: datetime | None = None
    ) -> list:
        return self.order_history_repo.get_events_by_customer(customer_id, start_date, end_date)

    # Transaction methods for sensitive order operations
    def cancel_order(self, order_id: str, admin_id: int, reason: str) -> bool:
        """Cancel an order (inventory correction handled by the status update). False when there is no such order."""
        return self.update_order(order_id, {"status": OrderStatus.CANCELLED.value}, admin_id, reason)

    def cancel_order_with_box(self, order: Order) -> bool:
        """Cancel an order and take its units off its box in one write, only while the order is as it was read (see
        OrderRepository.cancel_with_box). False when it was already cancelled or changed in the meantime."""
        return self.order_repo.cancel_with_box(order)

    def revert_delivery(
        self, offer_id: int, offer_status: str, new_offer_status: str, box_ids: list[str], orders: list[Order]
    ) -> bool:
        """Set a delivery back to waiting for the wholesaler in one write (see OrderRepository.revert_delivery)"""
        reverted = self.order_repo.revert_delivery(offer_id, offer_status, new_offer_status, box_ids, orders)
        if reverted:
            OfferCache.invalidate_cache()
        return reverted

    def mark_order_paid(self, order_id: str, admin_id: int) -> bool:
        """Mark an order as paid (records a PAYMENT_RECEIVED analytics event)."""
        return self.update_order(order_id, {"status": OrderStatus.COMPLETED.value}, admin_id, "Payment received")

    # Credit system operations
    def create_customer_credit(self, credit) -> bool:
        return self.credit_repo.create_customer_credit(credit)

    def get_customer_credit(self, customer_id: str, strict: bool = False):
        return self.credit_repo.get_customer_credit(customer_id, strict=strict)

    def update_customer_credit(self, customer_id: str, updates: dict[str, Any]) -> bool:
        return self.credit_repo.update_customer_credit(customer_id, updates)

    def record_credit_change(
        self, transaction, issued_delta, used_delta, now: str, order_credits=None, order_items=None
    ) -> bool:
        """The transaction, its balance change and the credit of the orders it is used for, in one write (see
        CreditRepository.record_change)"""
        return self.credit_repo.record_change(transaction, issued_delta, used_delta, now, order_credits, order_items)

    def set_order_price(self, order: Order, unit_price: Decimal, total_price: Decimal) -> bool:
        """A new price for the order, only while it is as it was read (see OrderRepository.set_price_as_read)"""
        return self.order_repo.set_price_as_read(order, unit_price, total_price)

    def order_price_item(self, order: Order, unit_price: Decimal, total_price: Decimal, credit_applied: Decimal):
        """The conditional write of a new price and credit, to go with a credit change (see OrderRepository)"""
        return self.order_repo.price_item(order, unit_price, total_price, credit_applied)

    def create_credit_transaction(self, transaction) -> bool:
        return self.credit_repo.create_credit_transaction(transaction)

    def get_credit_transactions_by_customer(self, customer_id: str, limit: int = 50) -> list:
        return self.credit_repo.get_credit_transactions_by_customer(customer_id, limit)

    def get_all_credit_transactions_by_customer(self, customer_id: str) -> list:
        return self.credit_repo.get_all_credit_transactions_by_customer(customer_id)

    def get_customers_with_credit_balance(self, min_amount=None, strict: bool = False) -> list:
        return self.credit_repo.get_customers_with_credit_balance(min_amount, strict=strict)

    # Payment link operations
    def store_payment_link(self, payment_url: str) -> bool:
        """Store payment link in counters table"""
        return self.system_repo.store_payment_link(payment_url)

    def get_payment_link(self) -> str | None:
        """Get stored payment link from counters table"""
        return self.system_repo.get_payment_link()
