"""Discover duplicate contents without modifying the input tree."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import fnmatch
import hashlib
import os
from pathlib import Path
import stat
from typing import Iterable


@dataclass(frozen=True)
class _File:
    path: Path
    metadata: os.stat_result


def _fields(*, cross_api: bool = False) -> tuple[str, ...]:
    fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns")
    # Windows stat/lstat and fstat can disagree about ctime's meaning:
    # https://github.com/python/cpython/issues/157671
    # Keep ctime guards for comparisons made through the same API.
    return fields if cross_api and os.name == "nt" else (*fields, "st_ctime_ns")


def _signature(metadata: os.stat_result, *, cross_api: bool = False) -> tuple[int, ...]:
    return tuple(getattr(metadata, field) for field in _fields(cross_api=cross_api))


def _changed_fields(before: os.stat_result, after: os.stat_result, *, cross_api: bool = False) -> str:
    return ", ".join(field for field in _fields(cross_api=cross_api)
                     if getattr(before, field) != getattr(after, field))


def _hash_file(file: _File) -> tuple[str, int]:
    """Bound reads to the observed size and reject changed/replaced candidates."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(file.path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if (not stat.S_ISREG(before.st_mode)
                or _signature(before, cross_api=True) != _signature(file.metadata, cross_api=True)):
            changed = _changed_fields(file.metadata, before, cross_api=True) or "file type"
            raise OSError(f"file changed before hashing ({changed}); "
                          "run again on a stable tree")
        digest = hashlib.sha256()
        remaining = before.st_size
        while remaining:
            chunk = stream.read(min(1024 * 1024, remaining))
            if not chunk:
                raise OSError("file changed while hashing; run again on a stable tree")
            digest.update(chunk)
            remaining -= len(chunk)
        if stream.read(1):
            raise OSError("file grew while hashing; run again on a stable tree")
        after = os.fstat(stream.fileno())
        current = file.path.lstat()
        if (_signature(before) != _signature(after)
                or _signature(file.metadata) != _signature(current)
                or _signature(before, cross_api=True) != _signature(current, cross_api=True)
                or not stat.S_ISREG(current.st_mode)):
            changed = (_changed_fields(before, after)
                       or _changed_fields(file.metadata, current)
                       or _changed_fields(before, current, cross_api=True) or "file type")
            raise OSError(f"file changed while hashing ({changed}); run again on a stable tree")
    return digest.hexdigest(), before.st_size


def scan(paths: Iterable[str | Path], *, min_size: int = 1,
         excludes: tuple[str, ...] = ()) -> dict:
    """Return deterministic groups, scan counters and explicit partial errors.

    Exclude globs match the basename or POSIX path relative to each input root.
    Distinct hard-link names represent one physical file and cannot inflate the
    reported redundant bytes. Symlinks and special descendants are skipped.
    """
    if type(min_size) is not int or min_size < 0:
        raise ValueError("min_size must be a nonnegative integer")
    inputs = list(paths)
    if not inputs:
        raise ValueError("at least one input path is required")
    summary = dict.fromkeys((
        "files_scanned", "files_hashed", "bytes_hashed", "duplicate_groups",
        "duplicate_files", "redundant_bytes", "skipped_symlinks",
        "skipped_hardlinks", "skipped_excluded", "skipped_small", "skipped_special",
    ), 0)
    errors: list[dict] = []
    sizes: dict[int, list[_File]] = defaultdict(list)
    seen_paths: set[Path] = set()
    seen_files: set[tuple[int, int]] = set()
    seen_directories: set[tuple[int, int]] = set()

    def error(path: Path | str, exc: Exception) -> None:
        errors.append({"path": str(path), "message": str(exc)})

    def visit(path: Path, root: Path, *, explicit: bool = False) -> None:
        # An iterative stack handles deeply nested input without recursion limits.
        stack = [(path, explicit)]
        while stack:
            current, supplied = stack.pop()
            if current in seen_paths:
                continue
            seen_paths.add(current)
            relative = current.relative_to(root).as_posix() if current != root else current.name
            if any(fnmatch.fnmatchcase(relative, pattern)
                   or fnmatch.fnmatchcase(current.name, pattern) for pattern in excludes):
                summary["skipped_excluded"] += 1
                continue
            try:
                metadata = current.lstat()
                if stat.S_ISLNK(metadata.st_mode):
                    summary["skipped_symlinks"] += 1
                    continue
                identity = (metadata.st_dev, metadata.st_ino)
                if stat.S_ISDIR(metadata.st_mode):
                    if identity in seen_directories:
                        continue
                    seen_directories.add(identity)
                    with os.scandir(current) as entries:
                        children = sorted((Path(entry.path) for entry in entries), reverse=True)
                    stack.extend((child, False) for child in children)
                elif stat.S_ISREG(metadata.st_mode):
                    if identity in seen_files:
                        summary["skipped_hardlinks"] += 1
                        continue
                    seen_files.add(identity)
                    summary["files_scanned"] += 1
                    if metadata.st_size < min_size:
                        summary["skipped_small"] += 1
                    else:
                        sizes[metadata.st_size].append(_File(current, metadata))
                elif supplied:
                    raise OSError("input is not a regular file or directory")
                else:
                    summary["skipped_special"] += 1
            except OSError as exc:
                error(current, exc)

    normalized: set[Path] = set()
    for supplied in inputs:
        try:
            # Do not resolve(), which would silently follow input symlinks.
            expanded = Path(supplied).expanduser()
            raw = expanded if expanded.is_absolute() else Path.cwd() / expanded
            if any(part.is_symlink() for part in (raw, *raw.parents)):
                summary["skipped_symlinks"] += 1
                continue
            normalized.add(Path(os.path.abspath(raw)))
        except (OSError, ValueError) as exc:
            error(str(supplied), exc)
    for path in sorted(normalized):
        visit(path, path, explicit=True)

    groups: list[dict] = []
    for size, candidates in sorted(sizes.items()):
        if len(candidates) < 2:
            continue
        digests: dict[str, list[str]] = defaultdict(list)
        for candidate in sorted(candidates, key=lambda file: file.path):
            try:
                digest, bytes_read = _hash_file(candidate)
            except OSError as exc:
                error(candidate.path, exc)
                continue
            summary["files_hashed"] += 1
            summary["bytes_hashed"] += bytes_read
            digests[digest].append(str(candidate.path))
        for digest, matches in sorted(digests.items()):
            if len(matches) > 1:
                groups.append({"size_bytes": size, "sha256": digest, "paths": matches,
                               "redundant_bytes": size * (len(matches) - 1)})
    groups.sort(key=lambda group: group["paths"])
    summary["duplicate_groups"] = len(groups)
    summary["duplicate_files"] = sum(len(group["paths"]) for group in groups)
    summary["redundant_bytes"] = sum(group["redundant_bytes"] for group in groups)
    return {"schema_version": 1, "complete": not errors, "summary": summary,
            "groups": groups, "errors": sorted(errors, key=lambda item: (item["path"], item["message"]))}
