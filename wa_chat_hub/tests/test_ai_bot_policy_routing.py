from contextlib import ExitStack
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import frappe

from wa_chat_hub.agent_router import AgentRoute
from wa_chat_hub.ai.configuration import IntentDefinition, IntentRouteDefinition
from wa_chat_hub.ai.intent_classifier import IntentDecision
from wa_chat_hub.api.ai_bot import _route_reference_party_type, process_message
from wa_chat_hub.policy import PolicyBundle
from wa_chat_hub.tests.policy_fixtures import TEST_POLICY


class TestAIBotPolicyRouting(TestCase):
    def _process_report_followup(self, route):
        message = frappe._dict(
            name="MSG-4", conversation="CHAT-1", body="Last three report",
            content_type="Text", media_url="", creation="2026-11-25 11:28:08",
        )
        definition = IntentDefinition(
            name="patient_record_request", label="Patient Record Request",
            description="Stored reports", requires_patient_data=True,
        )
        history = [frappe._dict(name=f"MSG-{i}", content_type="Document") for i in range(1, 4)]
        history.append(message)
        provider = SimpleNamespace(name="Configured provider", provider_type="Custom", model_name="test-only")
        config = SimpleNamespace(
            system_prompt="Saved CRM enquiry instructions", medical_guardrail_policy="",
            escalation_policy="",
        )
        mocks = {
            "frappe": None, "set_service_user_context": None, "set_ai_security_context": None,
            "safe_ai_get_doc": message, "_log_ai_timing": None, "queue_wait_seconds": 0,
            "_conversation_allows_autopilot": True, "_already_replied_to_inbound": False,
            "assert_ai_doctype_permission": None, "resolve_agent_route": route,
            "_load_providers": [provider], "load_active_workflow_state": None,
            "classify_customer_intent": IntentDecision(intent=definition.name, requires_patient_data=True),
            "persist_agent_route": None, "task_log": None,
            "_load_recent_conversation_history": history, "safe_ai_get_value": {},
            "get_effective_prompt_config": config, "get_account_mcp_tool_names": {"configured_account_tool"},
            "get_account_max_tool_calls": 2,
            "is_account_mcp_tools_enabled": True, "_handle_configured_workflow": False,
            "active_workflow_action_tools": set(), "_deliver_or_draft_ai_reply": "draft",
            "_looks_like_recent_attachment_followup": True,
            "_build_recent_attachment_followup_context": "Three uploaded reports",
            "_build_known_conversation_context": "", "search_knowledge_base": [],
            "get_multilingual_policy": {}, "call_provider": "I have received the reports you shared.",
            "localized_blocked_reply": "Obsolete verification reply",
        }
        with ExitStack() as stack:
            patched = {
                name: stack.enter_context(patch("wa_chat_hub.api.ai_bot." + name, return_value=value))
                for name, value in mocks.items()
            }
            stack.enter_context(patch("wa_chat_hub.messaging.windows.evaluate_send_permission", return_value=SimpleNamespace(can_send_free_form=True)))
            stack.enter_context(patch("wa_chat_hub.ai.configuration.load_active_intents", return_value={definition.name: definition}))
            stack.enter_context(patch("wa_chat_hub.ai.configuration.resolve_intent_route", return_value=IntentRouteDefinition(
                name="Configured protected fallback", blocked_reply="Obsolete verification reply",
            )))
            stack.enter_context(patch("wa_chat_hub.patient_names.build_patient_name_context", return_value=""))
            stack.enter_context(patch("wa_chat_hub.api.ai_bot.apply_prompt_priority_to_media_context", side_effect=lambda context, *args: context))
            stack.enter_context(patch("wa_chat_hub.api.ai_bot.append_multilingual_instructions", side_effect=lambda prompt, *args, **kwargs: prompt))
            process_message(message.name, skip_batch_wait=True)
            patched["localized_blocked_reply"].assert_not_called()
            patched["call_provider"].assert_called_once()
            patched["_deliver_or_draft_ai_reply"].assert_called_once()
            self.assertEqual(patched["_deliver_or_draft_ai_reply"].call_args.args[1], "I have received the reports you shared.")
            patched["_build_recent_attachment_followup_context"].assert_called_once()
            call = patched["call_provider"].call_args
            self.assertIn("Last three report", call.kwargs["latest_user_text"])
            self.assertIn("Three uploaded reports", call.kwargs["latest_user_text"])
            self.assertEqual(len(call.args[2]), 3)
            return call

    def test_lead_report_followup_uses_channel_prompt_and_account_tools(self):
        route = AgentRoute(party_type="Lead", identity_status="Matched", policy_bundle=TEST_POLICY)
        call = self._process_report_followup(route)
        self.assertFalse(route.requires_patient_data)
        self.assertEqual(route.routing_reason, "non_patient:channel_default")
        self.assertIn("Saved CRM enquiry instructions", call.args[1])
        self.assertIn("requires_patient_data=0", call.args[1])
        self.assertEqual(call.kwargs["allowed_tool_names"], {"configured_account_tool"})
        self.assertIsNone(call.kwargs["tool_context"]["patient"])
        self.assertIsNone(call.kwargs["tool_context"]["agent_profile"])

    def test_patient_report_followup_uses_saved_care_profile_and_tools(self):
        route = AgentRoute(
            patient="PAT-1", party_type="Patient", identity_status="Matched", policy_bundle=TEST_POLICY,
            agent_profile="Renamed Care Team", agent_type="Patient", system_prompt="Saved care instructions",
            allowed_tool_names={"configured_care_tool"}, max_tool_calls=2,
        )
        call = self._process_report_followup(route)
        self.assertTrue(route.requires_patient_data)
        self.assertIn("Saved care instructions", call.args[1])
        self.assertNotIn("Saved CRM enquiry instructions", call.args[1])
        self.assertIn("requires_patient_data=1", call.args[1])
        self.assertEqual(call.kwargs["allowed_tool_names"], {"configured_care_tool", "configured_account_tool"})
        self.assertEqual(call.kwargs["tool_context"]["patient"], "PAT-1")
        self.assertEqual(call.kwargs["tool_context"]["agent_profile"], "Renamed Care Team")

    def test_patient_party_type_comes_from_assigned_policy(self):
        policy = PolicyBundle(
            name="Custom Policy",
            version=1,
            sections={
                "party_routing_policy": {
                    "party_type_by_reference_doctype": {"Patient": "Care Recipient"}
                }
            },
        )
        route = SimpleNamespace(policy_bundle=policy)

        self.assertEqual(
            _route_reference_party_type(route, "Patient"),
            "Care Recipient",
        )

    def test_missing_policy_has_no_implicit_patient_party_type(self):
        route = SimpleNamespace(policy_bundle=None)

        self.assertEqual(_route_reference_party_type(route, "Patient"), "")
