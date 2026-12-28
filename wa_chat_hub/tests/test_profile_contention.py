from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe
from redis.exceptions import LockNotOwnedError
from wa_chat_hub import channel_resolver as resolver
from wa_chat_hub.api import ai_bot


class ProfileContentionTests(TestCase):
    def test_concurrent_creator_reuses_committed_profile(self):
        profile = frappe._dict(name="PROFILE", pipeline="Team")
        with (
            patch.object(resolver, "safe_ai_get_value", side_effect=[None, "CONTACT", profile]) as read,
            patch.object(resolver, "safe_ai_set_value") as write,
            patch.object(resolver, "safe_ai_insert") as insert,
        ):
            result = resolver.get_or_create_contact_channel_profile("CONTACT", "ACCOUNT", "Team")
        self.assertEqual(result, "PROFILE")
        self.assertTrue(read.call_args_list[1].kwargs["for_update"])
        self.assertTrue(read.call_args_list[2].kwargs["for_update"])
        write.assert_not_called()
        insert.assert_not_called()

    def test_changed_pipeline_still_syncs(self):
        profile = frappe._dict(name="PROFILE", pipeline="Old")
        with (
            patch.object(resolver, "safe_ai_get_value", return_value=profile),
            patch.object(resolver, "safe_ai_set_value") as write,
        ):
            resolver.get_or_create_contact_channel_profile("CONTACT", "ACCOUNT", "New")
        write.assert_called_once_with("Chat Contact Channel Profile", "PROFILE", "pipeline", "New")

    def test_expired_worker_cannot_deliver_reply(self):
        lease = MagicMock()
        lease.reacquire.side_effect = LockNotOwnedError("expired")
        token = ai_bot._batch_lease.set(lease)
        self.addCleanup(ai_bot._batch_lease.reset, token)
        with (
            patch.object(ai_bot, "_looks_like_recent_duplicate_reply", return_value=False),
            patch.object(ai_bot, "_should_auto_send", return_value=True),
            patch.object(ai_bot, "_deliver_ai_reply") as send,
        ):
            with self.assertRaises(LockNotOwnedError):
                ai_bot._deliver_or_draft_ai_reply("CHAT", "reply", MagicMock())
            send.assert_not_called()
