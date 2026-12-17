frappe.ui.form.on("WA AI Policy Bundle", {
  refresh(frm) {
    frm.set_query("junk_disposition_value", () => ({
      query: "wa_chat_hub.ai.junk_settings.search_dispositions",
      params: { fieldname: frm.doc.junk_disposition_field, status: frm.doc.junk_status },
    }));
    frm.trigger("junk_disposition_options");
  },
  junk_enabled(frm) { frm.trigger("junk_disposition_options"); },
  junk_update_disposition(frm) { frm.trigger("junk_disposition_options"); },
  junk_status(frm) {
    if (frm.doc.junk_disposition_value) frm.set_value("junk_disposition_value", "");
    frm.trigger("junk_disposition_options");
  },
  junk_disposition_field(frm) {
    if (frm.doc.junk_disposition_value) frm.set_value("junk_disposition_value", "");
    frm.trigger("junk_disposition_options");
  },
  async junk_disposition_options(frm) {
    if (!frm.doc.junk_enabled || !frm.doc.junk_update_disposition) return;
    const field = frm.doc.junk_disposition_field, status = frm.doc.junk_status;
    const { message: data } = await frappe.call({
      method: "wa_chat_hub.ai.junk_settings.get_disposition_options",
      args: { fieldname: field, status },
    });
    if (!data || !frm.doc.junk_update_disposition || field !== frm.doc.junk_disposition_field || status !== frm.doc.junk_status) return;
    frm.fields_dict.junk_disposition_field.set_data(data.fields);
    const { message: values } = await frappe.call({
      method: "wa_chat_hub.ai.junk_settings.search_dispositions",
      args: { fieldname: field, status, txt: "" },
    });
    if (frm.doc.junk_update_disposition && field === frm.doc.junk_disposition_field && status === frm.doc.junk_status) {
      frm.fields_dict.junk_disposition_value.df.ignore_validation = 1;
      frm.fields_dict.junk_disposition_value.set_data(values || []);
    }
  },
});
