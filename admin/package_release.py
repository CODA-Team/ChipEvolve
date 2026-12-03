"""Build identifiable development wheels without replacing running venvs."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from install_workspace import WHEEL_SOURCE_DIRS, git_at


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    packages = [
        root / project / directory
        for project, directories in WHEEL_SOURCE_DIRS.items()
        for directory in directories
    ]
    commits = {}
    for path in packages:
        if git_at(path, "status", "--porcelain", "--", "."):
            parser.error(
                f"Release wheel source must be committed: {path.relative_to(root)}"
            )
        commits[path] = git_at(path, "rev-parse", "HEAD")

    output = args.output.resolve()
    output.mkdir(exist_ok=False)
    env = dict(os.environ, PYTHONNOUSERSITE="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        env.pop(key, None)
    receipts = []
    for path, commit in commits.items():
        command = [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--no-build-isolation",
            "-w",
            str(output),
            str(path),
        ]
        subprocess.run(command, env=env, check=True)
        receipts.append(
            {
                "source": str(path),
                "source_path": path.relative_to(root).as_posix(),
                "commit": commit,
                "command": command,
            }
        )
    hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(output.glob("*.whl"))
    }
    (output / "manifest.json").write_text(
        json.dumps({"wheels": hashes, "builds": receipts}, indent=2) + "\n"
    )
    print(json.dumps({"built_wheels": len(hashes), "destination": str(output)}))


if __name__ == "__main__":
    main()
