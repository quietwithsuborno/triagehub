"""Tests for tickets, comments, filters, docs, categories and AI triage.

Users in these tests: rahim is a customer (role user), karim is an agent,
jamal is a second customer. force_authenticate logs a user in without a real
token; the real JWT flow is tested in accounts/tests.py.
"""

from datetime import timedelta
from unittest import mock
from rest_framework.test import APITestCase
from accounts.models import User
from .models import Ticket, Comment, Category, AILog, TicketChange
from .stats import build_stats
from .assignment import release_tickets
from .triage import (
    FakeAIClient,
    OpenAICompatibleClient,
    TriageValidationError,
    build_triage_prompt,
    get_ai_client,
    parse_triage_response,
    run_triage,
)
from django.conf import settings
from django.utils import timezone
from django.contrib import admin
from django.contrib.messages.storage.fallback import FallbackStorage
from django.db.models import ProtectedError
from rest_framework_simplejwt.tokens import RefreshToken
from accounts.admin import CustomUserAdmin
from django.test import SimpleTestCase, override_settings, RequestFactory
from django.core.cache import cache
from rest_framework.throttling import SimpleRateThrottle


class TicketPermissionTests(APITestCase):
    """Who can see, create, change and delete which tickets."""

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        self.karim = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.rahim_ticket = Ticket.objects.create(
            title="Rahim ticket", description="rahim er problem", created_by=self.rahim
        )
        self.karim_ticket = Ticket.objects.create(
            title="karim ticket", description="karim er problem", created_by=self.karim
        )

    def test_anonymous_cannot_list_tickets(self):
        response = self.client.get("/api/v1/tickets/")
        self.assertEqual(response.status_code, 401)

    def test_user_sees_only_own_tickets(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.get("/api/v1/tickets/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)

        self.assertEqual(response.data["results"][0]["id"], self.rahim_ticket.id)

    def test_user_cannot_delete_ticket(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.delete(f"/api/v1/tickets/{self.rahim_ticket.id}/")
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Ticket.objects.filter(id=self.rahim_ticket.id).exists())

    def test_agent_can_delete_ticket(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.delete(f"/api/v1/tickets/{self.rahim_ticket.id}/")
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Ticket.objects.filter(id=self.rahim_ticket.id).exists())

    # 404, not 403: a customer should not even learn that the ticket exists.
    def test_user_cannot_view_other_users_ticket(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.get(f"/api/v1/tickets/{self.karim_ticket.id}/")
        self.assertEqual(response.status_code, 404)

    def test_user_cannot_update_ticket(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.patch(
            f"/api/v1/tickets/{self.rahim_ticket.id}/", {"status": "closed"}
        )
        self.assertEqual(response.status_code, 403)
        # refresh_from_db reloads the row, to prove the database did not change.
        self.rahim_ticket.refresh_from_db()
        self.assertEqual(self.rahim_ticket.status, Ticket.Status.OPEN)

    def test_agent_can_update_status(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.patch(
            f"/api/v1/tickets/{self.rahim_ticket.id}/", {"status": "in_progress"}
        )
        self.assertEqual(response.status_code, 200)
        self.rahim_ticket.refresh_from_db()
        self.assertEqual(self.rahim_ticket.status, Ticket.Status.IN_PROGRESS)

    def test_agent_sees_all_tickets(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.get("/api/v1/tickets/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 2)

    def test_admin_sees_all_and_can_resolve(self):
        admin = User.objects.create_user(
            username="boss", password="pass12345", role=User.Role.ADMIN
        )
        self.client.force_authenticate(user=admin)
        response = self.client.get("/api/v1/tickets/")
        self.assertEqual(response.data["count"], 2)

        response = self.client.patch(
            f"/api/v1/tickets/{self.rahim_ticket.id}/", {"status": "resolved"}
        )
        self.assertEqual(response.status_code, 200)

    def test_agent_can_assign_ticket_to_agent(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.patch(
            f"/api/v1/tickets/{self.rahim_ticket.id}/", {"assigned_to": self.karim.id}
        )
        self.assertEqual(response.status_code, 200)
        self.rahim_ticket.refresh_from_db()
        self.assertEqual(self.rahim_ticket.assigned_to, self.karim)

    def test_user_creates_ticket_with_defaults(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.post(
            "/api/v1/tickets/",
            {"title": "New problem", "description": "Something is broken"},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["status"], "open")
        self.assertEqual(response.data["priority"], "medium")
        self.assertEqual(response.data["created_by_username"], "rahim")

    # created_by is read-only, so the value in the request is ignored.
    def test_user_cannot_create_ticket_as_someone_else(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.post(
            "/api/v1/tickets/",
            {
                "title": "Fake",
                "description": "Pretending to be karim",
                "created_by": self.karim.id,
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["created_by"], self.rahim.id)

    def test_anonymous_cannot_view_ticket_or_comments(self):
        response = self.client.get(f"/api/v1/tickets/{self.rahim_ticket.id}/")
        self.assertEqual(response.status_code, 401)

        response = self.client.get(f"/api/v1/tickets/{self.rahim_ticket.id}/comments/")
        self.assertEqual(response.status_code, 401)

    # The request still succeeds (201); the server just replaces the values.
    def test_user_cannot_set_triage_fields_on_create(self):
        billing = Category.objects.create(name="Billing")
        self.client.force_authenticate(user=self.rahim)
        response = self.client.post(
            "/api/v1/tickets/",
            {
                "title": "Please fix fast",
                "description": "I want this to be urgent",
                "priority": "urgent",
                "status": "closed",
                "category": billing.id,
                "assigned_to": self.karim.id,
            },
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["priority"], "medium")
        self.assertEqual(response.data["status"], "open")
        self.assertIsNone(response.data["category"])
        self.assertIsNone(response.data["assigned_to"])

    def test_agent_can_set_triage_fields_on_create(self):
        billing = Category.objects.create(name="Billing")
        self.client.force_authenticate(user=self.karim)
        response = self.client.post(
            "/api/v1/tickets/",
            {
                "title": "Server down for all customers",
                "description": "Reported by phone",
                "priority": "urgent",
                "category": billing.id,
                "assigned_to": self.karim.id,
            },
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["priority"], "urgent")
        self.assertEqual(response.data["category"], billing.id)
        self.assertEqual(response.data["assigned_to"], self.karim.id)

    def test_cannot_assign_ticket_to_regular_user(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.patch(
            f"/api/v1/tickets/{self.rahim_ticket.id}/", {"assigned_to": self.rahim.id}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("assigned_to", response.data)
        self.rahim_ticket.refresh_from_db()
        self.assertIsNone(self.rahim_ticket.assigned_to)

    def test_ticket_shows_category_name(self):
        bug = Category.objects.create(name="Bug")
        self.rahim_ticket.category = bug
        self.rahim_ticket.save()

        self.client.force_authenticate(user=self.rahim)
        response = self.client.get(f"/api/v1/tickets/{self.rahim_ticket.id}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["category"], bug.id)
        self.assertEqual(response.data["category_name"], "Bug")

    def test_ticket_without_category_has_null_category_name(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.get(f"/api/v1/tickets/{self.rahim_ticket.id}/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("category_name", response.data)
        self.assertIsNone(response.data["category_name"])


class CommentPrivacyTests(APITestCase):
    """Internal notes stay hidden from customers.

    setUp makes one ticket with one public comment (by rahim) and one
    internal note (by karim).
    """

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        self.karim = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.ticket = Ticket.objects.create(
            title="rahim ticket", description="rahim er problem", created_by=self.rahim
        )
        Comment.objects.create(
            ticket=self.ticket, author=self.rahim, body="public comment"
        )
        Comment.objects.create(
            ticket=self.ticket,
            author=self.karim,
            body="private note",
            is_internal=True,
        )

        self.url = f"/api/v1/tickets/{self.ticket.id}/comments/"

    def test_user_cannot_see_internal_comments(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertFalse(response.data[0]["is_internal"])

    def test_user_cannot_create_internal_comment(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.post(
            self.url, {"body": "ami orivate banate chai", "is_internal": True}
        )
        self.assertEqual(response.status_code, 201)
        self.assertFalse(response.data["is_internal"])

    # created_at was once a date only. A "T" in the ISO string
    # (2026-11-05T10:30:00Z) means the time is included.
    def test_comment_created_at_includes_time(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("T", response.data[0]["created_at"])

    def test_agent_can_create_internal_note(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.post(
            self.url, {"body": "Team note", "is_internal": True}
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data["is_internal"])

    def test_user_cannot_see_comments_on_other_users_ticket(self):
        jamal = User.objects.create_user(username="jamal", password="pass12345")
        self.client.force_authenticate(user=jamal)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 404)

    def test_user_cannot_comment_as_someone_else(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.post(
            self.url, {"body": "Fake comment", "author": self.karim.id}
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["author"], self.rahim.id)

    def test_comments_show_author_name_and_role(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)

        self.assertEqual(response.data[0]["author_username"], "rahim")
        self.assertEqual(response.data[0]["author_role"], "user")

        self.assertEqual(response.data[1]["author_username"], "karim")
        self.assertEqual(response.data[1]["author_role"], "agent")


class CommentLengthTests(APITestCase):
    """8H (W6): a comment is at most 5000 characters, like a description.

    Before there was no limit: one request could store megabytes of text, and
    the ticket page would show all of it to everyone who opens the ticket.
    """

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        ticket = Ticket.objects.create(
            title="T", description="D", created_by=self.rahim
        )
        self.url = f"/api/v1/tickets/{ticket.id}/comments/"
        self.client.force_authenticate(self.rahim)

    # Boundary: exactly the limit must still pass.
    def test_5000_characters_are_allowed(self):
        response = self.client.post(self.url, {"body": "a" * 5000})
        self.assertEqual(response.status_code, 201)

    def test_5001_characters_are_refused(self):
        response = self.client.post(self.url, {"body": "a" * 5001})
        self.assertEqual(response.status_code, 400)
        self.assertIn("body", response.data)
        self.assertFalse(Comment.objects.exists())


class TicketFilterTests(APITestCase):
    """Filtering, search and pagination on the ticket list (as an agent)."""

    def setUp(self):
        self.karim = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        Ticket.objects.create(
            title="Payment page error",
            description="Customers cannot pay",
            status=Ticket.Status.OPEN,
            created_by=self.karim,
        )
        Ticket.objects.create(
            title="Dark mode request",
            description="Please add dark mode",
            status=Ticket.Status.RESOLVED,
            created_by=self.karim,
        )
        self.client.force_authenticate(user=self.karim)

    def test_filter_by_status(self):
        response = self.client.get("/api/v1/tickets/?status=resolved")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["title"], "Dark mode request")

    def test_search_by_word(self):
        response = self.client.get("/api/v1/tickets/?search=payment")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["title"], "Payment page error")

    def test_filter_by_priority(self):
        Ticket.objects.create(
            title="Server down",
            description="Nothing loads",
            priority=Ticket.Priority.URGENT,
            created_by=self.karim,
        )
        response = self.client.get("/api/v1/tickets/?priority=urgent")
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["title"], "Server down")

    def test_filter_by_category(self):
        billing = Category.objects.create(name="Billing")
        Ticket.objects.create(
            title="Invoice missing",
            description="No invoice email",
            category=billing,
            created_by=self.karim,
        )
        response = self.client.get(f"/api/v1/tickets/?category={billing.id}")
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["title"], "Invoice missing")

    def test_search_in_description(self):
        response = self.client.get("/api/v1/tickets/?search=customers")
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["title"], "Payment page error")

    def test_list_is_paginated(self):
        for i in range(11):
            Ticket.objects.create(
                title=f"Bulk ticket {i}", description="bulk", created_by=self.karim
            )
        response = self.client.get("/api/v1/tickets/")
        # 2 tickets from setUp + 11 here = 13 in total, but PAGE_SIZE is 10.
        self.assertEqual(response.data["count"], 13)
        self.assertEqual(len(response.data["results"]), 10)
        self.assertIsNotNone(response.data["next"])


class APIDocsTests(APITestCase):
    """The schema and Swagger page load (and the schema builds without errors)."""

    def test_schema_is_available(self):
        response = self.client.get("/api/schema/")
        self.assertEqual(response.status_code, 200)

    def test_docs_page_is_available(self):
        response = self.client.get("/api/docs/")
        self.assertEqual(response.status_code, 200)


class CategoryAPITests(APITestCase):
    """Read-only category list."""

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        Category.objects.create(name="Bug")
        Category.objects.create(name="Billing")
        self.url = "/api/v1/categories/"

    def test_logged_in_user_can_list_categories(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        names = [category["name"] for category in response.data]
        self.assertEqual(names, ["Billing", "Bug"])  # sorted by name, not by id

    def test_anonymous_cannot_list_categories(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 401)

    def test_user_cannot_create_category(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.post(self.url, {"name": "Hacked"})
        # 405 Method Not Allowed: POST does not exist on this endpoint for anyone.
        self.assertEqual(response.status_code, 405)
        self.assertFalse(Category.objects.filter(name="Hacked").exists())


class AILogModelTests(APITestCase):
    """The AI log model on its own, without any AI call."""

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        self.ticket = Ticket.objects.create(
            title="Cannot login", description="Error 500", created_by=self.rahim
        )

    def test_log_is_linked_to_its_ticket(self):
        log = AILog.objects.create(
            ticket=self.ticket,
            purpose=AILog.Purpose.TRIAGE,
            status=AILog.Status.SUCCESS,
            input_tokens=1200,
            output_tokens=80,
        )
        self.assertEqual(list(self.ticket.ai_logs.all()), [log])

    def test_deleting_ticket_keeps_its_logs(self):
        log = AILog.objects.create(
            ticket=self.ticket,
            purpose=AILog.Purpose.TRIAGE,
            status=AILog.Status.ERROR,
            error_message="Timeout",
        )
        self.ticket.delete()
        log.refresh_from_db()
        self.assertIsNone(log.ticket)
        self.assertEqual(log.error_message, "Timeout")


class TriagePromptTests(SimpleTestCase):
    """The triage prompt and the fake AI client (no database needed)."""

    def setUp(self):
        self.instructions, self.ticket_text = build_triage_prompt(
            "Cannot login", "Error 500 since morning", ["Account", "Billing", "Bug"]
        )

    def test_prompt_lists_every_category(self):
        self.assertIn("Account, Billing, Bug", self.instructions)

    # Guards against drift: if a new priority is added to the model,
    # the AI must be told about it too.
    def test_prompt_lists_every_priority_value(self):
        for value in Ticket.Priority.values:
            self.assertIn(f"- {value}:", self.instructions)

    def test_customer_text_stays_out_of_instructions(self):
        self.assertTrue(self.ticket_text.startswith("<ticket>"))
        self.assertTrue(self.ticket_text.endswith("</ticket>"))
        self.assertIn("Cannot login", self.ticket_text)
        self.assertNotIn("Cannot login", self.instructions)

    def test_fake_client_returns_its_text_and_records_the_call(self):
        client = FakeAIClient(text='{"priority": "high"}')
        response = client.complete(self.instructions, self.ticket_text)
        self.assertEqual(response.text, '{"priority": "high"}')
        self.assertEqual(response.provider, "fake")
        self.assertEqual(client.calls, [(self.instructions, self.ticket_text)])

    def test_fake_client_can_simulate_a_failure(self):
        client = FakeAIClient(error=TimeoutError("AI took too long"))
        with self.assertRaises(TimeoutError):
            client.complete(self.instructions, self.ticket_text)


class TriageValidationTests(SimpleTestCase):
    """The check of the AI's answer: what is accepted, fixed or rejected."""

    CATEGORIES = ["Account", "Billing", "Bug"]

    def parse(self, text):
        return parse_triage_response(text, self.CATEGORIES)

    def assertRejected(self, text, reason):
        # assertRaisesMessage also checks that the error explains the reason.
        with self.assertRaisesMessage(TriageValidationError, reason):
            self.parse(text)

    # --- accepted ---

    def test_valid_answer_is_accepted(self):
        result = self.parse(
            '{"category": "Billing", "priority": "high", "summary": "Charged twice."}'
        )
        self.assertEqual(result.category_name, "Billing")
        self.assertEqual(result.priority, "high")
        self.assertEqual(result.summary, "Charged twice.")

    def test_extra_words_and_code_fence_around_json_are_ignored(self):
        text = (
            "Here is the triage:\n```json\n"
            '{"category": "Bug", "priority": "low", "summary": "Typo on page."}'
            "\n```"
        )
        self.assertEqual(self.parse(text).category_name, "Bug")

    def test_case_and_spaces_are_fixed(self):
        result = self.parse(
            '{"category": " billing ", "priority": " URGENT ", "summary": " Down. "}'
        )
        self.assertEqual(result.category_name, "Billing")  # our exact spelling
        self.assertEqual(result.priority, "urgent")
        self.assertEqual(result.summary, "Down.")

    def test_null_category_is_allowed(self):
        result = self.parse(
            '{"category": null, "priority": "low", "summary": "General question."}'
        )
        self.assertIsNone(result.category_name)

    # Boundary: exactly the limit must still pass.
    def test_summary_of_300_characters_is_allowed(self):
        summary = "a" * 300
        result = self.parse(
            f'{{"category": "Bug", "priority": "low", "summary": "{summary}"}}'
        )
        self.assertEqual(len(result.summary), 300)

    # --- rejected ---

    def test_answer_without_json_is_rejected(self):
        self.assertRejected("Sorry, I cannot help with that.", "No JSON object")

    def test_broken_json_is_rejected(self):
        self.assertRejected("{category: Bug}", "not valid JSON")

    # 8H (A12): the audit feared a crash when the AI's JSON is not an object
    # (a list, quoted text, null, a number). The parser cuts from the first "{"
    # to the last "}", so these have no "{" and stop at "No JSON object"; two
    # objects side by side are cut into broken JSON. Neither reaches .get().
    def test_json_that_is_not_an_object_is_rejected(self):
        for text in ["[]", '"unexpected"', "null", "42", ""]:
            with self.subTest(text=text):
                self.assertRejected(text, "No JSON object")
        self.assertRejected(
            '[{"category": "Bug"}, {"priority": "low"}]', "not valid JSON"
        )

    def test_unknown_category_is_rejected(self):
        self.assertRejected(
            '{"category": "Payment", "priority": "high", "summary": "x"}',
            "Unknown category",
        )

    def test_category_that_is_not_text_is_rejected(self):
        self.assertRejected(
            '{"category": 2, "priority": "high", "summary": "x"}',
            "Category must be text",
        )

    def test_unknown_priority_is_rejected(self):
        self.assertRejected(
            '{"category": "Bug", "priority": "critical", "summary": "x"}',
            "Unknown priority",
        )

    def test_missing_priority_is_rejected(self):
        self.assertRejected(
            '{"category": "Bug", "summary": "x"}', "Priority is missing"
        )

    def test_missing_summary_is_rejected(self):
        self.assertRejected(
            '{"category": "Bug", "priority": "low"}', "Summary is missing"
        )

    def test_blank_summary_is_rejected(self):
        self.assertRejected(
            '{"category": "Bug", "priority": "low", "summary": "   "}',
            "Summary is missing",
        )

    def test_summary_over_300_characters_is_rejected(self):
        summary = "a" * 301
        self.assertRejected(
            f'{{"category": "Bug", "priority": "low", "summary": "{summary}"}}',
            "the limit is 300",
        )


class RunTriageTests(APITestCase):
    """run_triage with a fake AI: the result it returns and the log it writes."""

    VALID_ANSWER = (
        '{"category": "billing", "priority": "high", "summary": "Charged twice."}'
    )

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        Category.objects.create(name="Billing")
        Category.objects.create(name="Bug")
        self.ticket = Ticket.objects.create(
            title="Double payment",
            description="My card was charged twice.",
            created_by=self.rahim,
        )

    def test_no_client_means_no_call_and_no_log(self):
        self.assertIsNone(run_triage(self.ticket, None))
        self.assertEqual(AILog.objects.count(), 0)

    def test_valid_answer_returns_result_and_logs_success(self):
        result = run_triage(self.ticket, FakeAIClient(text=self.VALID_ANSWER))
        self.assertEqual(result.category_name, "Billing")
        self.assertEqual(result.priority, "high")

        log = AILog.objects.get()  # exactly one log, or this line fails
        self.assertEqual(log.status, AILog.Status.SUCCESS)
        self.assertEqual(log.ticket, self.ticket)
        self.assertEqual(log.provider, "fake")
        self.assertEqual(log.input_tokens, 100)
        self.assertEqual(log.raw_response, self.VALID_ANSWER)
        self.assertIsNotNone(log.latency_ms)

    def test_ai_error_returns_none_and_logs_error(self):
        client = FakeAIClient(error=TimeoutError("AI took too long"))
        self.assertIsNone(run_triage(self.ticket, client))

        log = AILog.objects.get()
        self.assertEqual(log.status, AILog.Status.ERROR)
        self.assertEqual(log.error_message, "TimeoutError: AI took too long")
        self.assertIsNone(log.input_tokens)  # no answer, so no token count

    def test_invalid_answer_returns_none_and_logs_invalid(self):
        answer = '{"category": "Payment", "priority": "high", "summary": "x"}'
        self.assertIsNone(run_triage(self.ticket, FakeAIClient(text=answer)))

        log = AILog.objects.get()
        self.assertEqual(log.status, AILog.Status.INVALID)
        self.assertIn("Unknown category", log.error_message)
        self.assertEqual(log.raw_response, answer)  # kept for debugging
        self.assertEqual(log.input_tokens, 100)  # the call still cost tokens

    def test_prompt_uses_categories_from_the_database(self):
        client = FakeAIClient(text=self.VALID_ANSWER)
        run_triage(self.ticket, client)
        instructions, ticket_text = client.calls[0]
        self.assertIn("Billing, Bug", instructions)
        self.assertIn("My card was charged twice.", ticket_text)


class TicketTriageAPITests(APITestCase):
    """Creating a ticket through the API runs the AI triage (with a fake AI).

    mock.patch swaps get_ai_client for the length of one request, so the real
    view code runs unchanged but talks to a FakeAIClient.
    """

    VALID_ANSWER = (
        '{"category": "Billing", "priority": "high", "summary": "Charged twice."}'
    )

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        self.karim = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.billing = Category.objects.create(name="Billing")
        self.bug = Category.objects.create(name="Bug")

    def create_ticket(self, user, ai, **extra_fields):
        """POST a new ticket as user, with ai as the AI client."""
        self.client.force_authenticate(user=user)
        data = {
            "title": "Double payment",
            "description": "My card was charged twice.",
            **extra_fields,
        }
        with mock.patch("tickets.triage.get_ai_client", return_value=ai):
            return self.client.post("/api/v1/tickets/", data)

    def test_customer_ticket_gets_the_ai_values(self):
        response = self.create_ticket(self.rahim, FakeAIClient(text=self.VALID_ANSWER))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["category"], self.billing.id)
        self.assertEqual(response.data["priority"], "high")
        self.assertEqual(response.data["ai_summary"], "Charged twice.")
        # The database has them too, not only the response.
        ticket = Ticket.objects.get(id=response.data["id"])
        self.assertEqual(ticket.priority, "high")

    def test_ai_error_still_creates_the_ticket_with_defaults(self):
        ai = FakeAIClient(error=TimeoutError("AI took too long"))
        response = self.create_ticket(self.rahim, ai)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(response.data["category"])
        self.assertEqual(response.data["priority"], "medium")
        self.assertEqual(response.data["ai_summary"], "")
        self.assertEqual(AILog.objects.get().status, AILog.Status.ERROR)

    def test_invalid_ai_answer_still_creates_the_ticket_with_defaults(self):
        response = self.create_ticket(self.rahim, FakeAIClient(text="Sorry."))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["priority"], "medium")
        self.assertEqual(AILog.objects.get().status, AILog.Status.INVALID)

    def test_agent_ticket_keeps_agent_choices_and_gets_summary(self):
        response = self.create_ticket(
            self.karim,
            FakeAIClient(text=self.VALID_ANSWER),
            priority="urgent",
            category=self.bug.id,
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["priority"], "urgent")  # not the AI's "high"
        self.assertEqual(response.data["category"], self.bug.id)  # not Billing
        self.assertEqual(response.data["ai_summary"], "Charged twice.")

    def test_description_of_5000_characters_is_accepted(self):
        response = self.create_ticket(self.rahim, None, description="a" * 5000)
        self.assertEqual(response.status_code, 201, response.data)

    def test_description_over_5000_characters_is_rejected(self):
        ai = FakeAIClient(text=self.VALID_ANSWER)
        response = self.create_ticket(self.rahim, ai, description="a" * 5001)
        self.assertEqual(response.status_code, 400)
        self.assertIn("description", response.data)
        self.assertEqual(ai.calls, [])  # the AI was never asked

    def test_unexpected_triage_error_still_returns_201(self):
        self.client.force_authenticate(user=self.rahim)
        # Patch where views looks the name up: tickets.views, not tickets.triage.
        with mock.patch(
            "tickets.views.triage_ticket", side_effect=RuntimeError("a bug")
        ):
            with self.assertLogs("tickets.views", level="ERROR"):
                response = self.client.post(
                    "/api/v1/tickets/", {"title": "T", "description": "D"}
                )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(Ticket.objects.filter(id=response.data["id"]).exists())


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


class AIClientSettingsTests(SimpleTestCase):
    """get_ai_client reads .env settings; the real client, without network."""

    # Proves the guard at the end of settings.py: tests never call a real AI,
    # even when .env turns AI triage on.
    def test_ai_is_off_while_tests_run(self):
        self.assertFalse(settings.AI_TRIAGE_ENABLED)

    @override_settings(AI_TRIAGE_ENABLED=False)
    def test_ai_off_gives_no_client(self):
        self.assertIsNone(get_ai_client())

    @override_settings(
        AI_TRIAGE_ENABLED=True, AI_BASE_URL=GEMINI_URL, AI_API_KEY="", AI_MODEL="m"
    )
    def test_missing_key_gives_no_client_and_a_warning(self):
        with self.assertLogs("tickets.triage", level="WARNING"):
            self.assertIsNone(get_ai_client())

    @override_settings(
        AI_TRIAGE_ENABLED=True,
        AI_BASE_URL=GEMINI_URL,
        AI_API_KEY="test-key",
        AI_MODEL="gemini-test",
    )
    def test_full_settings_give_the_real_client(self):
        client = get_ai_client()
        self.assertIsInstance(client, OpenAICompatibleClient)
        self.assertEqual(client.provider, "generativelanguage.googleapis.com")
        self.assertEqual(client.model, "gemini-test")

    def test_real_client_sends_two_messages_and_reads_tokens(self):
        client = OpenAICompatibleClient(GEMINI_URL, "test-key", "gemini-test", 10)
        # Replace the openai library's client with a mock: no network call.
        client.client = mock.Mock()
        fake_response = mock.Mock()
        fake_response.choices = [mock.Mock(message=mock.Mock(content="answer"))]
        fake_response.usage = mock.Mock(prompt_tokens=321, completion_tokens=12)
        client.client.chat.completions.create.return_value = fake_response

        response = client.complete("our rules", "<ticket>...</ticket>")

        client.client.chat.completions.create.assert_called_once_with(
            model="gemini-test",
            messages=[
                {"role": "system", "content": "our rules"},
                {"role": "user", "content": "<ticket>...</ticket>"},
            ],
        )
        self.assertEqual(response.text, "answer")
        self.assertEqual(response.input_tokens, 321)
        self.assertEqual(response.output_tokens, 12)

    def test_real_client_sends_an_image_as_a_data_address(self):
        client = OpenAICompatibleClient(GEMINI_URL, "test-key", "gemini-test", 10)
        client.client = mock.Mock()
        fake_response = mock.Mock()
        fake_response.choices = [mock.Mock(message=mock.Mock(content="A form"))]
        fake_response.usage = mock.Mock(prompt_tokens=300, completion_tokens=50)
        client.client.chat.completions.create.return_value = fake_response

        response = client.describe_image("our rules", b"\x89PNG", "image/png")

        messages = client.client.chat.completions.create.call_args.kwargs["messages"]
        self.assertEqual(messages[0], {"role": "system", "content": "our rules"})
        image_part = messages[1]["content"][1]
        self.assertEqual(
            image_part["image_url"]["url"], "data:image/png;base64,iVBORw=="
        )
        self.assertEqual(response.text, "A form")
        self.assertEqual(response.input_tokens, 300)

    def test_real_client_embeds_several_texts_in_order(self):
        client = OpenAICompatibleClient(GEMINI_URL, "test-key", "gemini-test", 10)
        client.client = mock.Mock()
        # The answers come back in the wrong order on purpose.
        client.client.embeddings.create.return_value = mock.Mock(
            data=[
                mock.Mock(index=1, embedding=[0.0, 1.0]),
                mock.Mock(index=0, embedding=[1.0, 0.0]),
            ],
            usage=None,
        )

        response = client.embed(["first", "second"], "embed-model", 2)

        client.client.embeddings.create.assert_called_once_with(
            model="embed-model", input=["first", "second"], dimensions=2
        )
        self.assertEqual(response.vectors, [[1.0, 0.0], [0.0, 1.0]])
        self.assertEqual(response.model_name, "embed-model")
        self.assertIsNone(response.input_tokens)

    def test_real_client_keeps_the_order_when_an_index_is_missing(self):
        client = OpenAICompatibleClient(GEMINI_URL, "test-key", "gemini-test", 10)
        client.client = mock.Mock()
        # Gemini leaves the index out of some answers.
        client.client.embeddings.create.return_value = mock.Mock(
            data=[
                mock.Mock(index=0, embedding=[1.0, 0.0]),
                mock.Mock(index=None, embedding=[0.0, 1.0]),
            ],
            usage=None,
        )

        response = client.embed(["first", "second"], "embed-model", 2)

        self.assertEqual(response.vectors, [[1.0, 0.0], [0.0, 1.0]])

    def test_real_client_sends_a_temperature_only_when_one_is_given(self):
        for temperature in [None, 0.2]:
            client = OpenAICompatibleClient(
                GEMINI_URL, "test-key", "gemini-test", 10, temperature=temperature
            )
            client.client = mock.Mock()
            client.client.chat.completions.create.return_value = mock.Mock(
                choices=[mock.Mock(message=mock.Mock(content="{}"))], usage=None
            )
            client.complete("our rules", "<ticket>...</ticket>")
            sent = client.client.chat.completions.create.call_args.kwargs
            self.assertEqual(sent.get("temperature"), temperature)
            self.assertEqual("temperature" in sent, temperature is not None)


class ThrottleTests(APITestCase):
    """Speed limits: too many requests in a short time get 429.

    Tests normally run with very high limits (see TESTING in settings.py).
    Here mock.patch.dict sets low limits for one test only.
    """

    def setUp(self):
        # Throttling counts requests in the cache. Start every test from zero.
        cache.clear()

    def test_too_many_login_attempts_get_429(self):
        data = {"username": "nobody", "password": "wrong-password"}
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {"anon": "3/minute"}):
            for _ in range(3):
                response = self.client.post("/api/v1/auth/login/", data)
                self.assertEqual(response.status_code, 401)
            response = self.client.post("/api/v1/auth/login/", data)
        self.assertEqual(response.status_code, 429)

    def login_from(self, forwarded_for):
        """A wrong login that says it comes from `forwarded_for`."""
        return self.client.post(
            "/api/v1/auth/login/",
            {"username": "nobody", "password": "wrong-password"},
            HTTP_X_FORWARDED_FOR=forwarded_for,
        )

    def test_a_new_forwarded_for_header_each_try_does_not_reset_the_limit(self):
        # 8F (A1): anyone can write this header. Without a proxy it must be
        # ignored, so every try counts for the real connection address.
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {"anon": "3/minute"}):
            for number in range(3):
                self.assertEqual(self.login_from(f"10.0.0.{number}").status_code, 401)
            self.assertEqual(self.login_from("10.0.0.99").status_code, 429)

    def test_behind_one_proxy_only_the_address_it_adds_counts(self):
        # With one proxy (nginx) in front, NUM_PROXIES=1: the proxy adds the
        # real address at the end of the header; what the client wrote before
        # it changes nothing.
        behind_proxy = {**settings.REST_FRAMEWORK, "NUM_PROXIES": 1}
        with override_settings(REST_FRAMEWORK=behind_proxy):
            with mock.patch.dict(
                SimpleRateThrottle.THROTTLE_RATES, {"anon": "3/minute"}
            ):
                for number in range(3):
                    response = self.login_from(f"10.0.0.{number}, 203.0.113.7")
                    self.assertEqual(response.status_code, 401)
                response = self.login_from("10.0.0.99, 203.0.113.7")
                self.assertEqual(response.status_code, 429)

    def test_too_many_new_tickets_get_429_but_reading_still_works(self):
        rahim = User.objects.create_user(username="rahim", password="pass12345")
        self.client.force_authenticate(user=rahim)
        data = {"title": "T", "description": "D"}
        with mock.patch.dict(
            SimpleRateThrottle.THROTTLE_RATES, {"ticket_create": "2/hour"}
        ):
            for _ in range(2):
                response = self.client.post("/api/v1/tickets/", data)
                self.assertEqual(response.status_code, 201)
            response = self.client.post("/api/v1/tickets/", data)
            self.assertEqual(response.status_code, 429)
            # The stricter limit is only for creating; the list still opens.
            self.assertEqual(self.client.get("/api/v1/tickets/").status_code, 200)


class TicketHistoryWriteTests(APITestCase):
    """Updating a ticket through the API writes its history."""

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        self.karim = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.ticket = Ticket.objects.create(
            title="Rahim ticket", description="rahim er problem", created_by=self.rahim
        )
        self.url = f"/api/v1/tickets/{self.ticket.id}/"
        self.client.force_authenticate(user=self.karim)

    def test_status_change_is_recorded(self):
        response = self.client.patch(self.url, {"status": "in_progress"})
        self.assertEqual(response.status_code, 200)
        change = TicketChange.objects.get(ticket=self.ticket)
        self.assertEqual(change.field_name, "status")
        self.assertEqual(change.old_value, "open")
        self.assertEqual(change.new_value, "in_progress")
        self.assertEqual(change.changed_by, self.karim)

    def test_one_update_can_record_several_fields(self):
        self.client.patch(self.url, {"status": "in_progress", "priority": "urgent"})
        fields = set(self.ticket.changes.values_list("field_name", flat=True))
        self.assertEqual(fields, {"status", "priority"})

    def test_same_value_records_nothing(self):
        # The ticket is already open, so sending "open" changes nothing.
        response = self.client.patch(self.url, {"status": "open"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(TicketChange.objects.count(), 0)

    def test_category_and_assignee_are_saved_by_name(self):
        billing = Category.objects.create(name="Billing")
        self.client.patch(
            self.url, {"category": billing.id, "assigned_to": self.karim.id}
        )
        category_change = self.ticket.changes.get(field_name="category")
        self.assertEqual(category_change.old_value, "")
        self.assertEqual(category_change.new_value, "Billing")
        assignee_change = self.ticket.changes.get(field_name="assigned_to")
        self.assertEqual(assignee_change.old_value, "")
        self.assertEqual(assignee_change.new_value, "karim")

    def test_failed_history_undoes_the_change(self):
        # If writing the history fails, the ticket must not change either.
        with mock.patch(
            "tickets.views.record_changes", side_effect=RuntimeError("boom")
        ):
            with self.assertRaises(RuntimeError):
                self.client.patch(self.url, {"status": "closed"})
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.OPEN)
        self.assertEqual(TicketChange.objects.count(), 0)


class TicketHistoryReadTests(APITestCase):
    """GET /tickets/{id}/history/: who may see which part of the history.

    setUp writes four changes straight into the database, oldest first:
    status and priority and assignee by karim, and a category set by the AI
    (changed_by empty).
    """

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        self.jamal = User.objects.create_user(username="jamal", password="pass12345")
        self.karim = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.ticket = Ticket.objects.create(
            title="Rahim ticket", description="rahim er problem", created_by=self.rahim
        )
        self.url = f"/api/v1/tickets/{self.ticket.id}/history/"
        for field_name, old, new, by in [
            ("status", "open", "in_progress", self.karim),
            ("priority", "medium", "urgent", self.karim),
            ("assigned_to", "", "karim", self.karim),
            ("category", "", "Billing", None),
        ]:
            TicketChange.objects.create(
                ticket=self.ticket,
                field_name=field_name,
                old_value=old,
                new_value=new,
                changed_by=by,
            )

    def test_anonymous_cannot_view_history(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 401)

    def test_customer_sees_only_status_changes(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        fields = [row["field_name"] for row in response.data]
        self.assertEqual(fields, ["status"])

    def test_staff_sees_all_changes_oldest_first(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        fields = [row["field_name"] for row in response.data]
        self.assertEqual(fields, ["status", "priority", "assigned_to", "category"])

    def test_other_customer_cannot_view_history(self):
        # 404, not 403: jamal should not even learn that the ticket exists.
        self.client.force_authenticate(user=self.jamal)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 404)

    def test_change_made_by_the_ai_has_no_username(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.get(self.url)
        by_field = {row["field_name"]: row for row in response.data}
        self.assertEqual(by_field["status"]["changed_by_username"], "karim")
        self.assertIsNone(by_field["category"]["changed_by_username"])

    def test_history_cannot_be_written_through_the_api(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.post(self.url, {"field_name": "status"})
        self.assertEqual(response.status_code, 405)

    def test_update_then_read_shows_the_change(self):
        # The whole path: an agent updates, the customer reads it back.
        fresh = Ticket.objects.create(
            title="Second", description="aro ekta", created_by=self.rahim
        )
        self.client.force_authenticate(user=self.karim)
        self.client.patch(f"/api/v1/tickets/{fresh.id}/", {"status": "resolved"})
        self.client.force_authenticate(user=self.rahim)
        response = self.client.get(f"/api/v1/tickets/{fresh.id}/history/")
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["old_value"], "open")
        self.assertEqual(response.data[0]["new_value"], "resolved")
        self.assertEqual(response.data[0]["changed_by_username"], "karim")


class TriageHistoryTests(APITestCase):
    """The AI's triage on a new ticket is written to its history too.

    changed_by is empty on these rows: the AI made the change, not a person.
    """

    VALID_ANSWER = (
        '{"category": "Billing", "priority": "high", "summary": "Charged twice."}'
    )

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        self.karim = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        Category.objects.create(name="Billing")

    def create_ticket(self, user, ai):
        """POST a new ticket as user, with ai as the AI client."""
        self.client.force_authenticate(user=user)
        data = {"title": "Double payment", "description": "Charged twice."}
        with mock.patch("tickets.triage.get_ai_client", return_value=ai):
            return self.client.post("/api/v1/tickets/", data)

    def test_ai_changes_are_recorded_without_a_person(self):
        response = self.create_ticket(self.rahim, FakeAIClient(text=self.VALID_ANSWER))
        self.assertEqual(response.status_code, 201, response.data)
        changes = {c.field_name: c for c in TicketChange.objects.all()}
        self.assertEqual(set(changes), {"category", "priority"})
        self.assertEqual(changes["category"].old_value, "")
        self.assertEqual(changes["category"].new_value, "Billing")
        self.assertEqual(changes["priority"].old_value, "medium")
        self.assertEqual(changes["priority"].new_value, "high")
        self.assertIsNone(changes["priority"].changed_by)

    def test_same_priority_from_the_ai_records_only_the_category(self):
        answer = '{"category": "Billing", "priority": "medium", "summary": "S."}'
        self.create_ticket(self.rahim, FakeAIClient(text=answer))
        fields = list(TicketChange.objects.values_list("field_name", flat=True))
        self.assertEqual(fields, ["category"])

    def test_agent_ticket_records_nothing(self):
        # On staff tickets the AI only writes the summary, which has no history.
        self.create_ticket(self.karim, FakeAIClient(text=self.VALID_ANSWER))
        self.assertEqual(TicketChange.objects.count(), 0)

    def test_ai_error_records_nothing(self):
        self.create_ticket(self.rahim, FakeAIClient(error=TimeoutError("slow")))
        self.assertEqual(TicketChange.objects.count(), 0)

    def test_failed_history_keeps_the_ticket_but_not_the_ai_values(self):
        # The ticket is saved before the triage, so it survives (201). The AI's
        # values and their history are undone together.
        with mock.patch(
            "tickets.triage.record_changes", side_effect=RuntimeError("boom")
        ):
            with self.assertLogs("tickets.views", level="ERROR"):
                response = self.create_ticket(
                    self.rahim, FakeAIClient(text=self.VALID_ANSWER)
                )
        self.assertEqual(response.status_code, 201, response.data)
        ticket = Ticket.objects.get(id=response.data["id"])
        self.assertEqual(ticket.priority, Ticket.Priority.MEDIUM)
        self.assertIsNone(ticket.category)
        self.assertEqual(TicketChange.objects.count(), 0)


class TicketReopenTests(APITestCase):
    """POST /tickets/{id}/reopen/: open a resolved ticket again, with a reason."""

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        self.jamal = User.objects.create_user(username="jamal", password="pass12345")
        self.karim = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.ticket = Ticket.objects.create(
            title="Rahim ticket",
            description="rahim er problem",
            created_by=self.rahim,
            assigned_to=self.karim,
            status=Ticket.Status.RESOLVED,
        )
        self.url = f"/api/v1/tickets/{self.ticket.id}/reopen/"
        self.reason = {"reason": "The problem came back today."}

    def assert_nothing_changed(self):
        """The ticket is still resolved, with no new comment or history."""
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.RESOLVED)
        self.assertEqual(Comment.objects.count(), 0)
        self.assertEqual(TicketChange.objects.count(), 0)

    def test_customer_can_reopen_own_resolved_ticket(self):
        self.client.force_authenticate(user=self.rahim)
        response = self.client.post(self.url, self.reason)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], "open")
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.OPEN)
        self.assertEqual(self.ticket.assigned_to, self.karim)  # the agent stays

    def test_reason_becomes_a_public_comment(self):
        self.client.force_authenticate(user=self.rahim)
        self.client.post(self.url, self.reason)
        comment = Comment.objects.get(ticket=self.ticket)
        self.assertEqual(comment.body, "The problem came back today.")
        self.assertEqual(comment.author, self.rahim)
        self.assertFalse(comment.is_internal)

    def test_reopen_is_written_to_the_history(self):
        self.client.force_authenticate(user=self.rahim)
        self.client.post(self.url, self.reason)
        change = TicketChange.objects.get(ticket=self.ticket)
        self.assertEqual(change.field_name, "status")
        self.assertEqual(change.old_value, "resolved")
        self.assertEqual(change.new_value, "open")
        self.assertEqual(change.changed_by, self.rahim)

    def test_staff_can_reopen(self):
        self.client.force_authenticate(user=self.karim)
        response = self.client.post(self.url, self.reason)
        self.assertEqual(response.status_code, 200, response.data)

    def test_other_customer_gets_404(self):
        self.client.force_authenticate(user=self.jamal)
        response = self.client.post(self.url, self.reason)
        self.assertEqual(response.status_code, 404)
        self.assert_nothing_changed()

    def test_anonymous_gets_401(self):
        response = self.client.post(self.url, self.reason)
        self.assertEqual(response.status_code, 401)
        self.assert_nothing_changed()

    def test_only_a_resolved_ticket_can_be_reopened(self):
        self.client.force_authenticate(user=self.rahim)
        for other_status in ["open", "in_progress", "closed"]:
            with self.subTest(status=other_status):
                Ticket.objects.filter(id=self.ticket.id).update(status=other_status)
                response = self.client.post(self.url, self.reason)
                self.assertEqual(response.status_code, 400)
                self.assertIn(other_status, response.data["detail"])
        self.assertEqual(Comment.objects.count(), 0)
        self.assertEqual(TicketChange.objects.count(), 0)

    def test_reason_is_required_and_limited(self):
        self.client.force_authenticate(user=self.rahim)
        for bad in [{}, {"reason": "   "}, {"reason": "x" * 2001}]:
            with self.subTest(data=str(bad)[:30]):
                response = self.client.post(self.url, bad)
                self.assertEqual(response.status_code, 400)
                self.assertIn("reason", response.data)
        self.assert_nothing_changed()

    def test_second_reopen_is_refused(self):
        # Two requests one after the other: the second finds the ticket open.
        self.client.force_authenticate(user=self.rahim)
        self.client.post(self.url, self.reason)
        response = self.client.post(self.url, self.reason)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Comment.objects.count(), 1)
        self.assertEqual(TicketChange.objects.count(), 1)

    def test_failed_history_undoes_everything(self):
        self.client.force_authenticate(user=self.rahim)
        with mock.patch(
            "tickets.views.record_changes", side_effect=RuntimeError("boom")
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(self.url, self.reason)
        self.assert_nothing_changed()


class ReopenWindowTests(APITestCase):
    """8H (W5): a customer can reopen a ticket for 14 days after it was last
    resolved (REOPEN_WINDOW_DAYS). After that: a new ticket. Staff can always.
    """

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        self.karim = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.ticket = Ticket.objects.create(
            title="T", description="D", created_by=self.rahim, status="resolved"
        )
        self.url = f"/api/v1/tickets/{self.ticket.id}/reopen/"
        self.reason = {"reason": "The problem came back."}

    def resolved_days_ago(self, days, old_value="in_progress"):
        """A history line: the ticket was marked resolved `days` days ago."""
        change = TicketChange.objects.create(
            ticket=self.ticket,
            field_name=TicketChange.Field.STATUS,
            old_value=old_value,
            new_value="resolved",
        )
        # created_at is filled in automatically (auto_now_add), so it is
        # moved into the past afterwards, straight in the database.
        when = timezone.now() - timedelta(days=days)
        TicketChange.objects.filter(pk=change.pk).update(created_at=when)

    def reopen_as(self, user):
        self.client.force_authenticate(user)
        return self.client.post(self.url, self.reason)

    def test_customer_can_reopen_within_14_days(self):
        self.resolved_days_ago(13)
        self.assertEqual(self.reopen_as(self.rahim).status_code, 200)

    def test_customer_cannot_reopen_after_14_days(self):
        self.resolved_days_ago(15)
        response = self.reopen_as(self.rahim)
        self.assertEqual(response.status_code, 400)
        self.assertIn("more than 14 days", response.data["detail"])
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.RESOLVED)
        self.assertFalse(Comment.objects.exists())

    def test_staff_can_reopen_after_14_days(self):
        self.resolved_days_ago(15)
        self.assertEqual(self.reopen_as(self.karim).status_code, 200)

    def test_the_last_resolve_counts(self):
        # Resolved a month ago, reopened, then resolved again 2 days ago.
        self.resolved_days_ago(30)
        self.resolved_days_ago(2, old_value="open")
        self.assertEqual(self.reopen_as(self.rahim).status_code, 200)

    def test_without_history_the_last_change_counts(self):
        # Tickets resolved before the history existed (6B) have no line;
        # their last change (updated_at) is the best guess.
        when = timezone.now() - timedelta(days=20)
        Ticket.objects.filter(pk=self.ticket.pk).update(updated_at=when)
        self.assertEqual(self.reopen_as(self.rahim).status_code, 400)


class TicketRetriageTests(APITestCase):
    """POST /tickets/{id}/retriage/: the AI suggests, the agent decides."""

    VALID_ANSWER = (
        '{"category": "Billing", "priority": "high", "summary": "Charged twice."}'
    )

    def setUp(self):
        self.rahim = User.objects.create_user(username="rahim", password="pass12345")
        self.karim = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.billing = Category.objects.create(name="Billing")
        # As if the AI was off when the ticket was created: default values.
        self.ticket = Ticket.objects.create(
            title="Double payment", description="Charged twice.", created_by=self.rahim
        )
        self.url = f"/api/v1/tickets/{self.ticket.id}/retriage/"

    def retriage(self, user, ai):
        """POST as user, with ai as the AI client (None means AI is off)."""
        self.client.force_authenticate(user=user)
        # tickets.views, not tickets.triage: views has its own imported name.
        with mock.patch("tickets.views.get_ai_client", return_value=ai):
            return self.client.post(self.url)

    def test_staff_gets_a_suggestion(self):
        response = self.retriage(self.karim, FakeAIClient(text=self.VALID_ANSWER))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            response.data["suggestion"],
            {
                "category": self.billing.id,
                "category_name": "Billing",
                "priority": "high",
            },
        )
        self.assertEqual(
            response.data["current"],
            {"category": None, "category_name": None, "priority": "medium"},
        )
        self.assertEqual(response.data["ai_summary"], "Charged twice.")

    def test_category_and_priority_are_not_changed(self):
        self.retriage(self.karim, FakeAIClient(text=self.VALID_ANSWER))
        self.ticket.refresh_from_db()
        self.assertIsNone(self.ticket.category)
        self.assertEqual(self.ticket.priority, Ticket.Priority.MEDIUM)
        self.assertEqual(TicketChange.objects.count(), 0)

    def test_summary_is_updated(self):
        self.retriage(self.karim, FakeAIClient(text=self.VALID_ANSWER))
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.ai_summary, "Charged twice.")

    def test_customer_gets_403_and_the_ai_is_not_called(self):
        ai = FakeAIClient(text=self.VALID_ANSWER)
        response = self.retriage(self.rahim, ai)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(ai.calls, [])

    def test_anonymous_gets_401(self):
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 401)

    def test_ai_error_gives_503_and_changes_nothing(self):
        response = self.retriage(self.karim, FakeAIClient(error=TimeoutError("slow")))
        self.assertEqual(response.status_code, 503)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.ai_summary, "")

    def test_ai_off_gives_503(self):
        response = self.retriage(self.karim, None)
        self.assertEqual(response.status_code, 503)

    def test_the_call_is_written_to_ailog(self):
        self.retriage(self.karim, FakeAIClient(text=self.VALID_ANSWER))
        log = AILog.objects.get()
        self.assertEqual(log.purpose, AILog.Purpose.TRIAGE)
        self.assertEqual(log.ticket, self.ticket)
        self.assertEqual(log.status, AILog.Status.SUCCESS)

    def test_no_fitting_category_gives_null(self):
        answer = '{"category": null, "priority": "low", "summary": "Other."}'
        response = self.retriage(self.karim, FakeAIClient(text=answer))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data["suggestion"]["category"])
        self.assertIsNone(response.data["suggestion"]["category_name"])

    def test_suggestion_can_be_used_with_patch(self):
        # The whole path: ask the AI, then the agent PATCHes the suggestion.
        response = self.retriage(self.karim, FakeAIClient(text=self.VALID_ANSWER))
        suggestion = response.data["suggestion"]
        self.client.patch(
            f"/api/v1/tickets/{self.ticket.id}/",
            {"category": suggestion["category"], "priority": suggestion["priority"]},
        )
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.category, self.billing)
        self.assertEqual(self.ticket.priority, Ticket.Priority.HIGH)
        changed_by = set(TicketChange.objects.values_list("changed_by", flat=True))
        self.assertEqual(changed_by, {self.karim.id})  # the agent decided


class StatsBuildTests(APITestCase):
    def setUp(self):
        self.customer = User.objects.create_user(username="rina", password="pass12345")
        self.agent = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.now = timezone.now()

    def make_ticket(self, created_hours_ago=1, **fields):
        ticket = Ticket.objects.create(
            title="T", description="D", created_by=self.customer, **fields
        )
        Ticket.objects.filter(pk=ticket.pk).update(
            created_at=self.now - timedelta(hours=created_hours_ago)
        )
        return ticket

    def add_status_change(self, ticket, old, new, hours_ago):
        change = TicketChange.objects.create(
            ticket=ticket,
            field_name=TicketChange.Field.STATUS,
            old_value=old,
            new_value=new,
            changed_by=self.agent,
        )
        TicketChange.objects.filter(pk=change.pk).update(
            created_at=self.now - timedelta(hours=hours_ago)
        )

    def test_empty_database_gives_zeros_and_every_key(self):
        stats = build_stats(now=self.now)
        self.assertEqual(stats["tickets"]["total"], 0)
        self.assertEqual(
            stats["tickets"]["by_status"],
            {"open": 0, "in_progress": 0, "resolved": 0, "closed": 0},
        )
        self.assertEqual(
            stats["tickets"]["by_priority"],
            {"low": 0, "medium": 0, "high": 0, "urgent": 0},
        )
        self.assertEqual(
            stats["resolution"],
            {
                "resolved": 0,
                "without_history": 0,
                "avg_hours": None,
                "median_hours": None,
                "first_median_hours": None,
                "reopened": 0,
            },
        )
        self.assertEqual(stats["ai_triage"], {"success": 0, "error": 0, "invalid": 0})

    def test_counts_by_status_priority_and_category(self):
        billing = Category.objects.create(name="Billing")
        account = Category.objects.create(name="Account")
        self.make_ticket(priority=Ticket.Priority.HIGH, category=billing)
        self.make_ticket(status=Ticket.Status.IN_PROGRESS)
        self.make_ticket(status=Ticket.Status.CLOSED, priority=Ticket.Priority.URGENT)

        tickets = build_stats(now=self.now)["tickets"]
        self.assertEqual(tickets["total"], 3)
        self.assertEqual(
            tickets["by_status"],
            {"open": 1, "in_progress": 1, "resolved": 0, "closed": 1},
        )
        self.assertEqual(
            tickets["by_priority"],
            {"low": 0, "medium": 1, "high": 1, "urgent": 1},
        )
        self.assertEqual(tickets["uncategorized"], 2)
        self.assertEqual(
            tickets["by_category"],
            [
                {"id": account.id, "name": "Account", "count": 0},
                {"id": billing.id, "name": "Billing", "count": 1},
            ],
        )

    def test_unassigned_counts_only_open_or_in_progress_without_assignee(self):
        self.make_ticket()
        self.make_ticket(status=Ticket.Status.IN_PROGRESS)
        self.make_ticket(assigned_to=self.agent)
        self.make_ticket(status=Ticket.Status.RESOLVED)
        self.assertEqual(build_stats(now=self.now)["tickets"]["unassigned"], 2)

    def test_new_last_7_days_uses_the_given_time(self):
        self.make_ticket(created_hours_ago=24)
        self.make_ticket(created_hours_ago=24 * 8)
        self.assertEqual(build_stats(now=self.now)["tickets"]["new_last_7_days"], 1)

    def test_resolution_time_uses_the_last_resolve(self):
        ticket = self.make_ticket(created_hours_ago=100, status=Ticket.Status.RESOLVED)
        self.add_status_change(ticket, "open", "resolved", hours_ago=98)
        self.add_status_change(ticket, "resolved", "open", hours_ago=90)
        self.add_status_change(ticket, "open", "resolved", hours_ago=50)

        resolution = build_stats(now=self.now)["resolution"]
        self.assertEqual(resolution["resolved"], 1)
        self.assertEqual(resolution["without_history"], 0)
        self.assertEqual(resolution["avg_hours"], 50.0)
        self.assertEqual(resolution["reopened"], 1)

    def test_median_and_time_to_first_resolve(self):
        # 8I (A14, W8). Two quick tickets (2 and 4 hours), and one that was
        # resolved after 2 hours, reopened, and resolved for good after 50.
        quick = self.make_ticket(created_hours_ago=10, status=Ticket.Status.RESOLVED)
        self.add_status_change(quick, "open", "resolved", hours_ago=8)
        slower = self.make_ticket(created_hours_ago=10, status=Ticket.Status.CLOSED)
        self.add_status_change(slower, "open", "closed", hours_ago=6)
        reopened = self.make_ticket(
            created_hours_ago=100, status=Ticket.Status.RESOLVED
        )
        self.add_status_change(reopened, "open", "resolved", hours_ago=98)
        self.add_status_change(reopened, "resolved", "open", hours_ago=90)
        self.add_status_change(reopened, "open", "resolved", hours_ago=50)

        resolution = build_stats(now=self.now)["resolution"]
        # To the last resolve: 2, 4 and 50 hours. The one slow ticket pulls
        # the average up to 18.7; the median (the middle one) stays at 4.
        self.assertEqual(resolution["avg_hours"], 18.7)
        self.assertEqual(resolution["median_hours"], 4.0)
        # To the first resolve: 2, 4 and 2 hours, so the middle one is 2.
        self.assertEqual(resolution["first_median_hours"], 2.0)

    def test_ticket_without_history_is_counted_but_left_out_of_the_average(self):
        ticket = self.make_ticket(created_hours_ago=10, status=Ticket.Status.RESOLVED)
        self.add_status_change(ticket, "open", "resolved", hours_ago=6)
        self.make_ticket(created_hours_ago=1000, status=Ticket.Status.CLOSED)

        resolution = build_stats(now=self.now)["resolution"]
        self.assertEqual(resolution["resolved"], 2)
        self.assertEqual(resolution["without_history"], 1)
        self.assertEqual(resolution["avg_hours"], 4.0)

    def test_ticket_open_again_is_left_out_of_the_average(self):
        ticket = self.make_ticket(created_hours_ago=10)
        self.add_status_change(ticket, "open", "resolved", hours_ago=8)
        self.add_status_change(ticket, "resolved", "open", hours_ago=5)

        resolution = build_stats(now=self.now)["resolution"]
        self.assertEqual(resolution["resolved"], 0)
        self.assertIsNone(resolution["avg_hours"])
        self.assertEqual(resolution["reopened"], 1)

    def test_reopened_counts_each_ticket_once(self):
        twice = self.make_ticket(created_hours_ago=50)
        self.add_status_change(twice, "open", "resolved", hours_ago=40)
        self.add_status_change(twice, "resolved", "open", hours_ago=30)
        self.add_status_change(twice, "open", "closed", hours_ago=20)
        self.add_status_change(twice, "closed", "in_progress", hours_ago=10)
        once = self.make_ticket(created_hours_ago=50)
        self.add_status_change(once, "open", "resolved", hours_ago=40)
        self.add_status_change(once, "resolved", "open", hours_ago=30)

        self.assertEqual(build_stats(now=self.now)["resolution"]["reopened"], 2)

    def test_ai_triage_counts_only_triage_calls(self):
        for status in ["success", "success", "error"]:
            AILog.objects.create(purpose=AILog.Purpose.TRIAGE, status=status)
        AILog.objects.create(purpose=AILog.Purpose.ANSWER, status=AILog.Status.SUCCESS)

        self.assertEqual(
            build_stats(now=self.now)["ai_triage"],
            {"success": 2, "error": 1, "invalid": 0},
        )

    def test_deleted_tickets_are_left_out_of_every_ticket_number(self):
        # Deleted tickets are hidden (6G). Counts reached through a category or
        # the history must hide them too, or the numbers stop adding up (T5).
        bug = Category.objects.create(name="Bug")
        self.make_ticket(category=bug)
        gone = self.make_ticket(category=bug)
        self.add_status_change(gone, "open", "resolved", hours_ago=0.5)
        self.add_status_change(gone, "resolved", "open", hours_ago=0.2)
        Ticket.objects.filter(pk=gone.pk).update(deleted_at=self.now)

        stats = build_stats(now=self.now)
        self.assertEqual(stats["tickets"]["total"], 1)
        self.assertEqual(
            stats["tickets"]["by_category"],
            [{"id": bug.id, "name": "Bug", "count": 1}],
        )
        self.assertEqual(stats["resolution"]["reopened"], 0)


class StatsViewTests(APITestCase):
    url = "/api/v1/stats/"

    def setUp(self):
        self.customer = User.objects.create_user(username="rina", password="pass12345")
        self.agent = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.admin = User.objects.create_user(
            username="farah", password="pass12345", role=User.Role.ADMIN
        )
        Ticket.objects.create(title="T", description="D", created_by=self.customer)

    def test_anonymous_gets_401(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_customer_gets_403(self):
        self.client.force_authenticate(self.customer)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_agent_gets_the_numbers(self):
        self.client.force_authenticate(self.agent)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data), {"tickets", "resolution", "ai_triage"})
        self.assertEqual(response.data["tickets"]["total"], 1)
        self.assertEqual(response.data["tickets"]["by_status"]["open"], 1)
        self.assertIsNone(response.data["resolution"]["avg_hours"])

    def test_admin_gets_the_numbers(self):
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_response_matches_build_stats_exactly(self):
        self.client.force_authenticate(self.agent)
        self.assertEqual(self.client.get(self.url).json(), build_stats())

    def test_stats_cannot_be_posted(self):
        self.client.force_authenticate(self.agent)
        self.assertEqual(self.client.post(self.url).status_code, 405)


class TicketTextHistoryTests(APITestCase):
    def setUp(self):
        self.customer = User.objects.create_user(username="rina", password="pass12345")
        self.agent = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.original = "My invoice INV-12 was charged two times on 20 Nov."
        self.ticket = Ticket.objects.create(
            title="Invoice charged twice",
            description=self.original,
            created_by=self.customer,
        )
        self.url = f"/api/v1/tickets/{self.ticket.id}/"
        self.history_url = f"/api/v1/tickets/{self.ticket.id}/history/"

    def test_title_and_description_keep_the_full_old_and_new_text(self):
        self.client.force_authenticate(self.agent)
        response = self.client.patch(
            self.url,
            {
                "title": "Duplicate charge on INV-12",
                "description": "Customer says INV-12 was charged twice.",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        changes = {change.field_name: change for change in self.ticket.changes.all()}
        self.assertEqual(set(changes), {"title", "description"})
        self.assertEqual(changes["title"].old_value, "Invoice charged twice")
        self.assertEqual(changes["title"].new_value, "Duplicate charge on INV-12")
        self.assertEqual(changes["description"].old_value, self.original)
        self.assertEqual(
            changes["description"].new_value, "Customer says INV-12 was charged twice."
        )
        self.assertEqual(changes["description"].changed_by, self.agent)

    def test_same_text_or_extra_spaces_record_nothing(self):
        self.client.force_authenticate(self.agent)
        self.client.patch(
            self.url,
            {"title": "Invoice charged twice", "description": self.original + "   "},
            format="json",
        )
        self.assertEqual(self.ticket.changes.count(), 0)

    def test_customer_sees_title_and_status_but_not_priority(self):
        self.client.force_authenticate(self.agent)
        self.client.patch(
            self.url,
            {"title": "New title", "status": "in_progress", "priority": "high"},
            format="json",
        )
        staff_rows = self.client.get(self.history_url).data
        self.assertEqual(
            {row["field_name"] for row in staff_rows}, {"title", "status", "priority"}
        )

        self.client.force_authenticate(self.customer)
        customer_rows = self.client.get(self.history_url).data
        self.assertEqual(
            {row["field_name"] for row in customer_rows}, {"title", "status"}
        )

    def test_reopen_adds_only_the_status_row(self):
        Ticket.objects.filter(pk=self.ticket.pk).update(status=Ticket.Status.RESOLVED)
        self.client.force_authenticate(self.customer)
        response = self.client.post(
            f"/api/v1/tickets/{self.ticket.id}/reopen/",
            {"reason": "Still charged twice."},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            list(self.ticket.changes.values_list("field_name", flat=True)), ["status"]
        )


class TicketSoftDeleteTests(APITestCase):
    def setUp(self):
        self.customer = User.objects.create_user(username="rina", password="pass12345")
        self.agent = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.ticket = Ticket.objects.create(
            title="Printer error", description="D", created_by=self.customer
        )
        Comment.objects.create(ticket=self.ticket, author=self.customer, body="Help")
        self.url = f"/api/v1/tickets/{self.ticket.id}/"

    def delete_as_agent(self):
        self.client.force_authenticate(self.agent)
        return self.client.delete(self.url)

    def test_delete_hides_the_ticket_but_keeps_it_and_its_comments(self):
        self.assertEqual(self.delete_as_agent().status_code, 204)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertFalse(Ticket.objects.filter(pk=self.ticket.pk).exists())

        kept = Ticket.all_objects.get(pk=self.ticket.pk)
        self.assertIsNotNone(kept.deleted_at)
        self.assertEqual(kept.deleted_by, self.agent)
        self.assertEqual(Comment.objects.filter(ticket=kept).count(), 1)

    def test_deleting_twice_gives_404_and_keeps_the_first_time(self):
        self.delete_as_agent()
        first_time = Ticket.all_objects.get(pk=self.ticket.pk).deleted_at
        self.assertEqual(self.client.delete(self.url).status_code, 404)
        self.assertEqual(
            Ticket.all_objects.get(pk=self.ticket.pk).deleted_at, first_time
        )

    def test_customer_still_cannot_delete(self):
        self.client.force_authenticate(self.customer)
        self.assertEqual(self.client.delete(self.url).status_code, 403)
        self.assertIsNone(Ticket.all_objects.get(pk=self.ticket.pk).deleted_at)

    def test_deleted_ticket_is_left_out_of_the_list_and_stats(self):
        Ticket.objects.create(title="Other", description="D", created_by=self.customer)
        self.delete_as_agent()

        rows = self.client.get("/api/v1/tickets/").data["results"]
        self.assertEqual([row["title"] for row in rows], ["Other"])
        self.assertEqual(build_stats()["tickets"]["total"], 1)

    def test_comments_history_and_suggested_reply_give_404(self):
        self.delete_as_agent()
        for path in ["comments/", "history/"]:
            self.assertEqual(self.client.get(self.url + path).status_code, 404)
        response = self.client.post(f"{self.url}suggested-reply/")
        self.assertEqual(response.status_code, 404)

    def test_admin_lists_deleted_tickets_and_can_restore_them(self):
        self.delete_as_agent()
        boss = User.objects.create_superuser(username="boss", password="pass12345")
        self.client.force_login(boss)

        listing = self.client.get("/admin/tickets/ticket/?deleted=yes")
        self.assertContains(listing, "Printer error")

        response = self.client.post(
            "/admin/tickets/ticket/",
            {"action": "restore", "_selected_action": [self.ticket.pk]},
        )
        self.assertEqual(response.status_code, 302)
        restored = Ticket.objects.get(pk=self.ticket.pk)
        self.assertIsNone(restored.deleted_at)
        self.assertIsNone(restored.deleted_by)


class AdminHardDeleteTests(APITestCase):
    """8C (A11): the admin panel never removes a ticket, a comment or a history
    row from the database, not even for a superuser. Tickets are deleted only
    by the API's soft delete (6G), and the admin can restore them."""

    def setUp(self):
        customer = User.objects.create_user(username="rina", password="pass12345")
        self.ticket = Ticket.objects.create(
            title="Printer error", description="D", created_by=customer
        )
        self.comment = Comment.objects.create(
            ticket=self.ticket, author=customer, body="Help"
        )
        self.change = TicketChange.objects.create(
            ticket=self.ticket,
            field_name=TicketChange.Field.STATUS,
            old_value="open",
            new_value="in_progress",
        )
        boss = User.objects.create_superuser(username="boss", password="pass12345")
        self.client.force_login(boss)

    def assert_nothing_removed(self):
        self.assertTrue(Ticket.all_objects.filter(pk=self.ticket.pk).exists())
        self.assertTrue(Comment.objects.filter(pk=self.comment.pk).exists())
        self.assertTrue(TicketChange.objects.filter(pk=self.change.pk).exists())

    def test_delete_pages_are_forbidden_even_for_a_superuser(self):
        # "post": "yes" is what the "Yes, I'm sure" button sends.
        for path in [
            f"/admin/tickets/ticket/{self.ticket.pk}/delete/",
            f"/admin/tickets/comment/{self.comment.pk}/delete/",
            f"/admin/tickets/ticketchange/{self.change.pk}/delete/",
        ]:
            with self.subTest(path=path):
                response = self.client.post(path, {"post": "yes"})
                self.assertEqual(response.status_code, 403)
        self.assert_nothing_removed()

    def test_delete_selected_action_is_gone_and_removes_nothing(self):
        listing = self.client.get("/admin/tickets/ticket/")
        self.assertNotContains(listing, 'value="delete_selected"')

        self.client.post(
            "/admin/tickets/ticket/",
            {
                "action": "delete_selected",
                "_selected_action": [self.ticket.pk],
                "post": "yes",
            },
        )
        self.assert_nothing_removed()

    def test_restore_is_still_offered(self):
        listing = self.client.get("/admin/tickets/ticket/")
        self.assertContains(listing, 'value="restore"')


class AdminReadOnlyTests(APITestCase):
    """8D-1 (W4): tickets and comments are only viewed in the admin panel.

    Every change goes through the UI and the API, which write the history.
    The admin wrote none, and could set what the API forbids (for example a
    customer as the assignee, or another creator)."""

    def setUp(self):
        self.customer = User.objects.create_user(username="rina", password="pass12345")
        self.ticket = Ticket.objects.create(
            title="Printer error", description="D", created_by=self.customer
        )
        self.comment = Comment.objects.create(
            ticket=self.ticket, author=self.customer, body="Help"
        )
        boss = User.objects.create_superuser(username="boss", password="pass12345")
        self.client.force_login(boss)

    def test_tickets_and_comments_cannot_be_added(self):
        for path in ["/admin/tickets/ticket/add/", "/admin/tickets/comment/add/"]:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 403)

    def test_a_full_ticket_form_changes_nothing(self):
        # Every field the edit form has, filled in as a browser would send it.
        response = self.client.post(
            f"/admin/tickets/ticket/{self.ticket.pk}/change/",
            {
                "title": "Printer error",
                "description": "D",
                "status": "resolved",
                "priority": "medium",
                "category": "",
                "created_by": self.customer.pk,
                "assigned_to": "",
                "ai_summary": "",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.OPEN)
        self.assertFalse(TicketChange.objects.filter(ticket=self.ticket).exists())

    def test_a_full_comment_form_changes_nothing(self):
        response = self.client.post(
            f"/admin/tickets/comment/{self.comment.pk}/change/",
            {
                "ticket": self.ticket.pk,
                "author": self.customer.pk,
                "body": "Changed by the admin",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.comment.refresh_from_db()
        self.assertEqual(self.comment.body, "Help")

    def test_the_admin_can_still_look_at_them(self):
        for path in [
            "/admin/tickets/ticket/",
            f"/admin/tickets/ticket/{self.ticket.pk}/change/",
            "/admin/tickets/comment/",
            f"/admin/tickets/comment/{self.comment.pk}/change/",
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)


class DeleteHistoryTests(APITestCase):
    """8D-2 (W4): deleting (API) and restoring (admin) are in the history,
    with who did it. Staff see these lines; a customer does not."""

    def setUp(self):
        self.customer = User.objects.create_user(username="rina", password="pass12345")
        self.agent = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.boss = User.objects.create_superuser(username="boss", password="pass12345")
        self.ticket = Ticket.objects.create(
            title="Printer error", description="D", created_by=self.customer
        )
        self.url = f"/api/v1/tickets/{self.ticket.id}/"

    def restore_in_admin(self):
        # The admin runs on a session login, not on JWT (as in 6G's test).
        self.client.force_login(self.boss)
        self.client.post(
            "/admin/tickets/ticket/",
            {"action": "restore", "_selected_action": [self.ticket.pk]},
        )

    def lines(self):
        """The ticket's history as (field, old, new, who), oldest first."""
        rows = TicketChange.objects.filter(ticket=self.ticket)
        return list(
            rows.values_list(
                "field_name", "old_value", "new_value", "changed_by__username"
            )
        )

    def test_deleting_writes_a_history_line(self):
        self.client.force_authenticate(self.agent)
        self.assertEqual(self.client.delete(self.url).status_code, 204)
        self.assertEqual(self.lines(), [("deleted", "", "yes", "karim")])

    def test_restoring_writes_a_history_line(self):
        self.client.force_authenticate(self.agent)
        self.client.delete(self.url)
        self.restore_in_admin()
        self.assertEqual(
            self.lines(),
            [("deleted", "", "yes", "karim"), ("deleted", "yes", "", "boss")],
        )

    def test_restoring_a_ticket_that_is_not_deleted_writes_nothing(self):
        self.restore_in_admin()
        self.assertEqual(self.lines(), [])

    def test_staff_see_the_lines_and_the_customer_does_not(self):
        self.client.force_authenticate(self.agent)
        self.client.delete(self.url)
        self.restore_in_admin()

        history = self.client.get(self.url + "history/").data
        self.assertEqual([row["field_name"] for row in history], ["deleted"] * 2)

        self.client.force_authenticate(self.customer)
        self.assertEqual(self.client.get(self.url + "history/").data, [])


class CategoryDeleteTests(APITestCase):
    """8D-3 (W4): a category that tickets use, deleted ones included, cannot be
    deleted; before, its tickets silently lost their category, with no history.
    An unused category can still be deleted."""

    def setUp(self):
        customer = User.objects.create_user(username="rina", password="pass12345")
        self.used = Category.objects.create(name="Billing")
        self.unused = Category.objects.create(name="Old")
        self.ticket = Ticket.objects.create(
            title="Wrong bill", description="D", created_by=customer, category=self.used
        )
        boss = User.objects.create_superuser(username="boss", password="pass12345")
        self.client.force_login(boss)

    def assert_used_category_kept(self):
        self.assertTrue(Category.objects.filter(pk=self.used.pk).exists())
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.category, self.used)

    def test_the_database_refuses(self):
        with self.assertRaises(ProtectedError):
            self.used.delete()
        self.assert_used_category_kept()

    def test_a_deleted_ticket_also_keeps_its_category(self):
        # A deleted ticket can be restored, so it must come back whole.
        Ticket.all_objects.filter(pk=self.ticket.pk).update(deleted_at=timezone.now())
        with self.assertRaises(ProtectedError):
            self.used.delete()

    def test_the_admin_delete_page_refuses(self):
        self.client.post(
            f"/admin/tickets/category/{self.used.pk}/delete/", {"post": "yes"}
        )
        self.assert_used_category_kept()

    def test_delete_selected_refuses_a_used_category(self):
        self.client.post(
            "/admin/tickets/category/",
            {
                "action": "delete_selected",
                "_selected_action": [self.used.pk],
                "post": "yes",
            },
        )
        self.assert_used_category_kept()

    def test_an_unused_category_can_still_be_deleted(self):
        self.client.post(
            f"/admin/tickets/category/{self.unused.pk}/delete/", {"post": "yes"}
        )
        self.assertFalse(Category.objects.filter(pk=self.unused.pk).exists())


class AccountDeactivationTests(APITestCase):

    def setUp(self):
        self.customer = User.objects.create_user(username="rahim", password="pass12345")
        self.karim = User.objects.create_user(
            username="karim", password="pass12345", role=User.Role.AGENT
        )
        self.sara = User.objects.create_user(
            username="sara", password="pass12345", role=User.Role.AGENT
        )
        self.boss = User.objects.create_superuser(username="boss", password="pass12345")

    def make_ticket(self, status, assigned_to):
        return Ticket.objects.create(
            title="T",
            description="D",
            created_by=self.customer,
            status=status,
            assigned_to=assigned_to,
        )

    def deactivate(self, user):
        user.is_active = False
        user.save(update_fields=["is_active"])

    def admin_save(self, user, changed):
        request = RequestFactory().post("/admin/")
        request.user = self.boss
        request.session = {}
        request._messages = FallbackStorage(request)
        form = mock.Mock(changed_data=changed)
        CustomUserAdmin(User, admin.site).save_model(request, user, form, change=True)

    def test_inactive_user_cannot_log_in(self):
        self.deactivate(self.karim)
        response = self.client.post(
            "/api/v1/auth/login/",
            {"username": "karim", "password": "pass12345"},
            format="json",
        )
        self.assertEqual(response.status_code, 401)

    def test_old_token_stops_working_after_deactivation(self):
        token = RefreshToken.for_user(self.karim).access_token
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(self.client.get("/api/v1/tickets/").status_code, 200)

        self.deactivate(self.karim)
        self.assertEqual(self.client.get("/api/v1/tickets/").status_code, 401)

    def test_cannot_assign_a_ticket_to_an_inactive_agent(self):
        ticket = self.make_ticket(Ticket.Status.OPEN, None)
        self.deactivate(self.karim)
        self.client.force_authenticate(self.sara)
        response = self.client.patch(
            f"/api/v1/tickets/{ticket.id}/",
            {"assigned_to": self.karim.id},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("inactive", str(response.data["assigned_to"]))

    def test_release_frees_only_open_and_in_progress_tickets(self):
        open_ticket = self.make_ticket(Ticket.Status.OPEN, self.karim)
        working = self.make_ticket(Ticket.Status.IN_PROGRESS, self.karim)
        done = self.make_ticket(Ticket.Status.RESOLVED, self.karim)
        saras = self.make_ticket(Ticket.Status.OPEN, self.sara)

        self.assertEqual(release_tickets(self.karim, changed_by=self.boss), 2)
        for ticket in (open_ticket, working):
            ticket.refresh_from_db()
            self.assertIsNone(ticket.assigned_to)
        done.refresh_from_db()
        self.assertEqual(done.assigned_to, self.karim)
        saras.refresh_from_db()
        self.assertEqual(saras.assigned_to, self.sara)

        change = TicketChange.objects.get(ticket=open_ticket)
        self.assertEqual(change.field_name, "assigned_to")
        self.assertEqual(change.old_value, "karim")
        self.assertEqual(change.new_value, "")
        self.assertEqual(change.changed_by, self.boss)

    def test_release_also_frees_a_ticket_in_the_bin(self):
        binned = self.make_ticket(Ticket.Status.OPEN, self.karim)
        Ticket.objects.filter(pk=binned.pk).update(deleted_at=timezone.now())
        self.assertEqual(release_tickets(self.karim, changed_by=self.boss), 1)
        self.assertIsNone(Ticket.all_objects.get(pk=binned.pk).assigned_to)

    def test_unticking_active_in_admin_releases_the_tickets(self):
        ticket = self.make_ticket(Ticket.Status.OPEN, self.karim)
        self.karim.is_active = False
        self.admin_save(self.karim, ["is_active"])
        ticket.refresh_from_db()
        self.assertIsNone(ticket.assigned_to)

    def test_other_admin_edits_and_reactivating_release_nothing(self):
        ticket = self.make_ticket(Ticket.Status.OPEN, self.karim)
        self.karim.email = "karim@new.example.com"
        self.admin_save(self.karim, ["email"])

        self.deactivate(self.karim)
        self.karim.is_active = True
        self.admin_save(self.karim, ["is_active"])

        ticket.refresh_from_db()
        self.assertEqual(ticket.assigned_to, self.karim)

    def test_demoting_an_agent_to_customer_in_admin_releases_the_tickets(self):
        # 8E (A13): a customer cannot see or work on staff tickets.
        ticket = self.make_ticket(Ticket.Status.OPEN, self.karim)
        self.karim.role = User.Role.USER
        self.admin_save(self.karim, ["role"])

        ticket.refresh_from_db()
        self.assertIsNone(ticket.assigned_to)
        change = TicketChange.objects.get(ticket=ticket)
        self.assertEqual(
            (change.field_name, change.old_value, change.changed_by),
            ("assigned_to", "karim", self.boss),
        )

    def test_agent_to_admin_releases_nothing(self):
        # Both are support staff, so the tickets stay with him.
        ticket = self.make_ticket(Ticket.Status.OPEN, self.karim)
        self.karim.role = User.Role.ADMIN
        self.admin_save(self.karim, ["role"])
        ticket.refresh_from_db()
        self.assertEqual(ticket.assigned_to, self.karim)

    def test_demoting_and_deactivating_together_releases_once(self):
        ticket = self.make_ticket(Ticket.Status.OPEN, self.karim)
        self.karim.role = User.Role.USER
        self.karim.is_active = False
        self.admin_save(self.karim, ["is_active", "role"])
        self.assertEqual(TicketChange.objects.filter(ticket=ticket).count(), 1)

    def test_reopen_clears_an_inactive_assignee(self):
        ticket = self.make_ticket(Ticket.Status.RESOLVED, self.karim)
        self.deactivate(self.karim)
        self.client.force_authenticate(self.customer)
        response = self.client.post(
            f"/api/v1/tickets/{ticket.id}/reopen/",
            {"reason": "Broken again."},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["assigned_to"])
        self.assertEqual(
            set(ticket.changes.values_list("field_name", flat=True)),
            {"status", "assigned_to"},
        )

    def test_user_with_tickets_cannot_be_deleted(self):
        self.make_ticket(Ticket.Status.OPEN, None)
        with self.assertRaises(ProtectedError):
            self.customer.delete()

        self.sara.delete()
        self.assertFalse(User.objects.filter(username="sara").exists())
