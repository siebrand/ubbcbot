"""UpdateUtils: the validation and the generic field update behind /update_supplier_* and /update_user_*"""

from unittest.mock import Mock, create_autospec

import pytest

from models.entities import Customer, Supplier
from services.database import DynamoDBService
from utils.update_utils import UpdateUtils

CHAT_ID = 99


@pytest.fixture
def db():
    return create_autospec(DynamoDBService, instance=True)


@pytest.fixture
def sent():
    return Mock()


@pytest.fixture
def utils(db, sent):
    """Translations are the keys themselves, so a test reads which message was meant"""
    return UpdateUtils(db, lambda key, user_id=None, **params: key, sent)


@pytest.fixture
def validators(utils):
    return utils.create_field_validators()


class TestValidators:
    @pytest.mark.parametrize(
        ("field", "value", "message"),
        [
            ("name", "x" * 101, "name_too_long"),
            ("name", "Brew<script>", "invalid_chars"),
            ("name", "Brew>ery", "invalid_chars"),
            ("location", "x" * 201, "location_too_long"),
            ("email", "no-at-sign.com", "invalid_email"),
            ("email", "no-dot@example", "invalid_email"),
            ("price", "0", "price_must_positive"),
            ("price", "-1", "price_must_positive"),
            ("price", "two", "invalid_price_format"),
        ],
    )
    def test_a_wrong_value_is_refused_with_its_message(self, validators, field, value, message):
        assert validators[field](value, None) == {"valid": False, "message": message}

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("name", "x" * 100),
            ("name", "De Molen"),
            ("location", "x" * 200),
            ("email", "info@brewery.nl"),
            ("price", "2.50"),
        ],
    )
    def test_a_good_value_is_accepted(self, validators, field, value):
        assert validators[field](value, None) == {"valid": True}


class TestUpdateEntityField:
    @pytest.mark.parametrize(
        ("entity_type", "getter", "updater"),
        [
            ("supplier", "get_supplier", "update_supplier"),
            ("customer", "get_customer", "update_customer"),
            ("offer", "get_offer", "update_offer"),
        ],
    )
    def test_each_entity_type_is_read_and_updated_through_its_own_methods(
        self, utils, db, entity_type, getter, updater
    ):
        getattr(db, getter).return_value = Mock(first_name="Old")
        getattr(db, updater).return_value = True

        result = utils.update_entity_field(entity_type, "id-1", "first_name", "New")

        getattr(db, getter).assert_called_once_with("id-1")
        getattr(db, updater).assert_called_once_with("id-1", {"first_name": "New"})
        assert result == {"status": "success", "old_value": "Old", "new_value": "New"}

    def test_an_unknown_entity_type_is_refused_before_the_database_is_touched(self, utils, db):
        assert utils.update_entity_field("box", "id-1", "name", "x") == {"status": "invalid_entity_type"}
        assert db.mock_calls == []

    def test_a_missing_entity_is_not_updated(self, utils, db):
        db.get_supplier.return_value = None

        assert utils.update_entity_field("supplier", "id-1", "name", "x") == {"status": "entity_not_found"}
        db.update_supplier.assert_not_called()

    def test_a_validation_failure_is_returned_and_nothing_is_written(self, utils, db):
        db.get_supplier.return_value = Supplier(name="Old")
        validator = Mock(return_value={"valid": False, "message": "bad"})

        result = utils.update_entity_field("supplier", "id-1", "name", "x", validator)

        assert result == {"status": "validation_failed", "message": "bad"}
        validator.assert_called_once_with("x", db.get_supplier.return_value)
        db.update_supplier.assert_not_called()

    def test_an_empty_old_value_is_shown_as_not_set(self, utils, db):
        db.get_supplier.return_value = Supplier(name="Old", contact_email=None)
        db.update_supplier.return_value = True

        result = utils.update_entity_field("supplier", "id-1", "contact_email", "a@b.nl")

        assert result["old_value"] == "not_set"

    def test_a_failed_write_is_reported_and_the_callback_does_not_run(self, utils, db):
        db.get_supplier.return_value = Supplier(name="Old")
        db.update_supplier.return_value = False
        callback = Mock()

        result = utils.update_entity_field("supplier", "id-1", "name", "New", success_callback=callback)

        assert result == {"status": "update_failed"}
        callback.assert_not_called()

    def test_the_callback_gets_the_entity_and_both_values_after_a_write(self, utils, db):
        entity = Supplier(name="Old")
        db.get_supplier.return_value = entity
        db.update_supplier.return_value = True
        callback = Mock()

        utils.update_entity_field("supplier", "id-1", "name", "New", success_callback=callback)

        callback.assert_called_once_with(entity, "Old", "New")


class TestSupplierUpdate:
    @pytest.fixture(autouse=True)
    def supplier(self, db):
        db.get_supplier.return_value = Supplier(name="Old", contact_email="old@x.nl", full_name="Old Full")
        db.update_supplier.return_value = True

    @pytest.fixture
    def edit_screen(self):
        return Mock()

    @pytest.fixture
    def utils(self, db, sent, edit_screen):
        utils = UpdateUtils(db, lambda key, user_id=None, **params: key, sent)
        utils._show_supplier_edit_interface = edit_screen
        return utils

    def test_too_few_arguments_show_the_usage_of_that_field(self, utils, sent):
        assert utils.handle_supplier_update(CHAT_ID, ["id-1"], "name") == {"status": "invalid_args"}
        sent.assert_called_once_with(CHAT_ID, "usage_update_supplier_name")

    def test_a_name_of_several_words_is_joined_and_written(self, utils, db, sent, edit_screen):
        result = utils.handle_supplier_update(CHAT_ID, ["id-1", "De", "Molen", " "], "name")

        assert result["status"] == "success"
        db.update_supplier.assert_called_once_with("id-1", {"name": "De Molen"})
        sent.assert_called_once_with(CHAT_ID, "supplier_name_updated")
        edit_screen.assert_called_once_with(CHAT_ID, db.get_supplier.return_value)

    def test_the_contact_email_is_checked_as_an_email(self, utils, db, sent):
        result = utils.handle_supplier_update(CHAT_ID, ["id-1", "not-an-email"], "contact_email")

        assert result["status"] == "validation_failed"
        db.update_supplier.assert_not_called()
        sent.assert_called_once_with(CHAT_ID, "failed_update_supplier_contact_email")

    def test_a_failed_write_tells_the_admin(self, utils, db, sent):
        db.update_supplier.return_value = False

        assert utils.handle_supplier_update(CHAT_ID, ["id-1", "New"], "name") == {"status": "update_failed"}
        sent.assert_called_once_with(CHAT_ID, "failed_update_supplier_name")


class TestCustomerUpdate:
    @pytest.fixture(autouse=True)
    def customer(self, db):
        db.get_customer.return_value = Customer(first_name="Old", last_name="Name", location="Utrecht")
        db.update_customer.return_value = True

    @pytest.fixture
    def edit_screen(self):
        return Mock()

    @pytest.fixture
    def utils(self, db, sent, edit_screen):
        utils = UpdateUtils(db, lambda key, user_id=None, **params: key, sent)
        utils._show_customer_edit_interface = edit_screen
        return utils

    def test_too_few_arguments_show_the_usage_of_that_field(self, utils, sent):
        assert utils.handle_customer_update(CHAT_ID, ["c-1"], "first_name") == {"status": "invalid_args"}
        sent.assert_called_once_with(CHAT_ID, "usage_update_user_first_name")

    @pytest.mark.parametrize("field", ["first_name", "last_name"])
    def test_a_name_has_a_message_of_its_own(self, utils, db, sent, edit_screen, field):
        result = utils.handle_customer_update(CHAT_ID, ["c-1", "New"], field)

        assert result["status"] == "success"
        db.update_customer.assert_called_once_with("c-1", {field: "New"})
        sent.assert_called_once_with(CHAT_ID, f"{field}_updated")
        edit_screen.assert_called_once_with(CHAT_ID, db.get_customer.return_value)

    def test_another_field_gets_the_generic_message(self, utils, db, sent):
        utils.handle_customer_update(CHAT_ID, ["c-1", "Amsterdam"], "location")

        db.update_customer.assert_called_once_with("c-1", {"location": "Amsterdam"})
        sent.assert_called_once_with(CHAT_ID, "field_updated")

    def test_a_location_is_limited_to_200_characters(self, utils, db, sent):
        result = utils.handle_customer_update(CHAT_ID, ["c-1", "x" * 201], "location")

        assert result["status"] == "validation_failed"
        db.update_customer.assert_not_called()
        sent.assert_called_once_with(CHAT_ID, "failed_update_location")

    def test_a_name_with_markup_characters_is_refused(self, utils, db):
        result = utils.handle_customer_update(CHAT_ID, ["c-1", "<b>Jan</b>"], "first_name")

        assert result == {"status": "validation_failed", "message": "invalid_chars"}
        db.update_customer.assert_not_called()
