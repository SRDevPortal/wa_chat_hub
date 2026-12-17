"""Load the app-owned CRM notice without editing CRM or adding form-script records."""
import frappe


def include_crm_notice(request, response):
    if (request.method != "GET" or response.status_code != 200
        or response.mimetype != "text/html" or not (request.path == "/crm" or request.path.startswith("/crm/"))
        or frappe.session.user == "Guest"):
        return
    tag = '<script defer src="/assets/wa_chat_hub/js/junk_lead_notice.js?v=49ac43c9c90b"></script>'
    html = response.get_data(as_text=True)
    if tag not in html and "</body>" in html:
        response.set_data(html.replace("</body>", tag + "</body>"))
