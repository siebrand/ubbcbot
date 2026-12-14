import logging
import time
from typing import Any

from botocore.exceptions import ClientError

from repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)

# A record that is never claimed (the check got lost) is reaped by the TTL after a day
_RETENTION_SECONDS = 24 * 60 * 60


def _key(chat_id: int, user_id: int) -> str:
    return f"{chat_id}:{user_id}"


class PendingMemberRepository(BaseRepository):
    """New group members who have not yet tapped the button of their welcome message"""

    def __init__(self):
        super().__init__("pending-members")

    def add(self, chat_id: int, user_id: int, welcome_message_id: int, name: str) -> bool:
        try:
            self.table.put_item(
                Item={
                    "member_key": _key(chat_id, user_id),
                    "chat_id": chat_id,
                    "user_id": user_id,
                    "welcome_message_id": welcome_message_id,
                    "name": name[:100],
                    "ttl": int(time.time()) + _RETENTION_SECONDS,
                }
            )
            return True
        except Exception as e:
            logger.error(f"Error storing pending member: {type(e).__name__}")
            return False

    def get(self, chat_id: int, user_id: int) -> dict[str, Any] | None:
        try:
            return self.table.get_item(Key={"member_key": _key(chat_id, user_id)}).get("Item")
        except Exception as e:
            logger.error(f"Error reading pending member: {type(e).__name__}")
            return None

    def claim(self, chat_id: int, user_id: int) -> dict[str, Any] | None:
        """Remove the record and return it; None when it was not there.

        One conditional delete: when the member taps the button at the moment the check runs, exactly one
        of the two gets the record, so a member is never both welcomed and removed.
        """
        try:
            response = self.table.delete_item(
                Key={"member_key": _key(chat_id, user_id)},
                ConditionExpression="attribute_exists(member_key)",
                ReturnValues="ALL_OLD",
            )
            return response.get("Attributes")
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                logger.error(f"Error claiming pending member: {e.response['Error']['Code']}")
            return None
        except Exception as e:
            logger.error(f"Error claiming pending member: {type(e).__name__}")
            return None
