import logging
from datetime import datetime
from typing import Any

from models.entities import BinRule
from repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class BinRuleRepository(BaseRepository):
    """BIN rules (table ``bin-rules``, GSI ``customer_id-index``). Rule text and notes are free text typed by people:
    never logged, only rule ids."""

    def __init__(self):
        super().__init__("bin-rules")

    @staticmethod
    def _to_rule(item: dict[str, Any]) -> BinRule:
        item = dict(item)
        if isinstance(item.get("created_at"), str):
            item["created_at"] = datetime.fromisoformat(item["created_at"])
        item["quantity"] = int(item.get("quantity", 1))
        for key in ("words", "sizes", "styles", "exclude"):
            item[key] = list(item.get(key) or [])
        return BinRule(**item)

    def create_rule(self, rule: BinRule) -> bool:
        try:
            self.table.put_item(Item=self._prepare_item(rule.__dict__))
            return True
        except Exception as e:
            logger.error(f"Error creating BIN rule {rule.rule_id}: {type(e).__name__}")
            return False

    def get_rule(self, rule_id: str) -> BinRule | None:
        try:
            item = self.table.get_item(Key={"rule_id": rule_id}).get("Item")
            return self._to_rule(item) if item else None
        except Exception as e:
            logger.error(f"Error getting BIN rule {rule_id}: {type(e).__name__}")
            return None

    def list_rules_by_customer(self, customer_id: str) -> list[BinRule] | None:
        """The rules of a customer, oldest first; None when they could not be read"""
        try:
            items = self._query_items(
                IndexName="customer_id-index",
                KeyConditionExpression="customer_id = :customer_id",
                ExpressionAttributeValues={":customer_id": customer_id},
            )
            return sorted((self._to_rule(item) for item in items), key=lambda rule: rule.created_at)
        except Exception as e:
            logger.error(f"Error listing BIN rules of a customer: {type(e).__name__}")
            return None

    def list_rules(self) -> list[BinRule] | None:
        """Every rule, oldest first; None when they could not be read. The table holds a few hundred at most."""
        try:
            return sorted((self._to_rule(item) for item in self._scan_items()), key=lambda rule: rule.created_at)
        except Exception as e:
            logger.error(f"Error listing BIN rules: {type(e).__name__}")
            return None

    def delete_rules_by_customer(self, customer_id: str) -> bool:
        """Delete every rule of a customer; False when they could not all be read or deleted"""
        rules = self.list_rules_by_customer(customer_id)
        if rules is None:
            return False
        all_deleted = True
        for rule in rules:  # every rule is tried, also after one failed
            all_deleted = self.delete_rule(rule.rule_id) and all_deleted
        return all_deleted

    def delete_rule(self, rule_id: str) -> bool:
        try:
            self.table.delete_item(Key={"rule_id": rule_id})
            return True
        except Exception as e:
            logger.error(f"Error deleting BIN rule {rule_id}: {type(e).__name__}")
            return False
