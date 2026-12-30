"""/bug and /idea for customers, /feedback for the admin, and what happens to feedback on export and deletion, against
the (mocked) database"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from handlers.admin.feedback_commands import FEEDBACK_PER_PAGE, QUOTE_LENGTH, AdminFeedbackCommands
from handlers.customer.feedback_commands import MAX_LENGTH, MAX_PER_DAY, CustomerFeedbackCommands, clean_text
from models.entities import Customer, Feedback
from services.customer_deletion import CustomerDeletionService
from services.data_export import DataExportService
from services.database import DynamoDBService
from services.user_cache import UserCache
from tests.constants import ADMIN_ID

JAN = 101


@pytest.fixture
def db(dynamodb):
    UserCache.invalidate_cache()
    yield DynamoDBService()
    UserCache.invalidate_cache()


@pytest.fixture
def jan(db):
    customer = Customer(telegram_user_id=JAN, first_name="Jan", last_name="<b>J</b>", authorization_status="approved")
    db.create_customer(customer)
    return customer


@pytest.fixture
def admin_customer(db):
    customer = Customer(telegram_user_id=ADMIN_ID, first_name="Admin", authorization_status="approved")
    db.create_customer(customer)
    return customer


@pytest.fixture
def customer_handler(db):
    handler = CustomerFeedbackCommands(db, ADMIN_ID, "test", "token")
    with patch.object(handler, "_send_message", return_value={"success": True}) as send:
        handler.sent = send
        yield handler


@pytest.fixture
def admin_handler(db):
    handler = AdminFeedbackCommands(db, ADMIN_ID, "test", "token")
    with patch.object(handler, "_send_message", return_value={"success": True}) as send:
        handler.sent = send
        yield handler


def last_text(handler) -> str:
    return handler.sent.call_args.args[1]


def callbacks(handler) -> list[str]:
    markup = handler.sent.call_args.kwargs.get("reply_markup") or {"inline_keyboard": []}
    return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]


def rows(handler) -> list[list[str]]:
    markup = handler.sent.call_args.kwargs.get("reply_markup") or {"inline_keyboard": []}
    return [[b["callback_data"] for b in row] for row in markup["inline_keyboard"]]


def add_feedback(db, customer, text="it breaks", kind="bug", age_minutes=0) -> Feedback:
    feedback = Feedback(
        customer_id=customer.customer_id,
        kind=kind,
        text=text,
        created_at=datetime.now(UTC) - timedelta(minutes=age_minutes),
    )
    db.create_feedback(feedback)
    return feedback


class TestCleanText:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("  works fine  ", "works fine"),
            ("bell\x07 and\x00 null", "bell and null"),
            ("right‮to left", "rightto left"),  # a bidi override could disguise the text
            ("zero​width", "zerowidth"),
            ("👨‍👩‍👧 family", "👨‍👩‍👧 family"),  # the joiner of an emoji stays
            ("<b>bold</b> & co", "<b>bold</b> & co"),  # stored as typed: escaped when it is displayed
            ("\x07‮", ""),
        ],
    )
    def test_clean(self, text, expected):
        assert clean_text(text) == expected


class TestSubmit:
    @pytest.mark.parametrize(("method", "kind"), [("handle_bug", "bug"), ("handle_idea", "idea")])
    def test_saved_the_admin_told_and_thanked(self, db, customer_handler, jan, method, kind):
        result = getattr(customer_handler, method)(JAN, JAN, ["the", "<button>", "&", "co"])

        assert result["status"] == "success"
        [saved] = db.list_feedback()
        assert (saved.customer_id, saved.kind, saved.text) == (jan.customer_id, kind, "the <button> & co")
        notice, thanks = customer_handler.sent.call_args_list
        assert notice.args == (
            ADMIN_ID,
            customer_handler._t(
                f"feedback_admin_notice_{kind}",
                ADMIN_ID,
                name="Jan &lt;b&gt;J&lt;/b&gt;",
                text="the &lt;button&gt; &amp; co",
            ),
        )
        assert notice.kwargs["parse_mode"] == "HTML"
        assert thanks.args == (JAN, customer_handler._t(f"feedback_{kind}_thanks", JAN))

    @pytest.mark.parametrize("args", [[], ["‮"], None])
    def test_without_text_the_usage(self, db, customer_handler, jan, args):
        assert customer_handler.handle_idea(JAN, JAN, args) == {"status": "usage"}

        assert last_text(customer_handler) == customer_handler._t("feedback_idea_usage", JAN)
        assert db.list_feedback() == []

    def test_too_long(self, db, customer_handler, jan):
        text = "x" * (MAX_LENGTH + 1)

        assert customer_handler.handle_bug(JAN, JAN, [text]) == {"status": "too_long"}

        assert last_text(customer_handler) == customer_handler._t(
            "feedback_too_long", JAN, max=MAX_LENGTH, length=MAX_LENGTH + 1
        )
        assert db.list_feedback() == []

    def test_the_longest_allowed(self, db, customer_handler, jan):
        assert customer_handler.handle_bug(JAN, JAN, ["x" * MAX_LENGTH])["status"] == "success"

    def test_at_most_a_few_a_day(self, db, customer_handler, jan):
        for _ in range(MAX_PER_DAY - 1):
            add_feedback(db, jan, age_minutes=60)
        add_feedback(db, jan, age_minutes=25 * 60)  # more than a day ago: does not count

        assert customer_handler.handle_bug(JAN, JAN, ["one", "more"])["status"] == "success"
        assert customer_handler.handle_bug(JAN, JAN, ["too", "many"]) == {"status": "limit"}

        assert last_text(customer_handler) == customer_handler._t("feedback_limit", JAN, max=MAX_PER_DAY)
        assert len(db.list_feedback()) == MAX_PER_DAY + 1

    def test_the_admin_has_no_limit_and_no_notice(self, db, customer_handler, admin_customer):
        for _ in range(MAX_PER_DAY):
            add_feedback(db, admin_customer)

        assert customer_handler.handle_idea(ADMIN_ID, ADMIN_ID, ["mine"])["status"] == "success"

        assert [c.args[0] for c in customer_handler.sent.call_args_list] == [ADMIN_ID]
        assert last_text(customer_handler) == customer_handler._t("feedback_idea_thanks", ADMIN_ID)

    def test_an_unknown_user(self, db, customer_handler):
        assert customer_handler.handle_bug(999, 999, ["hello"]) == {"status": "not_found"}
        assert db.list_feedback() == []

    def test_a_save_failure(self, db, customer_handler, jan):
        with patch.object(db, "create_feedback", return_value=False):
            assert customer_handler.handle_bug(JAN, JAN, ["hello"]) == {"status": "error"}

        assert last_text(customer_handler) == customer_handler._t("feedback_save_failed", JAN)

    def test_a_read_failure_saves_nothing(self, db, customer_handler, jan):
        with patch.object(db, "list_feedback_by_customer", return_value=None):
            assert customer_handler.handle_bug(JAN, JAN, ["hello"]) == {"status": "error"}

        assert db.list_feedback() == []

    def test_the_text_is_never_logged(self, db, customer_handler, jan, caplog):
        with caplog.at_level("DEBUG"):
            customer_handler.handle_bug(JAN, JAN, ["secret", "words"])

        ours = [r.getMessage() for r in caplog.records if not r.name.startswith(("botocore", "boto3", "urllib3"))]
        assert ours
        assert not any("secret" in message for message in ours)


class TestFeedbackList:
    def test_empty(self, admin_handler):
        assert admin_handler.handle_feedback(ADMIN_ID, []) == {"status": "success", "feedback": 0}
        assert last_text(admin_handler) == admin_handler._t("feedback_empty", ADMIN_ID)

    def test_newest_first_escaped_with_three_buttons_each(self, db, admin_handler, jan):
        old = add_feedback(db, jan, "old <i>one</i>", "bug", age_minutes=60)
        new = add_feedback(db, jan, "new & idea", "idea")

        assert admin_handler.handle_feedback(ADMIN_ID, [])["feedback"] == 2

        text = last_text(admin_handler)
        assert text.startswith(admin_handler._t("feedback_header", ADMIN_ID, count=2))
        assert text.index("1. 💡 <b>Jan &lt;b&gt;J&lt;/b&gt;</b>") < text.index("2. 🐞")
        assert "\nnew &amp; idea" in text
        assert "\nold &lt;i&gt;one&lt;/i&gt;" in text
        assert admin_handler.sent.call_args.kwargs["parse_mode"] == "HTML"
        assert rows(admin_handler) == [
            [f"feedback_{action}_{new.feedback_id}_1" for action in ("done", "reject", "remove")],
            [f"feedback_{action}_{old.feedback_id}_1" for action in ("done", "reject", "remove")],
        ]

    def test_closed_ones_only_with_all(self, db, admin_handler, jan):
        done = add_feedback(db, jan, "fixed one", age_minutes=2)
        rejected = add_feedback(db, jan, "no way", age_minutes=1)
        still_open = add_feedback(db, jan, "still open")
        db.close_feedback(done.feedback_id, "done")
        db.close_feedback(rejected.feedback_id, "rejected")

        assert admin_handler.handle_feedback(ADMIN_ID, [])["feedback"] == 1
        assert "fixed one" not in last_text(admin_handler)

        assert admin_handler.handle_feedback(ADMIN_ID, ["ALL"])["feedback"] == 3
        text = last_text(admin_handler)
        assert text.startswith(admin_handler._t("feedback_header_all", ADMIN_ID, count=3))
        assert "· ✅\nfixed one" in text
        assert "· 🚫\nno way" in text
        assert rows(admin_handler) == [
            [f"feedback_{action}_{still_open.feedback_id}_1_a" for action in ("done", "reject", "remove")],
            [f"feedback_remove_{rejected.feedback_id}_1_a"],  # closed: only delete
            [f"feedback_remove_{done.feedback_id}_1_a"],
        ]

    def test_all_without_any(self, admin_handler):
        admin_handler.handle_feedback(ADMIN_ID, ["all"])

        assert last_text(admin_handler) == admin_handler._t("feedback_empty_all", ADMIN_ID)

    def test_paginated(self, db, admin_handler, jan):
        for age in range(FEEDBACK_PER_PAGE + 1):
            add_feedback(db, jan, f"text{age}", age_minutes=age)

        assert admin_handler.handle_feedback_page(ADMIN_ID, 2)["page"] == 2

        text = last_text(admin_handler)
        assert f"text{FEEDBACK_PER_PAGE}" in text
        assert "text0" not in text
        assert "page_feedback_1" in callbacks(admin_handler)

        admin_handler.handle_feedback_page(ADMIN_ID, 2, show_all=True)
        assert "page_feedback_all_1" in callbacks(admin_handler)

    def test_a_page_past_the_end_is_the_last(self, db, admin_handler, jan):
        add_feedback(db, jan)

        assert admin_handler.handle_feedback_page(ADMIN_ID, 5)["page"] == 1

    def test_a_deleted_customer(self, db, admin_handler):
        db.create_feedback(Feedback(customer_id="deadbeef-0000-0000-0000-000000000000", text="orphan"))

        admin_handler.handle_feedback(ADMIN_ID, [])

        assert f"<b>{admin_handler._t('feedback_unknown_customer', ADMIN_ID)}</b>" in last_text(admin_handler)

    def test_a_read_failure(self, db, admin_handler):
        with patch.object(db, "list_feedback", return_value=None):
            assert admin_handler.handle_feedback(ADMIN_ID, []) == {"status": "error"}


class TestClose:
    @pytest.mark.parametrize("kind", ["bug", "idea"])
    @pytest.mark.parametrize("status", ["done", "rejected"])
    def test_closed_the_customer_told_and_the_page_sent_again(self, db, admin_handler, jan, kind, status):
        feedback = add_feedback(db, jan, "the <button> & co", kind)

        result = admin_handler.handle_close_feedback(ADMIN_ID, feedback.feedback_id, status, 1)

        assert result == {"status": "success", "customer_told": True}
        stored = db.get_feedback(feedback.feedback_id)
        assert stored.status == status
        assert stored.closed_at is not None
        notice, page = admin_handler.sent.call_args_list
        assert notice.args == (
            JAN,
            admin_handler._t(f"feedback_customer_{kind}_{status}", JAN, text="the &lt;button&gt; &amp; co"),
        )
        assert notice.kwargs["parse_mode"] == "HTML"
        assert page.args[0] == ADMIN_ID
        assert page.args[1] == (
            admin_handler._t(f"feedback_closed_{status}", ADMIN_ID)
            + "\n\n"
            + admin_handler._t("feedback_empty", ADMIN_ID)
        )

    def test_a_long_text_is_quoted_shortly(self, db, admin_handler, jan):
        feedback = add_feedback(db, jan, "word " * 100)

        admin_handler.handle_close_feedback(ADMIN_ID, feedback.feedback_id, "done", 1)

        quote = ("word " * 100)[:QUOTE_LENGTH].rstrip() + "…"
        assert admin_handler.sent.call_args_list[0].args[1] == admin_handler._t(
            "feedback_customer_bug_done", JAN, text=quote
        )

    def test_a_second_tap_tells_nobody_again(self, db, admin_handler, jan):
        feedback = add_feedback(db, jan)
        admin_handler.handle_close_feedback(ADMIN_ID, feedback.feedback_id, "done", 1)
        admin_handler.sent.reset_mock()

        admin_handler.handle_close_feedback(ADMIN_ID, feedback.feedback_id, "rejected", 1)

        assert [c.args[0] for c in admin_handler.sent.call_args_list] == [ADMIN_ID]
        assert last_text(admin_handler).startswith(admin_handler._t("feedback_already_closed", ADMIN_ID))
        assert db.get_feedback(feedback.feedback_id).status == "done"

    def test_the_customer_cannot_be_told(self, db, admin_handler):
        orphan = Feedback(customer_id="deadbeef-0000-0000-0000-000000000000", text="orphan")
        db.create_feedback(orphan)

        result = admin_handler.handle_close_feedback(ADMIN_ID, orphan.feedback_id, "rejected", 1)

        assert result == {"status": "success", "customer_told": False}
        assert last_text(admin_handler).startswith(admin_handler._t("feedback_closed_rejected_not_told", ADMIN_ID))

    def test_the_admin_is_not_told_about_their_own(self, db, admin_handler, admin_customer):
        feedback = add_feedback(db, admin_customer)

        assert admin_handler.handle_close_feedback(ADMIN_ID, feedback.feedback_id, "done", 1)["customer_told"] is False
        assert admin_handler.sent.call_count == 1

    def test_from_the_all_list_the_all_list_again(self, db, admin_handler, jan):
        feedback = add_feedback(db, jan)

        admin_handler.handle_close_feedback(ADMIN_ID, feedback.feedback_id, "done", 1, show_all=True)

        assert admin_handler._t("feedback_header_all", ADMIN_ID, count=1) in last_text(admin_handler)
        assert callbacks(admin_handler) == [f"feedback_remove_{feedback.feedback_id}_1_a"]

    def test_unknown(self, admin_handler):
        admin_handler.handle_close_feedback(ADMIN_ID, "0f1e2d3c-0000-0000-0000-000000000000", "done", 1)

        assert last_text(admin_handler).startswith(admin_handler._t("feedback_not_found", ADMIN_ID))

    def test_a_failed_update(self, db, admin_handler, jan):
        feedback = add_feedback(db, jan)

        with patch.object(db, "close_feedback", return_value="error"):
            admin_handler.handle_close_feedback(ADMIN_ID, feedback.feedback_id, "done", 1)

        assert [c.args[0] for c in admin_handler.sent.call_args_list] == [ADMIN_ID]
        assert last_text(admin_handler).startswith(admin_handler._t("feedback_close_failed", ADMIN_ID))


class TestRemove:
    def test_removed_silently_and_the_page_sent_again(self, db, admin_handler, jan):
        gone = add_feedback(db, jan, "gone", age_minutes=1)
        kept = add_feedback(db, jan, "kept")

        assert admin_handler.handle_remove_feedback(ADMIN_ID, gone.feedback_id, 1) == {"status": "success"}

        assert db.get_feedback(gone.feedback_id) is None
        assert [c.args[0] for c in admin_handler.sent.call_args_list] == [ADMIN_ID]  # the customer hears nothing
        assert last_text(admin_handler).startswith(admin_handler._t("feedback_removed", ADMIN_ID))
        assert callbacks(admin_handler) == [
            f"feedback_{action}_{kept.feedback_id}_1" for action in ("done", "reject", "remove")
        ]

    def test_a_closed_one(self, db, admin_handler, jan):
        closed = add_feedback(db, jan)
        db.close_feedback(closed.feedback_id, "done")

        admin_handler.handle_remove_feedback(ADMIN_ID, closed.feedback_id, 1, show_all=True)

        assert db.get_feedback(closed.feedback_id) is None
        assert last_text(admin_handler) == (
            admin_handler._t("feedback_removed", ADMIN_ID) + "\n\n" + admin_handler._t("feedback_empty_all", ADMIN_ID)
        )

    def test_unknown(self, admin_handler):
        admin_handler.handle_remove_feedback(ADMIN_ID, "0f1e2d3c-0000-0000-0000-000000000000", 1)

        assert last_text(admin_handler).startswith(admin_handler._t("feedback_not_found", ADMIN_ID))

    def test_a_failed_delete(self, db, admin_handler, jan):
        feedback = add_feedback(db, jan)

        with patch.object(db, "delete_feedback", return_value=False):
            admin_handler.handle_remove_feedback(ADMIN_ID, feedback.feedback_id, 1)

        assert last_text(admin_handler).startswith(admin_handler._t("feedback_remove_failed", ADMIN_ID))
        assert db.get_feedback(feedback.feedback_id) is not None


class TestCloseInTheDatabase:
    def test_only_open_feedback_and_only_once(self, db, jan):
        feedback = add_feedback(db, jan)

        assert db.close_feedback(feedback.feedback_id, "rejected") == "closed"
        assert db.close_feedback(feedback.feedback_id, "done") == "not_open"
        assert db.close_feedback("0f1e2d3c-0000-0000-0000-000000000000", "done") == "not_open"
        assert db.get_feedback(feedback.feedback_id).status == "rejected"


class TestPersonalData:
    def test_in_the_export(self, db, jan):
        add_feedback(db, jan, "mine", "idea")
        add_feedback(db, Customer(customer_id="someone-else"), "not mine")

        data = DataExportService(db, lambda key, **params: key).collect(jan)

        assert [(f["kind"], f["text"]) for f in data["feedback"]] == [("idea", "mine")]

    def test_deleted_with_the_customer(self, db, jan):
        add_feedback(db, jan)
        other = add_feedback(db, Customer(customer_id="someone-else"))

        deleted, _ = CustomerDeletionService(db).delete(jan)

        assert deleted
        assert [f.feedback_id for f in db.list_feedback()] == [other.feedback_id]
