"""The check two minutes after a new member joined the group (see services/member_gate.py).

Triggered by the member-check SQS queue: the webhook puts a message on it with a delay when it welcomes a new
member. A member who has not tapped the button of the welcome message by then is removed from the group.
"""

import json
import logging
from typing import Any

from services.bot_service import BotService
from utils.log_redaction import configure_logging

logger = logging.getLogger()
configure_logging()


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    gate = BotService.get_instance().member_gate
    results = []
    for record in event.get("Records") or []:
        try:
            body = json.loads(record["body"])
            results.append(gate.expire(int(body["chat_id"]), int(body["user_id"])))
        except Exception as e:
            # Not retried: the pending record may already be claimed, and a retry could not do more
            logger.error(f"New member check failed: {type(e).__name__}")
            results.append({"status": "error", "error": type(e).__name__})
    return {"results": results}
