import json, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
import frappe
from wa_chat_hub.ai import junk_settings as settings
from wa_chat_hub.tests.test_junk_monitor import config
from wa_chat_hub.tests import test_junk_monitor as fixtures

schema=json.loads((Path(__file__).parents[1] / 'wa_chat_hub/doctype/wa_ai_policy_bundle/wa_ai_policy_bundle.json').read_text())

class PlanRequirements(unittest.TestCase):
 def test_disposition_update_can_be_switched_off_in_settings(self):
  toggles=[f for f in schema['fields'] if f['fieldtype']=='Check' and 'disposition' in f['fieldname']]
  self.assertTrue(toggles,'Missing the planned Update lead disposition toggle')

 def test_status_only_configuration_does_not_require_a_disposition_field(self):
  cfg=config(junk_update_disposition=0,junk_disposition_field='',junk_disposition_value='')
  with patch.object(settings,'frappe') as fw,patch.object(settings,'disposition_fields',return_value=[]):
   fw.db.exists.return_value=True
   fw.throw.side_effect=frappe.ValidationError
   try:settings.validate_targets(cfg)
   except frappe.ValidationError as exc:self.fail('Status-only configuration rejected: '+str(exc))

 def fixture(self):
  case=fixtures.TestAtomicApplication();case.setUp();self.addCleanup(case.doCleanups);return case

 def test_status_only_mode_preserves_existing_disposition(self):
  case=self.fixture();case.config.junk_update_disposition=0
  self.assertTrue(case.apply())
  self.assertEqual(case.lead.update.call_args.args[0],{'status':'Unqualified Leads'},'Disposition is updated unconditionally')

 def test_notice_contains_actual_applied_status_and_disposition(self):
  case=self.fixture();self.assertTrue(case.apply())
  notice=case.fw.db.after_commit.add.call_args.args[0].args[0]
  self.assertIn(case.config.junk_status,notice['message'],'Notice omits the actual status')
  self.assertIn(case.config.junk_disposition_value,notice['message'],'Notice omits the actual disposition')

 def test_confidence_and_minimum_messages_are_in_advanced_section(self):
  order=schema['field_order'];advanced=order.index('junk_advanced_section')
  self.assertGreater(order.index('junk_min_messages'),advanced,'Minimum messages is in the main section')
  self.assertGreater(order.index('junk_confidence'),advanced,'Confidence is in the main section')

 @patch.object(settings,'enabled_bundles',return_value=['Company A','Company B'])
 @patch.object(settings,'frappe')
 def test_different_channel_bundles_keep_different_outcomes(self,fw,enabled):
  fw._dict=frappe._dict
  fw.get_cached_value.side_effect=lambda dt,name,field: {'channel-a':'Company A','channel-b':'Company B'}[name]
  a=config(name='Company A',junk_status='Unqualified Leads',junk_disposition_value='Irrelevant Enquiry')
  b=config(name='Company B',junk_status='Junk',junk_disposition_value='Spam')
  fw.get_cached_doc.side_effect=lambda dt,name:{'Company A':a,'Company B':b}[name]
  self.assertEqual(settings.config_for_account('channel-a').junk_disposition_value,'Irrelevant Enquiry')
  self.assertEqual(settings.config_for_account('channel-b').junk_status,'Junk')

 @patch.object(settings,'frappe')
 def test_existing_disposition_field_with_different_internal_name_is_supported(self,fw):
  field=SimpleNamespace(fieldname='custom_company_outcome',label='Lead Disposition',fieldtype='Data',read_only=0)
  fw.db.exists.return_value=True;fw.get_meta.return_value.fields=[field]
  self.assertEqual([f.fieldname for f in settings.disposition_fields()],['custom_company_outcome'])

 @patch.object(settings,'frappe')
 def test_removed_status_is_rejected(self,fw):
  fw.db.exists.return_value=False;fw.throw.side_effect=frappe.ValidationError
  with self.assertRaises(frappe.ValidationError):settings.validate_targets(config())

 def test_removed_disposition_option_is_rejected(self):
  field=SimpleNamespace(fieldname='custom_disposition',fieldtype='Link',options='Disposition',length=140)
  with patch.object(settings,'frappe') as fw,patch.object(settings,'disposition_fields',return_value=[field]):
   fw.db.exists.side_effect=[True,False];fw.throw.side_effect=frappe.ValidationError
   with self.assertRaises(frappe.ValidationError):settings.validate_targets(config())

 def test_invalid_select_option_is_rejected(self):
  field=SimpleNamespace(fieldname='custom_disposition',fieldtype='Select',options='Relevant\nAwaiting Reply',length=140)
  with patch.object(settings,'frappe') as fw,patch.object(settings,'disposition_fields',return_value=[field]):
   fw.db.exists.return_value=True;fw.throw.side_effect=frappe.ValidationError
   with self.assertRaises(frappe.ValidationError):settings.validate_targets(config())

 def test_status_disposition_dependency_is_checked(self):
  field=SimpleNamespace(fieldname='custom_disposition',fieldtype='Link',options='Disposition',length=140)
  with patch.object(settings,'frappe') as fw,patch.object(settings,'disposition_fields',return_value=[field]):
   fw.db.exists.return_value=True;fw.throw.side_effect=frappe.ValidationError
   fw.get_meta.return_value.has_field.return_value=False
   fw.get_meta.return_value.fields=[SimpleNamespace(fieldtype='Link',options='CRM Lead Status',fieldname='status')]
   fw.get_doc.return_value=frappe._dict(status='Different status')
   with self.assertRaises(frappe.ValidationError):settings.validate_targets(config())


class ExactLayoutAndScope(unittest.TestCase):
 def test_only_planned_visible_controls_remain(self):
  expected = {"junk_enabled", "junk_history_limit", "junk_rules", "junk_examples", "junk_exclusions",
   "junk_status", "junk_update_disposition", "junk_disposition_field", "junk_disposition_value",
   "junk_min_messages", "junk_confidence", "junk_delay_seconds", "junk_timeout_seconds", "junk_retry_limit", "junk_notice_no_expiry", "junk_notice_hours"}
  actual = {f['fieldname'] for f in schema['fields'] if f['fieldname'].startswith('junk_') and not f.get('hidden') and f['fieldtype']!='Section Break'}
  self.assertEqual(actual, expected)

 def test_disposition_controls_depend_on_disposition_switch(self):
  for field in schema['fields']:
   if field['fieldname'] in ('junk_disposition_field','junk_disposition_value'):
    self.assertIn('doc.junk_update_disposition',field['depends_on'])

 @patch.object(settings,'frappe')
 def test_field_names_and_labels_need_not_contain_english_disposition(self,fw):
  supported = SimpleNamespace(fieldname='custom_outcome',label='Motif',fieldtype='Select',read_only=0)
  readonly = SimpleNamespace(fieldname='readonly_result',label='Result',fieldtype='Data',read_only=1)
  protected = SimpleNamespace(fieldname='status',label='Status',fieldtype='Link',read_only=0)
  table = SimpleNamespace(fieldname='child_rows',label='Rows',fieldtype='Table',read_only=0)
  fw.db.exists.return_value=True;fw.get_meta.return_value.fields=[supported,readonly,protected,table]
  self.assertEqual([f.fieldname for f in settings.disposition_fields()],['custom_outcome'])

 def test_raw_database_column_is_not_a_supported_disposition_field(self):
  with patch.object(settings,'frappe') as fw,patch.object(settings,'disposition_fields',return_value=[]):
   fw.db.exists.return_value=True;fw.throw.side_effect=frappe.ValidationError
   with self.assertRaises(frappe.ValidationError):settings.validate_targets(config(junk_disposition_field='modified_by'))

 def test_conversation_relink_is_not_a_new_monitor_trigger(self):
  from wa_chat_hub import hooks
  self.assertEqual(hooks.doc_events['Chat Conversation']['on_update'],'wa_chat_hub.lead_ai.on_conversation_update')

 def test_status_only_notice_matches_actual_status_and_omits_disposition(self):
  from wa_chat_hub.ai import junk_monitor as monitor
  with patch.object(monitor,'frappe') as fw:
   fw._.side_effect=lambda text:text
   doc=frappe._dict(status='Unqualified Leads',custom_disposition='Keep this')
   self.assertEqual(monitor.notice_message(doc,config(junk_update_disposition=0)),
    'AI identified this lead as junk. Status changed to Unqualified Leads.')

 def test_partial_outcome_restoration_by_save_validation_is_rejected(self):
  case=fixtures.TestAtomicApplication();case.setUp();self.addCleanup(case.doCleanups)
  case.fw.throw.side_effect=frappe.ValidationError
  def restore_disposition(**kwargs):
   case.lead.status=case.values['status'];case.values['custom_disposition']='Old value'
  case.lead.save.side_effect=restore_disposition
  with self.assertRaises(frappe.ValidationError):case.apply()
  callback=case.fw.db.after_commit.add.call_args.args[0]
  callback();case.fw.publish_realtime.assert_not_called()
