"""Paste this entire file into WA App Update Script > Revert Script.

Restores the exact backed-up bytes; refuses to overwrite later source changes.
"""
import hashlib
import json
import os
from pathlib import Path
import tempfile


FILES = ("agent_router.py", "api/ai_bot.py")


def digest(data):
    return hashlib.sha256(data).hexdigest()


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


def revert_fix():
    root = Path(app_path).resolve()
    backup = Path(frappe.get_site_path("private", "backups", "wa-non-patient-routing-v1"))
    manifest_path = backup / "manifest.json"
    if not manifest_path.exists():
        raise RuntimeError("No backup manifest found. Nothing changed; do not disable an update installed by another method.")
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("app_root") != str(root) or set(manifest.get("files", {})) != set(FILES):
        raise RuntimeError("Backup belongs to different files or a different app checkout.")
    changes = []
    for relative in FILES:
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise RuntimeError("Unexpected source path: " + relative)
        record = manifest["files"][relative]
        original = (backup / relative).read_bytes()
        if digest(original) != record["original_sha256"]:
            raise RuntimeError("Backup checksum mismatch: " + relative)
        compile(original, str(path), "exec")
        current = path.read_bytes()
        if digest(current) == record["original_sha256"]:
            continue
        if digest(current) != record["installed_sha256"]:
            raise RuntimeError("Source changed after the fix: " + relative + ". Nothing changed; preserve the newer code for review.")
        changes.append((path, current, original, record["mode"]))

    written = []
    try:
        for path, current, original, mode in changes:
            if path.read_bytes() != current:
                raise RuntimeError("Source changed during revert: " + str(path))
            atomic_write(path, original, mode)
            written.append((path, current, mode))
            if path.read_bytes() != original:
                raise RuntimeError("Restore verification failed: " + str(path))
    except Exception:
        for path, current, mode in reversed(written):
            atomic_write(path, current, mode)
        raise
    return "Original files restored; backup retained. Restart Bench now." if changes else "Original files already present. No changes."


result = revert_fix()
