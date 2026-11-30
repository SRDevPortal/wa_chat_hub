"""Paste this entire file into WA App Update Script > Apply Script.

Runs only through the app update executor, which supplies app_path and frappe.
Does not restart services, migrate the database, or send messages.
"""
import hashlib
import json
import os
from pathlib import Path
import tempfile


PATCHES = {'agent_router.py': {'before_sha256': '8d716754586c3b5669b6768a78be61339b2ce5b7a593489e9ec0558dabb6f218',
                     'after_sha256': 'a8a4971203ed3fe0137a35762a7e3f2bec03c5f798d159d0b737ffeb27d6ef8b',
                     'old': '    route.requires_patient_data = bool(definition and '
                            'definition.requires_patient_data)\n'
                            '    configured = (\n',
                     'new': '    route.requires_patient_data = bool(definition and '
                            'definition.requires_patient_data)\n'
                            '    routing_policy = route.policy_bundle.section("party_routing_policy")\n'
                            '    patient_party_types = {\n'
                            '        value for value in (\n'
                            '            _configured_party_type(route.policy_bundle, "Patient"),\n'
                            '            str(routing_policy.get("ambiguous_patient_party_type") or '
                            '"").strip(),\n'
                            '        ) if value\n'
                            '    }\n'
                            '    if (\n'
                            '        route.requires_patient_data\n'
                            '        and not route.patient\n'
                            '        and route.party_type not in patient_party_types\n'
                            '    ):\n'
                            "        # Intent classification cannot turn a lead's report upload or "
                            'enquiry\n'
                            '        # into a patient identity challenge. Use the normal account '
                            'configuration;\n'
                            '        # patient-record endpoints still enforce their linked-patient '
                            'guards.\n'
                            '        route.requires_patient_data = False\n'
                            '        route.intent_route = None\n'
                            '        route.ai_workflow = None\n'
                            '        route.preferred_mcp_tool = None\n'
                            '        route.blocked_reply = ""\n'
                            '        route.blocked_replies = {}\n'
                            '        _apply_channel_default(route)\n'
                            '        route.routing_reason = "non_patient:channel_default"\n'
                            '        return route\n'
                            '    configured = (\n'},
 'api/ai_bot.py': {'before_sha256': '48feffdd8a5290afb5738c4aea68bfd9783b908bf2f1ba51db2b0d6cc63cbb9e',
                   'after_sha256': '4cb8c393fe50f1411406034a27684ad22551d4d43634620505f22b4520975cdb',
                   'old': '        f"requires_patient_data={1 if intent_decision.requires_patient_data '
                          'else 0}; "\n',
                   'new': '        f"requires_patient_data={1 if route.requires_patient_data else 0}; '
                          '"\n'
                          '        f"party_type={route.party_type}; patient_access_allowed={1 if '
                          'route.patient_access_allowed else 0}; "\n'}}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def normalized(data):
    return data.decode("utf-8").replace("\r\n", "\n")


def atomic_write(path, data, mode):
    fd, temporary = tempfile.mkstemp(prefix=".wa-routing-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def apply_fix():
    root = Path(app_path).resolve()
    backup = Path(frappe.get_site_path("private", "backups", "wa-non-patient-routing-v1"))
    changes = []
    installed = []
    # Check BOTH files before writing either file or creating a backup.
    for relative, patch in PATCHES.items():
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise RuntimeError("Unexpected source path: " + relative)
        original = path.read_bytes()
        text = normalized(original)
        fingerprint = digest(text.encode("utf-8"))
        if fingerprint == patch["after_sha256"]:
            installed.append(relative)
            continue
        if fingerprint != patch["before_sha256"]:
            raise RuntimeError("Source version differs: " + relative + ". Nothing changed; review the server code before applying.")
        if text.count(patch["old"]) != 1:
            raise RuntimeError("Patch anchor is not unique: " + relative)
        updated = text.replace(patch["old"], patch["new"], 1).encode("utf-8")
        if digest(updated) != patch["after_sha256"]:
            raise RuntimeError("Patch output mismatch: " + relative)
        compile(updated, str(path), "exec")
        changes.append((relative, path, original, updated, path.stat().st_mode & 0o777))
    if len(installed) == len(PATCHES):
        return "Fix already present. No files changed. Restart Bench if it has not been restarted since application."
    if installed:
        raise RuntimeError("Only part of this fix is present. Nothing changed; review the server code.")

    manifest_path = backup / "manifest.json"
    manifest = {
        "app_root": str(root),
        "files": {
            relative: {"original_sha256": digest(original), "installed_sha256": digest(updated), "mode": mode}
            for relative, path, original, updated, mode in changes
        },
    }
    if backup.exists():
        if not manifest_path.exists() or json.loads(manifest_path.read_text()) != manifest:
            raise RuntimeError("Existing backup differs or is incomplete. Nothing changed; retain it for review.")
        for relative, path, original, updated, mode in changes:
            if (backup / relative).read_bytes() != original:
                raise RuntimeError("Backup verification failed: " + relative)
    else:
        backup.mkdir(parents=True, mode=0o700)
        for relative, path, original, updated, mode in changes:
            saved = backup / relative
            saved.parent.mkdir(parents=True, exist_ok=True)
            with saved.open("xb") as handle:
                handle.write(original)
        with manifest_path.open("x") as handle:
            json.dump(manifest, handle, indent=2)

    written = []
    try:
        for relative, path, original, updated, mode in changes:
            if path.read_bytes() != original:
                raise RuntimeError("Source changed during application: " + relative)
            atomic_write(path, updated, mode)
            written.append((path, original, mode))
            if path.read_bytes() != updated:
                raise RuntimeError("Write verification failed: " + relative)
    except Exception:
        for path, original, mode in reversed(written):
            atomic_write(path, original, mode)
        raise
    return "Applied both routing files. Backup: " + str(backup) + ". Restart Bench now. No migration, indexes, or backfill were run."


result = apply_fix()
