from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch
import frappe
from wa_chat_hub import permissions, identity
from wa_chat_hub.api import chat


class ConversationCandidateTests(TestCase):
    def test_numeric_id_loads_document_before_policy_check(self):
        doc = SimpleNamespace(name=123)
        with patch.object(frappe, "db", MagicMock()) as db, \
             patch.object(frappe, "get_doc", return_value=doc) as load, \
             patch.object(identity, "get_conversation_policy", return_value=None) as policy:
            self.assertEqual(identity.reconcile_conversation_identity(123)["reason"], "identity_policy_missing")
        db.exists.assert_called_once_with("Chat Conversation", "123")
        load.assert_called_once_with("Chat Conversation", "123")
        policy.assert_called_once_with(doc)

    def test_document_input_keeps_existing_policy_path(self):
        doc = SimpleNamespace(name="123")
        with patch.object(frappe, "get_doc") as load, \
             patch.object(identity, "get_conversation_policy", return_value=None) as policy:
            identity.reconcile_conversation_identity(doc)
        load.assert_not_called()
        policy.assert_called_once_with(doc)

    def test_candidate_branches_keep_full_permission_predicate(self):
        condition = "wa_lead.lead_owner = 'agent' AND wa_lead.sr_lead_pipeline = 'P'"
        with patch.object(permissions, "_user", return_value="agent"), \
             patch.object(permissions, "has_unrestricted_chat_access", return_value=False), \
             patch.object(permissions, "crm_lead_permission_condition", return_value=condition), \
             patch.object(frappe, "db", MagicMock()):
            sql = permissions.conversation_access_sql_source()
        self.assertEqual(sql.count(condition), 3)
        self.assertIn(" UNION ", sql)
        for doctype in ("CRM Lead", "Lead"):
            self.assertIn(f"wa_link.linked_reference_doctype = '{doctype}'", sql)
        self.assertIn("wa_access.name = c.name", sql)

    def test_no_permission_and_unrestricted_leave_original_predicate_in_charge(self):
        for unrestricted, condition in ((True, ""), (False, "1=0")):
            with patch.object(permissions, "_user", return_value="agent"), \
                 patch.object(permissions, "has_unrestricted_chat_access", return_value=unrestricted), \
                 patch.object(permissions, "crm_lead_permission_condition", return_value=condition):
                self.assertEqual(permissions.conversation_access_sql_source(), "`tabChat Conversation` c")

    def test_search_filters_authorized_candidates_before_limit(self):
        db = MagicMock()
        db.exists.return_value = False
        db.sql.return_value = ["CHAT-1"]
        with (
            patch.object(frappe, "db", db),
            patch.object(frappe, "get_meta"),
            patch.object(chat, "conversation_access_sql_source", return_value="candidates JOIN conversations c ON candidates.name=c.name"),
            patch.object(chat, "conversation_access_sql_condition", return_value="original_permission"),
            patch.object(chat, "_has_conversation_last_message_time", return_value=True),
        ):
            names = chat._bounded_conversation_search_names("Example", {"status": "Open"}, 10)
        self.assertEqual(names, {"CHAT-1"})
        query, values = db.sql.call_args.args
        inner = query.split("limit %(candidate_limit)s")[0]
        self.assertIn("JOIN conversations c", inner)
        self.assertIn("original_permission", inner)
        self.assertIn("search_filter_0", inner)
        self.assertEqual(values["search_filter_0"], "Open")
        self.assertEqual(values["query"], "%Example%")

    def test_list_retains_original_permission_filter_and_bound_values(self):
        db = MagicMock()
        with patch.object(frappe, "db", db), \
             patch.object(chat, "conversation_access_sql_source", return_value="candidates wa_access JOIN conversations c ON wa_access.name=c.name"), \
             patch.object(chat, "conversation_access_sql_condition", return_value="original_permission"), \
             patch.object(chat, "_has_conversation_last_message_time", return_value=True):
            chat._conversation_sql_rows({"status": "Open"}, 20)
        query, values = db.sql.call_args.args
        self.assertIn("original_permission", query)
        self.assertIn("JOIN conversations c", query)
        self.assertNotIn("'Open'", query)
        self.assertEqual(values["filter_0"], "Open")
        self.assertEqual(values["limit"], 20)
        self.assertLess(query.index("original_permission"), query.index("limit %(limit)s"))
        self.assertLess(query.index("limit %(limit)s"), query.index("inner join `tabChat Conversation`"))
        self.assertEqual(query.count("order by c.`last_message_time` desc, c.`name` desc"), 2)

    def test_mariadb_uses_candidate_ids_before_fetching_conversations(self):
        db = MagicMock(db_type="mariadb")
        with (patch.object(permissions, "_user", return_value="agent"),
              patch.object(permissions, "has_unrestricted_chat_access", return_value=False),
              patch.object(permissions, "crm_lead_permission_condition", return_value="allowed"),
              patch.object(frappe, "db", db)):
            sql = permissions.conversation_access_sql_source()
        self.assertIn("wa_access STRAIGHT_JOIN `tabChat Conversation` c ON wa_access.name = c.name", sql)
        self.assertNotIn("UNION ALL", sql)

    def test_search_stops_only_after_enough_permitted_rows(self):
        rows = [{"linked_crm_lead": key} for key in ["deny", "ok", "deny", "ok", "extra"]]
        with (patch.object(permissions, "_user", return_value="agent"),
              patch.object(permissions, "has_unrestricted_chat_access", return_value=False),
              patch.object(permissions, "can_read_crm_lead", side_effect=[False, True]) as check):
            self.assertEqual(chat._limit_visible_rows(rows, 2), [rows[1], rows[3]])
            self.assertEqual(check.call_count, 2)
        with (patch.object(permissions, "_user", return_value="manager"),
              patch.object(permissions, "has_unrestricted_chat_access", return_value=True)):
            self.assertEqual(chat._limit_visible_rows(rows, 2), rows[:2])

    def test_legacy_schema_and_scoped_filters_stay_inside_page(self):
        db = MagicMock()
        with (patch.object(frappe, "db", db),
              patch.object(chat, "conversation_access_sql_source", return_value="`tabChat Conversation` c"),
              patch.object(chat, "conversation_access_sql_condition", return_value="1=0"),
              patch.object(chat, "_has_conversation_last_message_time", return_value=False)):
            chat._conversation_sql_rows({"linked_reference_doctype": ["in", ["CRM Lead", "Lead"]]}, 9999)
        query, values = db.sql.call_args.args
        page = query.split("limit %(limit)s")[0]
        self.assertIn("1=0", page)
        self.assertIn("c.`linked_reference_doctype` in %(filter_0)s", page)
        self.assertEqual(values["filter_0"], ("CRM Lead", "Lead"))
        self.assertEqual(values["limit"], 500)
        self.assertIn("order by c.`modified` desc", page)
        self.assertNotIn("last_message_time", query)
