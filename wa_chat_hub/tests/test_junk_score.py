from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch, MagicMock

import frappe
from wa_chat_hub.ai import lead_scoring
from wa_chat_hub.tests.test_junk_monitor import config
from wa_chat_hub.policy import PolicyBundle


class JunkScoreTests(TestCase):
    def setUp(self):
        self.convo = SimpleNamespace(channel_account="Account")
        self.result = lead_scoring.ScoreResult(85, "Hot", "English", "policy")
        self.bundle = PolicyBundle("Policy", 1, {"lead_scoring_policy": {
            "temperature_bands": [{"minimum": 40, "label": "Warm"}, {"minimum": 0, "label": "Low"}]}})
        self.config = config(junk_status="Not Qualified")
        self.db = MagicMock()
        self.db.get_value.return_value = frappe._dict(status="Not Qualified", creation="2026-12-02")
        for mock in [patch.object(frappe, "db", self.db),
                     patch("wa_chat_hub.ai.junk_settings.config_for_account", return_value=self.config),
                     patch.object(lead_scoring, "get_conversation_policy", return_value=self.bundle)]:
            mock.start(); self.addCleanup(mock.stop)

    def test_configured_status_keeps_score_zero_on_repeated_recalculations(self):
        for incoming_score in (85, 100):
            self.result.lead_score = incoming_score
            lead_scoring._keep_configured_junk_score_zero(self.convo, "Lead", self.result)
            self.assertEqual(self.result.lead_score, 0)
            self.assertEqual(self.result.lead_temperature, "Low")
            self.assertEqual(self.result.lead_lan, "English")
        self.assertTrue(self.db.get_value.call_args.kwargs["for_update"])

    def test_status_changed_away_from_configured_outcome_uses_normal_score(self):
        self.db.get_value.return_value.status = "Fresh"
        lead_scoring._keep_configured_junk_score_zero(self.convo, "Lead", self.result)
        self.assertEqual(self.result.lead_score, 85)
        self.assertEqual(self.result.lead_temperature, "Hot")

    def test_old_leads_are_not_affected(self):
        self.db.get_value.return_value.creation = "2026-11-01"
        lead_scoring._keep_configured_junk_score_zero(self.convo, "Lead", self.result)
        self.assertEqual(self.result.lead_score, 85)

    def test_disabled_or_unconfigured_monitor_does_not_read_lead_or_override_score(self):
        with patch("wa_chat_hub.ai.junk_settings.config_for_account", return_value=None):
            lead_scoring._keep_configured_junk_score_zero(self.convo, "Lead", self.result)
        self.db.get_value.assert_not_called()
        self.assertEqual(self.result.lead_score, 85)

    def test_final_lead_sync_rechecks_status_before_writing_and_shares_zero_result(self):
        with patch.object(lead_scoring, "safe_ai_get_doc", return_value=self.convo), \
             patch.object(lead_scoring, "get_conversation_crm_lead", return_value="Lead"), \
             patch.object(lead_scoring, "safe_ai_exists", return_value=True), \
             patch.object(lead_scoring, "assert_ai_doctype_permission"), \
             patch.object(frappe, "get_meta", return_value=SimpleNamespace(has_field=lambda field: field == "lead_score")):
            lead_scoring.sync_to_linked_lead("Chat", self.result)
        self.assertEqual(self.result.lead_score, 0)
        self.assertEqual(self.db.sql.call_args.args[1], (0, "Lead", 0))
