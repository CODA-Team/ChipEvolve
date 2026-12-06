import hashlib
import json
import shlex
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.teacher_loop import evidence
from scripts.teacher_loop.common import stable_candidate_ref, student_workspace_paths
from scripts.teacher_loop.execution import commit_child_sources
from scripts.teacher_loop.workspace_scripts import (
    write_executable_script,
    write_student_workspace_scripts,
)

COLLECT_METRICS = Path(__file__).resolve().parents[1] / "baseline/collect_metrics.py"


def test_evaluated_odb_cannot_follow_later_source_edits(tmp_path):
    case_id, flow_variant, round_id = "gcd_nangate45", "smoke", "round"
    tag = f"{round_id}_iter_01_student_01_route_{case_id}"
    round_dir = tmp_path / round_id / "teacher_rounds"
    paths = student_workspace_paths(
        round_dir=round_dir, iteration=1, student_id="student_01", stable_workspace=True
    )
    runtime = SimpleNamespace(
        agent_root=tmp_path / "agent",
        orfs_root=tmp_path / "orfs",
        state_root=tmp_path,
        operations_dir=tmp_path / "operations",
    )
    scripts = write_student_workspace_scripts(
        runtime=runtime,
        paths=paths,
        case_id=case_id,
        flow_variant=flow_variant,
        threads=2,
        start_kind="framework",
        run_tag=tag,
        parent_src=tmp_path / "seed",
        use_seed_override=False,
        timeout_seconds=None,
    )

    def git(*args, input=None):
        return subprocess.check_output(
            ["git", "-C", str(paths.dpl_src), *args], text=True, input=input
        ).strip()

    paths.dpl_src.mkdir(parents=True)
    git("init", "-q", "--initial-branch", paths.source_branch)
    git("config", "user.name", "Student")
    git("config", "user.email", "student@example.invalid")
    source = paths.dpl_src / "legalize.cpp"
    source.write_text("int trial = 0;\n")
    git("add", "legalize.cpp")
    base = git("commit-tree", git("write-tree"), input="baseline\n")
    git("update-ref", "HEAD", base)
    paths.artifact_dir.mkdir(parents=True)
    paths.source_base_record.write_text(base)

    metrics = evidence.expected_metrics_path(
        runtime=runtime,
        case_id=case_id,
        flow_variant=flow_variant,
        run_tag=tag,
    )
    odb = (
        runtime.orfs_root
        / "flow/results/nangate45/gcd/smoke/dpl_evolve_baseline"
        / tag
        / "legalized.odb"
    )
    odb.parent.mkdir(parents=True)
    log = tmp_path / "legalize.log"
    log.write_text("original HPWL 100 u\nFinal HPWL 80 u\n")
    legality = tmp_path / "legality.json"
    legality.write_text('{"placement_violations": 0}')
    compile_scripts = runtime.agent_root / "scripts/workspace"
    write_executable_script(
        compile_scripts / "configure_openroad_variant_relink.sh", "#!/bin/sh\nexit 0\n"
    )
    write_executable_script(
        compile_scripts / "build_openroad_variant_relink.py",
        f"from pathlib import Path\np = Path({str(paths.private_binary)!r})\n"
        "p.parent.mkdir(parents=True, exist_ok=True)\np.write_bytes(b'binary A')\np.chmod(0o755)\n",
    )
    collect = shlex.join(
        [
            sys.executable,
            str(COLLECT_METRICS),
            "--before",
            str(tmp_path / "before.tsv"),
            "--after",
            str(tmp_path / "after.tsv"),
            "--legalize-log",
            str(log),
            "--post-metrics-summary",
            str(legality),
            "--output",
            str(metrics),
            "--output-odb",
            str(odb),
        ]
    )
    write_executable_script(
        runtime.agent_root / "baseline/run_baseline.sh",
        "#!/bin/bash\nset -eu\n"
        'while [[ "$1" != --source-tree ]]; do shift; done\n'
        f"printf 'ODB A' > {shlex.quote(str(odb))}\n"
        f'{collect} --source-tree "$2"\n',
    )
    scripts["report_metrics"].write_text("#!/bin/sh\nexit 0\n")

    source.write_text("int trial = 1;\n")
    helper = paths.dpl_src / "helper.cpp"
    helper.write_text("int helper = 1;\n")
    subprocess.run([scripts["build"]], check=True)
    subprocess.run([scripts["evaluate"]], check=True)
    assert git("diff", "--cached", "--name-only") == ""
    assert git("status", "--short").splitlines() == ["M legalize.cpp", "?? helper.cpp"]
    evaluation = json.loads(metrics.read_text())["evaluation"]
    git("add", "legalize.cpp", "helper.cpp")
    tree_a = git("write-tree")
    assert evaluation == {
        "source_tree": tree_a,
        "odb_sha256": hashlib.sha256(b"ODB A").hexdigest(),
    }
    commit_a = git("commit-tree", tree_a, "-p", base, input="trial A\n")
    git("update-ref", "HEAD", commit_a)
    subprocess.run([scripts["finalize"]], check=True)
    candidate_ref = stable_candidate_ref(tag)
    assert git("rev-parse", candidate_ref) == commit_a

    operation_id = evidence.candidate_operation_id(round_id, case_id, tag)
    operation_dir = runtime.operations_dir / operation_id
    operation_dir.mkdir(parents=True)
    (operation_dir / "codex_usage_summary.json").write_text(
        '{"agent_message_count": 1, "last_agent_message": "done"}'
    )
    candidate = evidence.summarize_metrics(metrics)
    candidate_args = dict(
        round_dir=round_dir, round_id=round_id, case_id=case_id, candidate=candidate
    )
    ranking_args = dict(
        runtime=runtime, case_id=case_id, flow_variant=flow_variant, round_id=round_id
    )
    assert evidence.candidate_artifact_problems(runtime=runtime, **candidate_args) == []
    assert evidence.best_round_candidate(**ranking_args) == candidate
    odb.write_bytes(b"unrelated ODB")
    assert evidence.candidate_artifact_problems(runtime=runtime, **candidate_args) == [
        "evaluation_odb_sha256_mismatch"
    ]
    odb.write_bytes(b"ODB A")

    source.write_text("int trial = 2;\n")
    helper.unlink()
    finalize = subprocess.run([scripts["finalize"]], capture_output=True, text=True)
    assert finalize.returncode != 0
    assert "Evaluation source tree mismatch" in finalize.stderr
    evaluate = subprocess.run([scripts["evaluate"]], capture_output=True, text=True)
    assert evaluate.returncode != 0
    assert "Private binary does not match the current source" in evaluate.stderr
    git("add", "legalize.cpp", "helper.cpp")
    commit_b = git("commit-tree", git("write-tree"), "-p", commit_a, input="trial B\n")
    git("update-ref", "HEAD", commit_b)
    child = SimpleNamespace(
        student_id="student_01",
        route_label="route",
        operation_id=operation_id,
        run_tag=tag,
        dpl_src=paths.dpl_src,
        source_base_record=paths.source_base_record,
        implementation_diff=paths.implementation_diff,
        source_commit_record=paths.source_commit_record,
    )
    commit_child_sources(
        runtime=runtime,
        case_id=case_id,
        flow_variant=flow_variant,
        child_rounds=[child],
        round_dir=round_dir,
        iteration=1,
    )
    assert git("rev-parse", candidate_ref) == commit_a
    assert evidence.candidate_artifact_problems(runtime=runtime, **candidate_args) == [
        "evaluation_source_tree_mismatch"
    ]
    assert evidence.source_repo_ref_for_candidate(**candidate_args) is None
    assert evidence.best_round_candidate(**ranking_args) is None


@pytest.mark.parametrize(
    ("violations", "hpwl"),
    [("", 50), (None, 50), (0, float("-inf")), (0, float("nan")), (0, -50), (0, 0)],
)
def test_native_ranking_rejects_invalid_metrics(
    tmp_path, monkeypatch, violations, hpwl
):
    def summary(name, violations, hpwl):
        path = tmp_path / name / "metrics.json"
        path.parent.mkdir()
        metrics = {"hpwl": {"after_micron": hpwl}, "runtime_seconds": 2}
        if violations is not None:
            metrics["legality"] = {"placement_violations": violations}
        path.write_text(json.dumps(metrics))
        return evidence.summarize_metrics(path)

    reference = summary("reference", 0, 100)
    invalid = summary("invalid", violations, hpwl)
    assert not evidence.candidate_beats_baseline(invalid, reference)
    assert evidence.candidate_beats_baseline(summary("positive", 0, 70), reference)
    assert evidence.objective_sort_value(
        invalid, reference
    ) < evidence.objective_sort_value(reference, reference)
    monkeypatch.setattr(
        evidence, "discover_round_candidate_metrics", lambda **_: [invalid]
    )
    monkeypatch.setattr(evidence, "is_promotable_candidate", lambda **_: True)
    runtime = SimpleNamespace(orfs_root=tmp_path, state_root=tmp_path)
    assert (
        evidence.best_round_candidate(
            runtime=runtime,
            case_id="gcd_nangate45",
            flow_variant="smoke",
            round_id="round",
            baseline=reference,
        )
        is None
    )
