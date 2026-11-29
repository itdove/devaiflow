"""Review and explicitly remove retained managed clone-cache entries."""

from pathlib import Path
from typing import Any

from rich.console import Console
from rich.prompt import Confirm, Prompt

from devflow.cli.utils import is_non_interactive, output_json, require_outside_claude
from devflow.config.loader import ConfigLoader
from devflow.session.manager import SessionManager
from devflow.utils.clone_cache import CloneCache, CloneCacheEntry
from devflow.utils.clone_lifecycle import get_temp_directory_root

console = Console()


def _format_size(size: int | None) -> str:
    if size is None:
        return "unknown"
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return "unknown"


def _session_names(
    entries: list[CloneCacheEntry], manager: SessionManager
) -> dict[Path, str]:
    names: dict[Path, str] = {}
    for session in manager.list_sessions():
        for conversation in session.conversations.values():
            for context in conversation.get_all_sessions():
                for value in (context.temp_directory, context.worktree_path):
                    if not value:
                        continue
                    try:
                        root = get_temp_directory_root(value)
                    except (OSError, RuntimeError):
                        continue
                    if any(entry.root == root for entry in entries):
                        names[root] = session.name
    return names


def _payload(entry: CloneCacheEntry, names: dict[Path, str]) -> dict[str, Any]:
    return {
        "session": names.get(entry.root),
        "path": str(entry.root),
        "size": entry.size,
        "last_activity": entry.last_used,
        "status": entry.status,
        "reason": entry.reason,
        "reason_code": entry.reason_code,
        "repositories": list(entry.repositories),
        "ignored_paths": list(entry.ignored_paths),
    }


def _print_entries(entries: list[CloneCacheEntry], names: dict[Path, str]) -> None:
    for index, entry in enumerate(entries, 1):
        session = names.get(entry.root, "unassociated")
        last = "unknown" if entry.last_used is None else f"{entry.last_used:.0f}"
        console.print(
            f"[{index}] {session} | {entry.status} | {_format_size(entry.size)} | "
            f"last activity {last}\n    {entry.root}\n    {entry.reason}"
        )
        if entry.ignored_paths:
            console.print(
                f"    {len(entry.ignored_paths)} ignored paths require separate approval:"
            )
            for path in entry.ignored_paths[:10]:
                console.print(f"      {path}", markup=False)
            if len(entry.ignored_paths) > 10:
                console.print(
                    "      (remaining paths available with --json --include-ignored)"
                )


@require_outside_claude
def cleanup_clones(
    *,
    select: tuple[str, ...] = (),
    all_entries: bool = False,
    dry_run: bool = False,
    force: bool = False,
    output_json_mode: bool = False,
    include_ignored: bool = False,
) -> None:
    """Review retained clone-cache entries and remove confirmed selections."""
    config_loader = ConfigLoader()
    config = config_loader.load_config()
    cache = CloneCache(config)
    entries = (
        cache.inspect(include_ignored=True) if include_ignored else cache.inspect()
    )
    manager = SessionManager(config_loader)
    names = _session_names(entries, manager)
    eligible = [entry for entry in entries if entry.eligible]
    candidates = [
        entry
        for entry in entries
        if entry.eligible or (include_ignored and entry.status == "review_required")
    ]
    no_candidates = (
        "No removable clone-cache entries found; all retained entries are protected."
        if entries
        else "No managed clone-cache entries found."
    )

    if output_json_mode:
        if not select and not all_entries:
            output_json(
                True,
                {
                    "entries": [_payload(item, names) for item in entries],
                    "eligible": [_payload(item, names) for item in eligible],
                    "review_required": [
                        _payload(item, names)
                        for item in candidates
                        if not item.eligible
                    ],
                    "message": no_candidates if not candidates else None,
                },
            )
            return
    elif entries:
        _print_entries(entries, names)
        if not include_ignored and any(
            item.reason_code == "ignored_files_present" for item in entries
        ):
            console.print(
                "Ignored files are not committed by Git. Use --include-ignored to review these "
                "entries for separately confirmed deletion; --force does not approve ignored data."
            )

    selected: list[CloneCacheEntry] = []
    if all_entries:
        selected = candidates
    elif select:
        by_path = {str(entry.root): entry for entry in candidates}
        by_index = {
            str(index): entry
            for index, entry in enumerate(entries, 1)
            if entry in candidates
        }
        for value in select:
            entry = by_path.get(value) or by_index.get(value)
            if entry and entry not in selected:
                selected.append(entry)
    elif not is_non_interactive(output_json_mode):
        if not candidates:
            console.print(no_candidates)
            return
        answer = Prompt.ask("Select entries by number/path, or 'all'", default="")
        if answer.strip().lower() == "all":
            selected = candidates
        elif answer.strip():
            by_index = {
                str(index): entry
                for index, entry in enumerate(entries, 1)
                if entry in candidates
            }
            for value in answer.split(","):
                entry = by_index.get(value.strip())
                if entry and entry not in selected:
                    selected.append(entry)

    if not selected:
        if output_json_mode:
            output_json(
                True,
                {
                    "entries": [_payload(item, names) for item in entries],
                    "deleted": [],
                    "refused": [],
                },
            )
        elif not candidates:
            console.print(no_candidates)
        return

    if not output_json_mode:
        console.print("\nSelected for deletion:")
        _print_entries(selected, names)
    if dry_run:
        if output_json_mode:
            output_json(
                True,
                {
                    "entries": [_payload(item, names) for item in entries],
                    "selected": [_payload(item, names) for item in selected],
                    "deleted": [],
                    "refused": [],
                },
            )
        else:
            console.print("Dry run: no entries were removed.")
        return
    if not force and (
        is_non_interactive(output_json_mode)
        or not Confirm.ask("Delete selected entries?", default=False)
    ):
        if output_json_mode:
            output_json(
                True,
                {
                    "entries": [_payload(item, names) for item in entries],
                    "selected": [_payload(item, names) for item in selected],
                    "deleted": [],
                    "refused": [
                        {"path": str(item.root), "reason": "confirmation declined"}
                        for item in selected
                    ],
                },
            )
        else:
            console.print("Cancelled; no entries were removed.")
        return

    deleted: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    for entry in selected:
        if entry.status == "review_required":
            if is_non_interactive(output_json_mode) or not Confirm.ask(
                f"Permanently discard ALL {len(entry.ignored_paths)} ignored paths and their contents in {entry.root}? "
                "This may include secrets, local configuration or virtual environments",
                default=False,
            ):
                refused.append(
                    {
                        "path": str(entry.root),
                        "reason": "ignored-data deletion not approved",
                    }
                )
                if not output_json_mode:
                    console.print(
                        f"Preserved: {entry.root} (ignored-data deletion not approved)"
                    )
                continue
            removed, reason = cache.remove(entry.root, approved_ignored=entry)
        else:
            removed, reason = cache.remove(entry.root)
        result = {"path": str(entry.root), "reason": reason}
        (deleted if removed else refused).append(result)
        if not output_json_mode:
            console.print(
                f"{'Removed' if removed else 'Preserved'}: {entry.root}{f' ({reason})' if reason else ''}"
            )
    if output_json_mode:
        output_json(
            True,
            {
                "entries": [_payload(item, names) for item in entries],
                "deleted": deleted,
                "refused": refused,
            },
        )
