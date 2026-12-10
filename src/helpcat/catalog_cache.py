"""Manage the local help snapshots used by Commander."""

from datetime import datetime, timezone
import json
import sys


def read_saved_catalog(path):
    """Read a regular Commander snapshot and check its top-level shape."""
    if path.is_symlink():
        raise ValueError(f"refusing to use a catalog symlink: {path}")
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"no saved catalog at {path}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"could not read saved catalog {path}") from exc
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("pages"), dict):
        raise ValueError(f"not a Commander help catalog: {path}")
    return snapshot


def list_catalogs(directory, selected=None, *, prog="cmd"):
    """Print the contents and disk use of the selected catalog or cache."""
    paths = [selected] if selected else sorted(directory.glob("*.json"))
    if not paths:
        print(f"No indexed tools yet. Start with `{prog} index docker`.")
        return 0
    for path in paths:
        snapshot = read_saved_catalog(path)
        pages = snapshot["pages"]
        partial = sum(
            page.get("catalog", {}).get("status") == "partial"
            for page in pages.values()
            if isinstance(page, dict)
        )
        skipped = len(snapshot.get("failures", {}))
        stamp = snapshot.get("indexed_at")
        time_label = (
            f"indexed {stamp}"
            if stamp
            else f"last saved {datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec='seconds')} (index date unavailable)"
        )
        kib = max(1, (path.stat().st_size + 1023) // 1024)
        print(
            f"{path.stem}  ·  {snapshot.get('version', 'version unknown')}  ·  "
            f"{len(pages)} help pages ({partial} partial, {skipped} skipped)  ·  "
            f"{time_label}  ·  {kib} KiB"
        )
        print(f"  {path}")
    return 0


def remove_catalog(path, *, yes=False):
    """Remove one selected snapshot after explicit confirmation."""
    snapshot = read_saved_catalog(path)
    if not yes:
        if not sys.stdin.isatty():
            raise ValueError("catalog removal needs confirmation; use `cmd remove TOOL --yes`")
        try:
            answer = input(f"Delete {len(snapshot['pages'])} help pages from {path}? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().casefold() not in ("y", "yes"):
            print("Cancelled")
            return 0
    path.unlink()
    print(f"Removed {len(snapshot['pages'])} help pages from {path}")
    return 0
