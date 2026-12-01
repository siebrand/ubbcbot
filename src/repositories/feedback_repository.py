import logging
from datetime import UTC, datetime
from typing import Any

from botocore.exceptions import ClientError

from models.entities import Feedback, FeedbackStatus
from repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class FeedbackRepository(BaseRepository):
    """Bug reports and ideas of customers (table ``feedback``, GSI ``customer_id-index``). The text is free text typed
    by people: never logged, only ids."""

    def __init__(self):
        super().__init__("feedback")

    @staticmethod
    def _to_feedback(item: dict[str, Any]) -> Feedback:
        item = dict(item)
        for key in ("created_at", "closed_at"):
            if isinstance(item.get(key), str):
                item[key] = datetime.fromisoformat(item[key])
        return Feedback(**item)

    def create(self, feedback: Feedback) -> bool:
        try:
            self.table.put_item(Item=self._prepare_item(feedback.__dict__))
            return True
        except Exception as e:
            logger.error(f"Error creating feedback {feedback.feedback_id}: {type(e).__name__}")
            return False

    def get(self, feedback_id: str) -> Feedback | None:
        try:
            item = self.table.get_item(Key={"feedback_id": feedback_id}).get("Item")
            return self._to_feedback(item) if item else None
        except Exception as e:
            logger.error(f"Error getting feedback {feedback_id}: {type(e).__name__}")
            return None

    def list_by_customer(self, customer_id: str) -> list[Feedback] | None:
        """The feedback of a customer, oldest first; None when it could not be read"""
        try:
            items = self._query_items(
                IndexName="customer_id-index",
                KeyConditionExpression="customer_id = :customer_id",
                ExpressionAttributeValues={":customer_id": customer_id},
            )
            return sorted((self._to_feedback(item) for item in items), key=lambda f: f.created_at)
        except Exception as e:
            logger.error(f"Error listing feedback of a customer: {type(e).__name__}")
            return None

    def list_all(self) -> list[Feedback] | None:
        """All feedback, newest first; None when it could not be read. The admin removes what is dealt with, so the
        table stays small."""
        try:
            items = self._scan_items()
            return sorted((self._to_feedback(item) for item in items), key=lambda f: f.created_at, reverse=True)
        except Exception as e:
            logger.error(f"Error listing feedback: {type(e).__name__}")
            return None

    def close(self, feedback_id: str, status: str) -> str:
        """Close open feedback as ``status`` (done or rejected). Conditional, so a second tap (or a second admin
        device) cannot close it twice and tell the customer twice. "closed", "not_open" (gone or already closed) or
        "error"."""
        try:
            self.table.update_item(
                Key={"feedback_id": feedback_id},
                UpdateExpression="SET #status = :status, closed_at = :now",
                ConditionExpression="attribute_exists(feedback_id) AND #status = :open",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":status": status,
                    ":open": FeedbackStatus.OPEN.value,
                    ":now": datetime.now(UTC).isoformat(),
                },
            )
            return "closed"
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return "not_open"
            logger.error(f"Error closing feedback {feedback_id}: {type(e).__name__}")
            return "error"
        except Exception as e:
            logger.error(f"Error closing feedback {feedback_id}: {type(e).__name__}")
            return "error"

    def delete(self, feedback_id: str) -> bool:
        try:
            self.table.delete_item(Key={"feedback_id": feedback_id})
            return True
        except Exception as e:
            logger.error(f"Error deleting feedback {feedback_id}: {type(e).__name__}")
            return False

    def delete_by_customer(self, customer_id: str) -> bool:
        """Delete all feedback of a customer; False when it could not all be read or deleted"""
        found = self.list_by_customer(customer_id)
        if found is None:
            return False
        all_deleted = True
        for feedback in found:  # every item is tried, also after one failed
            all_deleted = self.delete(feedback.feedback_id) and all_deleted
        return all_deleted
