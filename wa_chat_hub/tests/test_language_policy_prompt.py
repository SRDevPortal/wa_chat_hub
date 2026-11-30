from unittest import TestCase
from unittest.mock import patch

from wa_chat_hub.ai.language import append_multilingual_instructions, detect_customer_language


LANGUAGE_POLICY = {
    "default_language": "auto",
    "script_ratio_threshold": 0.15,
    "script_reply_instruction": "Reply in {language} using the same script as the customer.",
    "prompt_policy": (
        "If the message is Urdu or uses Urdu/Arabic script, understand it but reply in natural Hindi "
        "using Devanagari script only. Never reply in Urdu or Arabic script."
    ),
    "script_ranges": [
        {"code": "ur", "label": "Urdu", "start": "0600", "end": "06FF"},
    ],
}


class TestLanguagePolicyPrompt(TestCase):
    def test_detection_remains_policy_driven_without_python_override(self):
        result = detect_customer_language(
            "جی ہاں، ڈاکٹر سے بات کرنی ہے",
            policy=LANGUAGE_POLICY,
        )

        self.assertEqual(result["code"], "ur")
        self.assertEqual(result["label"], "Urdu")

    @patch("wa_chat_hub.ai.language._language_policy", return_value=LANGUAGE_POLICY)
    def test_configured_urdu_to_hindi_rule_reaches_reply_prompt(self, _language_policy):
        prompt = append_multilingual_instructions(
            "BASE SYSTEM PROMPT",
            "جی ہاں، ڈاکٹر سے بات کرنی ہے",
            channel_account="ACCOUNT-1",
        )

        self.assertIn("BASE SYSTEM PROMPT", prompt)
        self.assertIn("reply in natural Hindi", prompt)
        self.assertIn("Never reply in Urdu", prompt)


class TestLanguagePolicyPrecedence(TestCase):
    @patch("wa_chat_hub.ai.language.resolve_language_from_history")
    @patch("wa_chat_hub.ai.language._language_policy")
    def test_custom_policy_excludes_bundle_and_detector_for_all_inputs(self, bundle, detect):
        custom = "Keep the established language. Hindi means Devanagari. Never reply in Urdu."
        for text in ("Hello", "OK", "doctor", "please", "Please reply in Hindi",
                     "\u0645\u062c\u06be\u06d2 \u0645\u062f\u062f \u0686\u0627\u06c1\u06cc\u06d2",
                     "[Video message received]"):
            with self.subTest(text=text):
                result = append_multilingual_instructions(
                    "Active saved prompt", text, custom_policy=custom,
                    history=[{"direction": "Inbound", "body": "Please use Hindi"}],
                    channel_account="ACCOUNT-1",
                )
                self.assertEqual(result, "Active saved prompt\n\n" + custom)
        bundle.assert_not_called()
        detect.assert_not_called()

    @patch("wa_chat_hub.ai.language.resolve_language_from_history")
    @patch("wa_chat_hub.ai.language._language_policy", return_value=LANGUAGE_POLICY)
    def test_bundle_text_is_conditional_and_excludes_conflicting_urdu_hint(self, bundle, detect):
        result = append_multilingual_instructions(
            "Continue in the established language.",
            "\u0645\u062c\u06be\u06d2 \u0645\u062f\u062f \u0686\u0627\u06c1\u06cc\u06d2",
            custom_policy="  ", channel_account="ACCOUNT-1",
        )
        self.assertIn(LANGUAGE_POLICY["prompt_policy"], result)
        self.assertIn("only when the active agent/channel system instructions", result)
        self.assertIn("do not already define a language policy", result)
        self.assertNotIn("Reply in Urdu using the same script", result)
        bundle.assert_called_once_with("ACCOUNT-1")
        detect.assert_not_called()

    @patch("wa_chat_hub.ai.language._language_policy", return_value={
        "ascii_ratio_threshold": 0.6,
        "ascii_reply_instruction": "Reply in English.",
    })
    def test_detector_remains_conditional_fallback_when_no_policy_text_exists(self, bundle):
        result = append_multilingual_instructions("Help the customer.", "Hello")
        self.assertIn("FALLBACK LANGUAGE POLICY:", result)
        self.assertIn("Reply in English.", result)
        self.assertIn("this fallback must not override them", result)

    @patch("wa_chat_hub.ai.language._language_policy", return_value={})
    def test_no_language_configuration_preserves_prompt_exactly(self, bundle):
        prompt = "  Active instructions\n"
        self.assertEqual(append_multilingual_instructions(prompt, "Hello"), prompt)
