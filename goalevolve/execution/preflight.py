from __future__ import annotations

import os
import re
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

from ..core.io import sha256_file
from ..core.models import CandidateResult

GENERATED_VERSION_HEADER = Path("include/ord/Version.hh")


@dataclass(frozen=True)
class PreflightReport:
    ok: bool
    changed_files: tuple[str, ...]
    violations: tuple[str, ...]
    require_cpp_patch: bool

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def source_manifest(root: Path) -> dict[str, tuple[int, str]]:
    """Record file contents, modes and symlink targets throughout a source tree."""
    def fail(error: OSError) -> None:
        raise error

    manifest: dict[str, tuple[int, str]] = {}
    for directory, directories, files in os.walk(root, onerror=fail):
        base = Path(directory)
        # os.walk lists directory symlinks here but does not descend into them.
        for name in files + [name for name in directories if (base / name).is_symlink()]:
            path = base / name
            relative = path.relative_to(root).as_posix()
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                content = os.readlink(path)
            elif stat.S_ISREG(mode):
                content = sha256_file(path)
            else:
                raise ValueError(f"unsupported_source_file:{relative}")
            manifest[relative] = (mode, content)
    return manifest


def preflight_candidate(
    candidate: CandidateResult,
    *,
    allowed_patch_roots: Sequence[str] = (),
    allowed_patch_paths: Sequence[str] = (),
    require_cpp_patch: bool = True,
    changed_files: Sequence[str] | None = None,
) -> PreflightReport:
    if changed_files is None:
        changed_files = re.findall(
            r"^(?:--- a/|\+\+\+ b/)(.+)$", candidate.implementation_diff, flags=re.MULTILINE
        )
    changed = tuple(sorted(set(changed_files)))
    violations: list[str] = []
    if not changed:
        violations.append("missing_changed_files_in_unified_diff")
    if require_cpp_patch and not any(path.endswith((".cc", ".cpp", ".cxx", ".hh", ".hpp", ".h")) for path in changed):
        violations.append("missing_cpp_patch")
    normalized = tuple(root.rstrip("/") for root in allowed_patch_roots)
    for path in changed:
        if normalized and not any(path == root or path.startswith(root + "/") for root in normalized):
            violations.append(f"outside_allowed_patch_surface:{path}")
        if require_cpp_patch and (Path(path).name == "CMakeLists.txt" or path.endswith(".cmake")):
            violations.append(f"build_system_edit:{path}")
        if path == GENERATED_VERSION_HEADER.as_posix():
            violations.append(f"generated_source_edit:{path}")
    exact_paths = frozenset(path.rstrip("/") for path in allowed_patch_paths)
    for path in changed:
        if exact_paths and path not in exact_paths:
            violations.append(f"outside_assigned_patch_scope:{path}")
    if not candidate.source_commit:
        violations.append("missing_source_commit")
    return PreflightReport(not violations, changed, tuple(violations), require_cpp_patch)
