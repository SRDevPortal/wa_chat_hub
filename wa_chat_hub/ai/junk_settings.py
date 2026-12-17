"""Configuration for opt-in junk monitoring; no lead schema or history records."""
from __future__ import annotations

import math
from uuid import uuid4

import frappe
from frappe.utils import now_datetime

REGISTRY_KEY = "wa_junk:enabled_bundles:v1"
FIELDS = (
    "junk_enabled", "junk_rules", "junk_examples", "junk_exclusions", "junk_status",
    "junk_update_disposition", "junk_disposition_field", "junk_disposition_value",
    "junk_history_limit", "junk_min_messages", "junk_confidence", "junk_delay_seconds",
    "junk_timeout_seconds", "junk_retry_limit", "junk_notice_no_expiry", "junk_notice_hours",
)
# Resource ceilings are safety bounds, not business classification rules.
INTEGER_LIMITS = {
    "junk_history_limit": (1, 100), "junk_min_messages": (1, 100),
    "junk_delay_seconds": (0, 10), "junk_timeout_seconds": (1, 60),
    "junk_retry_limit": (0, 2), "junk_notice_hours": (1, 168),
}


def invalidate():
    frappe.cache().delete_value(REGISTRY_KEY)


def enabled_bundles():
    cached = frappe.cache().get_value(REGISTRY_KEY, expires=True)
    if cached is not None:
        return cached
    if not frappe.get_meta("WA AI Policy Bundle").has_field("junk_enabled"):
        return []
    # Covers code deployment before schema sync without breaking incoming messages.
    if not frappe.db.has_column("WA AI Policy Bundle", "junk_enabled"):
        return []
    names = frappe.get_all("WA AI Policy Bundle", filters={"is_active": 1, "junk_enabled": 1}, pluck="name")
    frappe.cache().set_value(REGISTRY_KEY, names, expires_in_sec=60)
    return names


def config_for_account(account):
    if not account or not enabled_bundles():
        return None
    name = frappe.get_cached_value("Chat Channel Account", account, "ai_policy_bundle")
    if name not in enabled_bundles():
        return None
    doc = frappe.get_cached_doc("WA AI Policy Bundle", name)
    if not doc.get("is_active") or not doc.get("junk_enabled") or not doc.get("junk_enabled_since"):
        return None
    return frappe._dict({"name": doc.name, "is_active": doc.is_active,
        "junk_enabled_since": doc.junk_enabled_since, "junk_revision": doc.junk_revision,
        **{key: doc.get(key) for key in FIELDS}})


def disposition_fields():
    if not frappe.db.exists("DocType", "CRM Lead"):
        return []
    # Only declared, editable scalar CRM Lead DocFields are selectable. Never
    # accept a raw database column, another DocType, or a bookkeeping/status field.
    protected = {"name", "owner", "creation", "modified", "modified_by", "docstatus", "idx", "status"}
    return [f for f in frappe.get_meta("CRM Lead").fields
        if f.fieldtype in ("Data", "Select", "Link") and not f.read_only
        and not getattr(f, "is_virtual", False) and not getattr(f, "hidden", False)
        and f.fieldname not in protected]


def validate_targets(config):
    if not frappe.db.exists("CRM Lead Status", config.get("junk_status")):
        frappe.throw("Choose an existing CRM Lead Status for junk leads.")
    if not config.get("junk_update_disposition"):
        return None
    field = next((f for f in disposition_fields() if f.fieldname == config.get("junk_disposition_field")), None)
    if not field:
        frappe.throw("Choose an existing editable CRM Lead disposition field.")
    value = str(config.get("junk_disposition_value") or "").strip()
    if not value:
        frappe.throw("Choose the disposition to set for junk leads.")
    if field.fieldtype == "Select" and value not in (field.options or "").splitlines():
        frappe.throw("The selected disposition is not an allowed option.")
    if field.fieldtype == "Link":
        if not frappe.db.exists(field.options, value):
            frappe.throw("The selected disposition does not exist.")
        meta = frappe.get_meta(field.options)
        linked = frappe.get_doc(field.options, value)
        if meta.has_field("is_active") and not linked.get("is_active"):
            frappe.throw("The selected disposition is inactive.")
        for f in meta.fields:
            if f.fieldtype == "Link" and f.options == "CRM Lead Status":
                if linked.get(f.fieldname) and linked.get(f.fieldname) != config.get("junk_status"):
                    frappe.throw("The selected disposition belongs to a different lead status.")
    if len(value) > (field.length or 140):
        frappe.throw("The disposition value is too long.")
    return field


def validate_settings(doc):
    previous = doc.get_doc_before_save()
    active = bool(doc.get("junk_enabled") and doc.get("is_active"))
    was_active = bool(previous and previous.get("junk_enabled") and previous.get("is_active"))
    # These are internal settings metadata, never an editable activation-date option.
    doc.junk_enabled_since = ((previous.get("junk_enabled_since") if previous else None)
        if active and was_active else now_datetime() if active else None)
    if active and not doc.junk_enabled_since:
        doc.junk_enabled_since = now_datetime()
    changed = not previous or any(doc.get(k) != previous.get(k) for k in (*FIELDS, "is_active"))
    doc.junk_revision = uuid4().hex if changed else previous.get("junk_revision") or uuid4().hex
    if not doc.get("junk_enabled"):
        return
    if not str(doc.get("junk_rules") or "").strip():
        frappe.throw("Describe when a lead should be considered junk before enabling monitoring.")
    for key, (minimum, maximum) in INTEGER_LIMITS.items():
        if key == "junk_notice_hours" and doc.get("junk_notice_no_expiry"):
            continue
        value = doc.get(key)
        try:
            integer = int(value)
            valid = float(value) == integer and minimum <= integer <= maximum
        except (TypeError, ValueError, OverflowError):
            valid = False
        if not valid:
            frappe.throw(f"{doc.meta.get_label(key)} must be between {minimum} and {maximum}.")
        doc.set(key, integer)
    if doc.junk_min_messages > doc.junk_history_limit:
        frappe.throw("Minimum customer messages cannot exceed recent messages to review.")
    try:
        confidence = float(doc.get("junk_confidence") or 0)
    except (ValueError, TypeError):
        frappe.throw("Minimum confidence must be a number between zero and one.")
    if not math.isfinite(confidence) or not 0 < confidence <= 1:
        frappe.throw("Minimum confidence must be greater than zero and at most one.")
    if sum(len(str(doc.get(k) or "")) for k in ("junk_rules", "junk_examples", "junk_exclusions")) > 20000:
        frappe.throw("Junk rules, examples and exclusions together cannot exceed 20,000 characters.")
    validate_targets(doc)


@frappe.whitelist()
def get_disposition_options(fieldname=None, status=None):
    frappe.only_for(["System Manager", "WA Chat Manager"])
    fields = disposition_fields()
    result = {"fields": [{"value": f.fieldname, "label": f.label} for f in fields]}
    field = next((f for f in fields if f.fieldname == fieldname), None)
    if not field:
        return result
    result.update(fieldtype=field.fieldtype, options=field.options or "", filters={})
    if field.fieldtype == "Link":
        meta = frappe.get_meta(field.options)
        for f in meta.fields:
            if f.fieldtype == "Link" and f.options == "CRM Lead Status" and status:
                result["filters"][f.fieldname] = status
        if meta.has_field("is_active"):
            result["filters"]["is_active"] = 1
    return result


@frappe.whitelist()
def search_dispositions(txt="", fieldname=None, status=None):
    spec = get_disposition_options(fieldname, status)
    if not spec.get("fieldtype"):
        return []
    text = str(txt or "")[:140]
    if spec["fieldtype"] == "Select":
        return [v for v in spec["options"].splitlines() if v and text.lower() in v.lower()][:20]
    if spec["fieldtype"] == "Link":
        filters = dict(spec["filters"])
        if text:
            filters["name"] = ["like", "%" + text + "%"]
        return frappe.get_list(spec["options"], filters=filters, pluck="name", order_by="name", limit_page_length=20)
    return []
