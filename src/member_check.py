"""The check two minutes after a new member joined the group (see services/member_gate.py).

Called by a one-time EventBridge Scheduler schedule that the webhook creates when it welcomes a new member; the
schedule deletes itself afterwards. The event is the member: ``{"chat_id": ..., "user_id": ...}``. A member who has
not tapped the button of the welcome message by then is removed from the group.
"""

import logging
from typing import Any

from services.bot_service import BotService
from utils.log_redaction import configure_logging

logger = logging.getLogger()
configure_logging()


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    try:
        chat_id, user_id = int(event["chat_id"]), int(event["user_id"])
    except KeyError, TypeError, ValueError:
        logger.error("New member check called without a chat_id and user_id")
        return {"status": "invalid_event"}
    # Errors are raised, so Lambda retries the (asynchronous) call; safe, because the pending record is claimed once
    return BotService.get_instance().member_gate.expire(chat_id, user_id)
