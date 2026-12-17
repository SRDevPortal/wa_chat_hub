import json
from datetime import datetime
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe
from wa_chat_hub.ai import junk_monitor as monitor
from wa_chat_hub.ai import junk_settings as settings


def config(**values):
    defaults = dict(name="Policy", is_active=1, junk_enabled=1, junk_revision="r1",
        junk_enabled_since="2026-12-01 00:00:00", junk_rules="Configured business rule",
        junk_examples="", junk_exclusions="", junk_status="Unqualified Leads",
        junk_disposition_field="custom_disposition", junk_disposition_value="Spam",
        junk_update_disposition=1, junk_history_limit=10, junk_min_messages=2,
        junk_confidence=0.9, junk_delay_seconds=0, junk_timeout_seconds=5,
        junk_retry_limit=0, junk_notice_no_expiry=0, junk_notice_hours=24)
    return frappe._dict({**defaults, **values})


class TestDecision(TestCase):
    def setUp(self):
        providers = patch.object(monitor, "get_active_llm_provider_rows", return_value=[frappe._dict(name="Provider")])
        self.providers = providers.start(); self.addCleanup(providers.stop)

    def test_only_confident_boolean_junk_is_accepted(self):
        self.assertTrue(monitor.parse_decision('{"is_junk":true,"confidence":0.95}', 0.9))
        for data in [None, [], True, {}, {"is_junk": "true", "confidence": 1},
            {"is_junk": True, "confidence": True}, {"is_junk": True, "confidence": "1"},
            {"is_junk": False, "confidence": 1}, {"is_junk": True, "confidence": 0.89},
            {"is_junk": True, "confidence": 1.1}, {"is_junk": True, "confidence": float("nan")},
            {"is_junk": True, "confidence": float("inf")}, {"is_junk": True}]:
            with self.subTest(data=data):
                self.assertFalse(monitor.parse_decision(json.dumps(data), 0.9))
        self.assertFalse(monitor.parse_decision("not JSON", 0.9))

    def test_model_cannot_select_business_fields(self):
        self.assertTrue(monitor.parse_decision('{"is_junk":true,"confidence":1,"status":"Won"}', .9))
        # apply_result uses administrator settings, never these model fields.

    def test_new_leads_only(self):
        for created, expected in [("2026-11-30 23:59:59", False), ("2026-12-01 00:00:00", True),
            ("2026-12-02 01:00:00", True)]:
            self.assertEqual(monitor.eligible(frappe._dict(creation=created), config()), expected)
        self.assertFalse(monitor.eligible(None, config()))
        self.assertFalse(monitor.eligible(frappe._dict(creation="2026-12-02"), config(junk_enabled_since=None)))

    @patch.object(monitor, "frappe")
    def test_recent_history_is_bounded_chronological_and_role_aware(self, fw):
        fw.get_all.return_value = [frappe._dict(name="3", direction="Inbound", sender_type="Contact", body="newest", scoring_media_text=""),
            frappe._dict(name="2", direction="Outbound", sender_type="AI", body="reply", scoring_media_text=""),
            frappe._dict(name="1", direction="Inbound", sender_type="Contact", body="older", scoring_media_text="")]
        result = monitor.bounded_history("Chat", config())
        self.assertEqual([r["text"] for r in result], ["older", "reply", "newest"])
        self.assertEqual([r["speaker"] for r in result], ["customer", "agent", "customer"])
        self.assertEqual(fw.get_all.call_args.kwargs["limit_page_length"], 10)
        self.assertEqual(sum(len(r["text"]) for r in result), 16)

    @patch.object(monitor, "frappe")
    @patch.object(monitor, "enabled_bundles", return_value=[])
    def test_disabled_hook_has_no_queue_or_history_work(self, enabled, fw):
        fw.flags = SimpleNamespace(in_migrate=False, in_install=False)
        monitor.on_message_insert(frappe._dict(direction="Inbound", conversation="Chat"))
        fw.db.after_commit.add.assert_not_called()
        fw.enqueue.assert_not_called()
        fw.get_all.assert_not_called()

    @patch.object(monitor, "frappe")
    @patch.object(monitor, "enabled_bundles")
    def test_outbound_and_migration_never_schedule(self, enabled, fw):
        fw.flags = SimpleNamespace(in_migrate=False, in_install=False)
        monitor.on_message_insert(frappe._dict(direction="Outbound"))
        fw.flags.in_migrate = True
        monitor.on_message_insert(frappe._dict(direction="Inbound"))
        enabled.assert_not_called()

    @patch.object(monitor, "frappe")
    @patch.object(monitor, "enabled_bundles", return_value=["Policy"])
    @patch.object(monitor, "config_for_account", return_value=config())
    @patch.object(monitor, "_conversation", return_value=frappe._dict(channel_account="Account", linked_crm_lead="Lead"))
    def test_old_lead_never_queues(self, conversation, policy, enabled, fw):
        fw.db.get_value.return_value = frappe._dict(name="Lead", creation="2026-11-01")
        monitor.schedule("Chat")
        fw.enqueue.assert_not_called()
        fw.get_all.assert_not_called()

    @patch.object(monitor, "frappe")
    @patch.object(monitor, "enabled_bundles", return_value=["Policy"])
    @patch.object(monitor, "config_for_account", return_value=config())
    @patch.object(monitor, "_conversation", return_value=frappe._dict(channel_account="Account", linked_crm_lead="Lead"))
    @patch.object(monitor, "_latest_message", return_value="Message")
    def test_pending_reservation_collapses_bursts(self, latest, conversation, policy, enabled, fw):
        fw.db.get_value.return_value = frappe._dict(name="Lead", creation="2026-12-02")
        fw.cache().get_value.return_value = None
        fw.cache().set.return_value = False
        monitor.schedule("Chat")
        fw.enqueue.assert_not_called()
        self.assertTrue(fw.cache().set.call_args.kwargs["nx"])

    @patch.object(monitor, "frappe")
    @patch.object(monitor, "enabled_bundles", return_value=["Policy"])
    @patch.object(monitor, "config_for_account", return_value=config())
    @patch.object(monitor, "_conversation", return_value=frappe._dict(channel_account="Account", linked_crm_lead="Lead"))
    def test_already_marked_junk_lead_does_not_enqueue_or_read_messages(self, conversation, policy, enabled, fw):
        fw.db.get_value.return_value = frappe._dict(name="Lead", creation="2026-12-02", status="Unqualified Leads", custom_disposition="Spam")
        monitor.schedule("Chat")
        fw.enqueue.assert_not_called()
        fw.get_all.assert_not_called()

    @patch.object(monitor, "frappe")
    @patch.object(monitor, "requests")
    @patch.object(monitor, "provider_endpoint", return_value="https://provider.invalid/v1")
    def test_provider_request_uses_configured_limits_and_no_tools(self, endpoint, requests, fw):
        provider = SimpleNamespace(is_active=1, provider_type="OpenAI", model_name="model", get_password=lambda *a, **k: "secret")
        fw.get_doc.return_value = provider
        requests.post.return_value.json.return_value = {"choices": [{"message": {"content": '{"is_junk":true,"confidence":0.99}'}}]}
        self.assertTrue(monitor.classify(config(), "Account", [{"speaker": "customer", "text": "evidence"}]))
        args = requests.post.call_args.kwargs
        self.assertEqual(args["timeout"], 5)
        self.assertNotIn("tools", args["json"])
        self.assertIn("Configured business rule", args["json"]["messages"][0]["content"])

    @patch.object(monitor, "get_character_limits", return_value=SimpleNamespace(system=5000, message=1200, total=6000))
    @patch.object(monitor, "frappe")
    @patch.object(monitor.requests, "post")
    @patch.object(monitor, "provider_endpoint", return_value="https://provider.invalid/v1")
    def test_provider_per_message_budget_is_not_applied_to_entire_batch(self, endpoint, post, fw, limits):
        fw.get_doc.return_value = SimpleNamespace(is_active=1, provider_type="OpenAI", model_name="model", get_password=lambda *a, **k: "secret")
        post.return_value.json.return_value = {"choices": [{"message": {"content": '{"is_junk":true,"confidence":0.99}'}}]}
        history = [{"speaker": "customer", "text": "a" * 700}, {"speaker": "agent", "text": "b" * 700}]
        self.assertTrue(monitor.classify(config(), "Account", history))
        messages = post.call_args.kwargs["json"]["messages"]
        self.assertEqual([json.loads(row["content"]) for row in messages[1:]], history)
        post.reset_mock()
        self.assertFalse(monitor.classify(config(), "Account", [{"speaker": "customer", "text": "a" * 1200}]))
        post.assert_not_called()
        limits.return_value = SimpleNamespace(system=5000, message=1200, total=1000)
        self.assertFalse(monitor.classify(config(), "Account", history))
        post.assert_not_called()

    @patch.object(monitor, "frappe")
    @patch.object(monitor.requests, "post")
    @patch.object(monitor, "provider_endpoint", return_value="https://provider.invalid/v1")
    def test_timeout_retries_are_bounded_and_never_classify_junk(self, endpoint, post, fw):
        fw.get_doc.return_value = SimpleNamespace(is_active=1, provider_type="OpenAI", model_name="model", get_password=lambda *a, **k: "secret")
        post.side_effect = monitor.requests.Timeout()
        self.assertFalse(monitor.classify(config(junk_retry_limit=2), "Account", []))
        self.assertEqual(post.call_count, 3)


class TestAtomicApplication(TestCase):
    def setUp(self):
        self.patch = patch.object(monitor, "frappe")
        self.fw = self.patch.start(); self.addCleanup(self.patch.stop)
        self.fw._.side_effect = lambda text: text
        permission = patch("wa_chat_hub.security.has_ai_doctype_permission", return_value=True)
        self.ai_permission = permission.start(); self.addCleanup(permission.stop)
        write_score = patch("wa_chat_hub.security.safe_ai_set_value", side_effect=self.fw.db.set_value)
        write_score.start(); self.addCleanup(write_score.stop)
        self.config = config()
        self.original = SimpleNamespace(name="Lead", modified="2026-12-02 12:00:00")
        self.lead = MagicMock()
        self.lead.name = "Lead"; self.lead.creation = "2026-12-02"; self.lead.modified = self.original.modified
        self.lead.status = "New"
        self.lead.meta.has_field.return_value = False
        self.values = {"status": "New", "custom_disposition": ""}
        self.lead.get.side_effect = self.values.get
        self.lead.update.side_effect = self.values.update
        def saved(**kwargs):
            self.lead.status = self.values["status"]
        self.lead.save.side_effect = saved
        self.fw.get_doc.side_effect = [self.config, self.lead]
        self.fw.db.get_value.return_value = "Policy"
        self.conv = patch.object(monitor, "_conversation", return_value=frappe._dict(channel_account="Account", linked_crm_lead="Lead"))
        self.conv.start();self.addCleanup(self.conv.stop)
        self.latest = patch.object(monitor, "_latest_message", return_value="Message")
        self.latest.start();self.addCleanup(self.latest.stop)
        self.targets = patch.object(monitor, "validate_targets")
        self.targets.start();self.addCleanup(self.targets.stop)

    def apply(self):
        return monitor.apply_result("Chat", self.config, self.original, "Message")

    def test_untimed_notice_has_no_redis_or_browser_deadline(self):
        self.config.update(junk_notice_no_expiry=1, junk_notice_hours=None)
        self.assertTrue(self.apply())
        self.fw.db.after_commit.add.call_args.args[0]()
        write = self.fw.cache().set_value.call_args
        self.assertIsNone(write.kwargs["expires_in_sec"])
        self.assertIsNone(write.args[1]["expires_at"])

    @patch.object(monitor.time, "time", return_value=100)
    def test_timed_notice_uses_saved_hours_for_redis_and_browser(self, clock):
        self.config.junk_notice_hours = 12
        self.assertTrue(self.apply())
        self.fw.db.after_commit.add.call_args.args[0]()
        write = self.fw.cache().set_value.call_args
        self.assertEqual(write.kwargs["expires_in_sec"], 43200)
        self.assertEqual(write.args[1]["expires_at"], 43300)

    def test_only_configured_status_and_disposition_are_saved_together(self):
        self.assertTrue(self.apply())
        self.lead.update.assert_called_once_with({"status": "Unqualified Leads", "custom_disposition": "Spam"})
        self.lead.save.assert_called_once_with(ignore_permissions=True)
        self.lead.check_permission.assert_not_called()
        self.fw.db.after_commit.add.assert_called_once()
        self.fw.db.set_value.assert_called_once_with("Chat Conversation", "Chat", "lead_score", 0, update_modified=False)

    def test_junk_save_sets_existing_lead_and_conversation_scores_to_zero(self):
        self.lead.meta.has_field.return_value = True
        self.values["lead_score"] = 70
        self.assertTrue(self.apply())
        self.lead.update.assert_called_once_with({"status": "Unqualified Leads", "custom_disposition": "Spam", "lead_score": 0})
        self.assertEqual(self.values["lead_score"], 0)
        self.fw.db.set_value.assert_called_once_with("Chat Conversation", "Chat", "lead_score", 0, update_modified=False)

    def test_score_is_not_written_when_normal_lead_save_fails(self):
        self.lead.meta.has_field.return_value = True
        self.lead.save.side_effect = frappe.ValidationError("Existing validation")
        with self.assertRaises(frappe.ValidationError): self.apply()
        self.fw.db.set_value.assert_not_called()

    def test_authorized_ai_save_does_not_require_human_lead_ownership(self):
        self.lead.check_permission.side_effect = frappe.PermissionError
        self.assertTrue(self.apply())
        self.lead.save.assert_called_once_with(ignore_permissions=True)
        self.lead.check_permission.assert_not_called()

    def test_revoked_ai_read_or_write_permission_prevents_changes(self):
        for denied in ("read", "write"):
            with self.subTest(denied=denied):
                self.ai_permission.side_effect = lambda dt, action: action != denied
                self.assertFalse(self.apply())
                self.lead.update.assert_not_called()
                self.lead.save.assert_not_called()
                self.fw.db.after_commit.add.assert_not_called()

    def test_disabled_while_ai_was_running_is_ignored(self):
        self.fw.get_doc.side_effect = [config(junk_enabled=0)]
        self.assertFalse(self.apply());self.lead.save.assert_not_called()

    def test_changed_configuration_is_ignored(self):
        self.fw.get_doc.side_effect = [config(junk_revision="r2")]
        self.assertFalse(self.apply());self.lead.save.assert_not_called()

    def test_manual_edit_during_classification_is_not_overwritten(self):
        self.lead.modified = "2026-12-02 12:01:00"
        self.assertFalse(self.apply());self.lead.save.assert_not_called()

    def test_new_message_invalidates_old_result(self):
        with patch.object(monitor, "_latest_message", return_value="New Message"):
            self.assertFalse(self.apply())
        self.lead.save.assert_not_called()

    def test_relinked_conversation_is_not_applied(self):
        with patch.object(monitor, "_conversation", return_value=frappe._dict(linked_crm_lead="Other Lead")):
            self.assertFalse(self.apply())
        self.lead.save.assert_not_called()

    def test_validation_failure_never_publishes_success(self):
        self.lead.save.side_effect = frappe.ValidationError("Existing validation")
        with self.assertRaises(frappe.ValidationError):self.apply()
        callback = self.fw.db.after_commit.add.call_args.args[0]
        callback()
        self.fw.publish_realtime.assert_not_called()
        self.fw.cache.assert_not_called()

    def test_same_values_do_not_write_again(self):
        self.lead.get.side_effect = lambda k: {"status": "Unqualified Leads", "custom_disposition": "Spam"}.get(k)
        self.assertFalse(self.apply());self.lead.save.assert_not_called()


class TestSettingsLifecycle(TestCase):
    def setUp(self):
        clock = patch.object(settings, "now_datetime", return_value=datetime(2026, 12, 17))
        clock.start(); self.addCleanup(clock.stop)

    def document(self, previous=None, **kwargs):
        doc = config(**kwargs)
        doc.get_doc_before_save = lambda: previous
        doc.set = lambda k, v: doc.__setitem__(k, v)
        doc.meta = SimpleNamespace(get_label=lambda k: k)
        return doc

    @patch.object(settings, "frappe")
    @patch.object(settings, "validate_targets")
    def test_enable_is_automatic_and_setting_edits_do_not_reenroll_old_leads(self, targets, fw):
        fw.get_doc.return_value = SimpleNamespace(is_active=1, provider_type="OpenAI", model_name="model")
        fw.throw.side_effect = frappe.ValidationError
        old = self.document(junk_enabled=0, junk_enabled_since=None)
        doc = self.document(previous=old)
        settings.validate_settings(doc)
        self.assertIsNotNone(doc.junk_enabled_since)
        self.assertNotEqual(doc.junk_revision, old.junk_revision)
        changed = self.document(previous=doc, junk_rules="Changed", junk_enabled_since="1900-01-01")
        settings.validate_settings(changed)
        self.assertEqual(changed.junk_enabled_since, doc.junk_enabled_since)
        self.assertNotEqual(changed.junk_revision, doc.junk_revision)

    @patch.object(settings, "frappe")
    def test_disabled_settings_do_not_require_crm_schema_or_provider(self, fw):
        doc = self.document(junk_enabled=0)
        settings.validate_settings(doc)
        self.assertIsNone(doc.junk_enabled_since)
        fw.get_doc.assert_not_called()

    @patch.object(settings, "frappe")
    def test_invalid_limits_block_enable(self, fw):
        fw.throw.side_effect = frappe.ValidationError
        for values in [dict(junk_history_limit=0), dict(junk_history_limit=101), dict(junk_min_messages=11),
            dict(junk_retry_limit=3), dict(junk_confidence=float("nan")), dict(junk_rules="")]:
            with self.subTest(values=values), self.assertRaises(frappe.ValidationError):
                settings.validate_settings(self.document(**values))

    @patch.object(monitor, "frappe")
    def test_notice_never_returns_cached_data_without_read_permission(self, fw):
        fw.cache().get_value.return_value = {"message": "Private notice", "modified": "time"}
        fw.get_doc.return_value.has_permission.return_value = False
        self.assertIsNone(monitor.get_notice.__wrapped__("Lead"))
        fw.get_doc.return_value.has_permission.assert_called_once_with("read")

    @patch.object(settings, "validate_targets")
    def test_hours_required_only_when_timer_is_visible(self, targets):
        doc = self.document(junk_notice_no_expiry=1, junk_notice_hours=0)
        settings.validate_settings(doc)
        doc.junk_notice_no_expiry = 0
        with patch.object(settings.frappe, "throw", side_effect=frappe.ValidationError):
            with self.assertRaises(frappe.ValidationError):
                settings.validate_settings(doc)

    @patch.object(monitor, "frappe")
    def test_notice_is_not_reused_on_a_different_lead_with_the_same_name(self, fw):
        fw.cache().get_value.return_value = {"status": "Junk", "lead_creation": "old"}
        fw.get_doc.return_value.status = "Junk"
        fw.get_doc.return_value.creation = "new"
        self.assertIsNone(monitor.get_notice.__wrapped__("Lead"))

    @patch.object(monitor, "frappe")
    def test_absent_notice_never_reads_the_database(self, fw):
        fw.cache().get_value.return_value = None
        self.assertIsNone(monitor.get_notice.__wrapped__("Lead"))
        fw.get_doc.assert_not_called()

    @patch.object(monitor, "frappe")
    def test_notice_disappears_after_status_changes(self, fw):
        fw.get_doc.return_value.status = "New"
        fw.cache().get_value.return_value = {"status": "Junk"}
        self.assertIsNone(monitor.get_notice.__wrapped__("Lead"))

    @patch.object(monitor, "frappe")
    def test_unrelated_lead_edit_preserves_notice_until_expiry(self, fw):
        fw.get_doc.return_value.status = "Junk"
        fw.get_doc.return_value.modified = "later unrelated edit"
        fw.cache().get_value.return_value = {"status": "Junk", "message": "Saved outcome", "expires_at": 123}
        self.assertEqual(monitor.get_notice.__wrapped__("Lead")["message"], "Saved outcome")
