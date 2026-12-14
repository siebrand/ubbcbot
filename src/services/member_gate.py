"""New members of the UBBC group must show within two minutes that they are a person.

When someone joins the group (DEFAULT_GROUP_ID), the bot welcomes them there in Dutch with a button. The member
taps it within CHECK_DELAY_SECONDS, or a one-time EventBridge Scheduler schedule calls the member-check Lambda, which
makes the bot:

- ban them from the group (removed and blocked; ``revoke_messages`` also deletes all their messages there),
- delete the welcome message,
- delete their customer record (with their BIN rules and feedback, as /delete_user does), unless they have open
  orders or credit: then the record stays and the admin is told.

Not checked: the admin, the bot itself, members the admin added, and approved customers (who rejoin).

The button is open to customers who are not approved yet (a new member is not), so it does not go through the
CallbackRouter: BotService sends it here. Only the member it is for, or the admin, can use it.
"""

import json
import logging
import os
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3

from handlers.base_handler import BaseHandler
from models.entities import AuthorizationStatus
from services.customer_deletion import CustomerDeletionService
from services.user_cache import UserCache

logger = logging.getLogger()

CHECK_DELAY_SECONDS = 120
CHECK_MINUTES = CHECK_DELAY_SECONDS // 60
CALLBACK_PATTERN = re.compile(r"^member_ok_(\d+)$")


def callback_data(user_id: int) -> str:
    return f"member_ok_{user_id}"


class MemberGate:
    def __init__(self, db, admin_user_id: int, environment: str, telegram_token: str):
        self.db = db
        self.admin_user_id = admin_user_id
        self.environment = environment
        self.base = BaseHandler(db, admin_user_id, environment, telegram_token)
        self.group_id = int(os.environ.get("DEFAULT_GROUP_ID") or 0)
        self.check_function_arn = os.environ.get("MEMBER_CHECK_FUNCTION_ARN")
        self.scheduler_role_arn = os.environ.get("MEMBER_CHECK_ROLE_ARN")
        # A bot token starts with the bot's own id ("123456:ABC...")
        prefix = (telegram_token or "").split(":", 1)[0]
        self.bot_id = int(prefix) if prefix.isdigit() else None

    # --- what the gate is about -----------------------------------------------------------------------

    def guards(self, chat_id: int) -> bool:
        """Whether new members of this chat are checked: only the UBBC group"""
        return bool(self.group_id) and chat_id == self.group_id

    @staticmethod
    def owns_callback(data: str | None) -> bool:
        return bool(data and CALLBACK_PATTERN.match(data))

    def is_pending(self, chat_id: int, user_id: int) -> bool:
        """Whether this user joined the group and has not tapped the button yet"""
        return user_id != self.admin_user_id and self.db.get_pending_member(chat_id, user_id) is not None

    # --- joining ------------------------------------------------------------------------------------

    def handle_new_members(self, message: dict[str, Any]) -> dict[str, Any]:
        """A member joined (or was added): welcome everyone who has to be checked"""
        chat_id = message["chat"]["id"]
        added_by = (message.get("from") or {}).get("id")
        challenged = 0
        for member in message.get("new_chat_members") or []:
            if self._needs_check(member, added_by) and self._challenge(chat_id, member):
                challenged += 1
        return {"status": "new_members", "challenged": challenged}

    def _needs_check(self, member: dict[str, Any], added_by: int | None) -> bool:
        member_id = member["id"]
        if member_id in (self.admin_user_id, self.bot_id):
            return False
        if added_by == self.admin_user_id:
            return False
        UserCache.invalidate_customer_cache(member_id)
        customer = self.db.get_customer_by_telegram_id(member_id)
        return not (customer and customer.authorization_status == AuthorizationStatus.APPROVED.value)

    def _challenge(self, chat_id: int, member: dict[str, Any]) -> bool:
        """Send the welcome, remember the member and schedule the check. False when that did not work: then
        nobody is removed (a member who never saw the welcome cannot be blamed for not answering it)."""
        member_id = member["id"]
        name = member.get("first_name") or member.get("username") or str(member_id)
        mention = f'<a href="tg://user?id={member_id}">{self.base._escape_html(name)}</a>'
        text = self.base._t("member_gate_welcome", force_group_lang=True, name=mention, minutes=CHECK_MINUTES)
        keyboard = {
            "inline_keyboard": [
                [
                    {
                        "text": self.base._t("member_gate_button", force_group_lang=True),
                        "callback_data": callback_data(member_id),
                    }
                ]
            ]
        }
        sent = self.base._send_message(chat_id, text, parse_mode="HTML", reply_markup=keyboard, force_group=True)
        if not sent.get("success") or not sent.get("message_id"):
            logger.error("Welcome message for a new member could not be sent; the member is not checked")
            return False

        welcome_id = sent["message_id"]
        if not self.db.add_pending_member(chat_id, member_id, welcome_id, name):
            self.base._delete_message(chat_id, welcome_id)
            return False
        if not self._schedule_check(chat_id, member_id):
            self.db.claim_pending_member(chat_id, member_id)
            self.base._delete_message(chat_id, welcome_id)
            return False
        return True

    def _schedule_check(self, chat_id: int, user_id: int) -> bool:
        """A one-time EventBridge Scheduler schedule that calls the member-check Lambda in two minutes and then
        deletes itself. Nothing runs (or costs anything) while nobody joins."""
        if not (self.check_function_arn and self.scheduler_role_arn):
            logger.error("MEMBER_CHECK_FUNCTION_ARN or MEMBER_CHECK_ROLE_ARN is not set; new members cannot be checked")
            return False
        now = datetime.now(UTC)
        at = (now + timedelta(seconds=CHECK_DELAY_SECONDS)).strftime("%Y-%m-%dT%H:%M:%S")
        try:
            boto3.client("scheduler").create_schedule(
                # Unique per join (a member may join again before the previous schedule ran); at most 64 characters
                Name=f"ubbc-bot-{self.environment}-member-{abs(chat_id)}-{user_id}-{int(now.timestamp())}",
                ScheduleExpression=f"at({at})",
                ScheduleExpressionTimezone="UTC",
                FlexibleTimeWindow={"Mode": "OFF"},
                ActionAfterCompletion="DELETE",
                Target={
                    "Arn": self.check_function_arn,
                    "RoleArn": self.scheduler_role_arn,
                    "Input": json.dumps({"chat_id": chat_id, "user_id": user_id}),
                    "RetryPolicy": {"MaximumRetryAttempts": 3, "MaximumEventAgeInSeconds": 3600},
                },
            )
            return True
        except Exception as e:
            logger.error(f"Scheduling the new member check failed: {type(e).__name__}")
            return False

    # --- the button ---------------------------------------------------------------------------------

    def handle_callback(self, callback_query: dict[str, Any]) -> dict[str, Any]:
        """The button under the welcome message. Only the member it is for (or the admin) can use it."""
        query_id = callback_query["id"]
        tapper = callback_query["from"]["id"]
        chat_id = callback_query["message"]["chat"]["id"]
        match = CALLBACK_PATTERN.match(callback_query.get("data") or "")
        if not match:
            return {"status": "unknown_callback"}
        member_id = int(match.group(1))

        if tapper not in (member_id, self.admin_user_id):
            self._answer(query_id, self.base._t("member_gate_not_your_button", force_group_lang=True))
            return {"status": "not_your_button"}

        pending = self.db.claim_pending_member(chat_id, member_id)
        if not pending:
            # Tapped twice, or too late: the check came first
            self._answer(query_id)
            return {"status": "member_not_pending"}

        self._answer(query_id, self.base._t("member_gate_confirmed", force_group_lang=True))
        self.base._delete_message(chat_id, int(pending["welcome_message_id"]))
        return {"status": "member_verified", "user_id": member_id}

    def _answer(self, query_id: str, text: str | None = None) -> None:
        payload: dict[str, Any] = {"callback_query_id": query_id}
        if text:
            payload["text"] = text
        self.base.telegram.call("answerCallbackQuery", payload)

    # --- the check, two minutes later ----------------------------------------------------------------

    def expire(self, chat_id: int, user_id: int) -> dict[str, Any]:
        """Remove the member when they did not tap the button in time. Called by the member-check Lambda."""
        pending = self.db.claim_pending_member(chat_id, user_id)
        if not pending:
            return {"status": "member_verified"}

        banned = self.base.telegram.call(
            "banChatMember", {"chat_id": chat_id, "user_id": user_id, "revoke_messages": True}
        ).ok
        self.base._delete_message(chat_id, int(pending["welcome_message_id"]))
        customer = self._delete_customer(user_id)
        logger.info(f"New member did not answer in time: banned={banned}, customer={customer}")

        self._report_to_admin(pending.get("name") or str(user_id), user_id, banned, customer)
        return {"status": "member_removed", "banned": banned, "customer": customer}

    def _delete_customer(self, user_id: int) -> str:
        """'deleted', 'absent', 'kept' (open orders or credit) or 'failed'"""
        UserCache.invalidate_customer_cache(user_id)
        customer = self.db.get_customer_by_telegram_id(user_id)
        if not customer:
            return "absent"
        deleted, blockers = CustomerDeletionService(self.db).delete(customer)
        if deleted:
            UserCache.invalidate_customer_cache(user_id)
            return "deleted"
        return "kept" if blockers.blocked else "failed"

    def handle_member_left(self, message: dict[str, Any]) -> dict[str, Any]:
        """The service message about a member the bot removed: deleted too, it only adds noise"""
        if self.bot_id and (message.get("from") or {}).get("id") == self.bot_id:
            self.base._delete_message(message["chat"]["id"], message["message_id"])
        return {"status": "member_left"}

    def _report_to_admin(self, name: str, user_id: int, banned: bool, customer: str) -> None:
        admin = self.admin_user_id
        key = "member_gate_removed_admin" if banned else "member_gate_ban_failed_admin"
        lines = [self.base._t(key, admin, name=name, telegram_user_id=user_id, minutes=CHECK_MINUTES)]
        if customer in ("deleted", "kept", "failed"):
            lines.append(self.base._t(f"member_gate_customer_{customer}_admin", admin))
        self.base._send_message(admin, "\n\n".join(lines))
