from __future__ import annotations

import json

import frappe
from frappe.model.document import Document

from wa_chat_hub.policy import (
    POLICY_MAX_SERIALIZED_BYTES,
    POLICY_SECTION_FIELDS,
    invalidate_policy_cache,
    parse_policy_object,
)


class WAAIPolicyBundle(Document):
    def validate(self) -> None:
        from wa_chat_hub.ai.junk_settings import validate_settings
        validate_settings(self)
        serialized_size = 0
        for fieldname in POLICY_SECTION_FIELDS:
            value = parse_policy_object(self.get(fieldname), fieldname=fieldname)
            if fieldname == "lead_scoring_policy":
                from wa_chat_hub.ai.scoring_policy import validate_scoring_policy
                try:
                    warnings = validate_scoring_policy(value)
                except ValueError as exc:
                    frappe.throw(str(exc))
                for warning in warnings:
                    frappe.msgprint(warning, title="Lead Scoring Policy", indicator="orange")
            encoded = json.dumps(value, ensure_ascii=False, indent=2)
            serialized_size += len(encoded.encode("utf-8"))
            self.set(fieldname, encoded)
        if serialized_size > POLICY_MAX_SERIALIZED_BYTES:
            frappe.throw(
                f"Combined policy JSON cannot exceed {POLICY_MAX_SERIALIZED_BYTES} bytes."
            )
        self.policy_version = max(1, int(self.policy_version or 1))

    def on_update(self) -> None:
        invalidate_policy_cache(self.name)
        from wa_chat_hub.ai.junk_settings import invalidate
        invalidate()
        frappe.db.after_commit.add(invalidate)

    def on_trash(self) -> None:
        invalidate_policy_cache(self.name)
        from wa_chat_hub.ai.junk_settings import invalidate
        invalidate()
        frappe.db.after_commit.add(invalidate)
