import json
import sys

import httpx
import pytest
from chipevolve_tui.actions import READ_ONLY, ActionUnavailableError, LocalActionRunner


async def test_read_only_refuses_all_local_actions():
    runner = LocalActionRunner(None)
    assert not runner.enabled
    with pytest.raises(ActionUnavailableError, match="Read-only mode") as error:
        runner.build_dispatch_command("d", "orfs", "e")
    assert str(error.value) == READ_ONLY
    for action, args in (
        (runner.ask_agent, ("d", "e", "question")),
        (runner.resume_experiment, ("d", "e")),
        (runner.dispatch_run, ("d", "orfs", "e")),
        (runner.cancel_run, ("run",)),
        (runner.retry_run, ("run",)),
    ):
        with pytest.raises(ActionUnavailableError):
            await action(*args)


@pytest.mark.parametrize("identifier", ["", ".", "..", "a/b", "a\\b", "a\x00b", "a\nb"])
async def test_action_rejects_invalid_path_segments(local_deployment, identifier):
    config, _, root = local_deployment
    runner = LocalActionRunner(config, repo_root=root)
    with pytest.raises(ValueError, match="identifier"):
        await runner.ask_agent(identifier, "baseline", "Why?")
    with pytest.raises(ValueError, match="identifier"):
        await runner.resume_experiment("ibex", identifier)
    with pytest.raises(ValueError, match="identifier"):
        runner.build_dispatch_command("ibex", "orfs", identifier)
    with pytest.raises(ValueError, match="identifier"):
        await runner.cancel_run(identifier)


async def test_action_rejects_symlink_experiments_and_missing_results(
    local_deployment, tmp_path
):
    config, state, root = local_deployment
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "result.json").write_text("{}")
    (state / "experiments/ibex/link").symlink_to(outside, target_is_directory=True)
    result = state / "experiments/ibex/candidate/result.json"
    result.unlink()
    result.symlink_to(outside / "result.json")
    runner = LocalActionRunner(config, repo_root=root)
    with pytest.raises(ValueError, match="without symlinks"):
        await runner.resume_experiment("ibex", "link")
    with pytest.raises(ValueError, match="registered result"):
        await runner.ask_agent("ibex", "candidate", "Why?")
    with pytest.raises(ValueError, match="registered result"):
        await runner.ask_agent("ibex", "baseline", "Why?", reference_key="missing")


@pytest.mark.parametrize(
    ("code", "output", "error", "expected"),
    [
        (
            0,
            '{"summary":"The route is clean", "citations":["df://facts/1"]}',
            "",
            "The route is clean",
        ),
        (1, "", "backend failed", "Diagnosis failed"),
        (2, "", "invalid input", "Diagnosis input or validation error"),
        (
            3,
            'Waiting\n{"reason":"worker claim","run_id":"one"}\n',
            "",
            "WorkPending · worker claim",
        ),
    ],
)
async def test_diagnose_outcomes_and_command(
    local_deployment, code, output, error, expected
):
    config, state, root = local_deployment
    calls = []

    async def execute(command):
        calls.append(command)
        return code, output, error

    runner = LocalActionRunner(config, repo_root=root, command_executor=execute)
    assert runner.enabled
    question = "Why did setup slip? $(echo test)"
    outcome = await runner.ask_agent(
        "ibex", "candidate", question, reference_key="baseline"
    )
    paths = state / "experiments/ibex"
    assert calls == [
        [
            sys.executable,
            str(root / "chip-evolve.py"),
            "--config",
            str(config),
            "diagnose",
            "--result",
            str(paths / "candidate/result.json"),
            "--against",
            str(paths / "baseline/result.json"),
            "--question",
            question,
        ]
    ]
    assert outcome.ok == (code == 0)
    assert outcome.exit_code == code
    assert outcome.summary == expected
    assert outcome.command_preview.endswith(f"'{question}'")
    if code == 0:
        assert outcome.citations == ("df://facts/1",)
    elif code == 3:
        assert outcome.pending_receipt["run_id"] == "one"
    else:
        assert outcome.detail == error


async def test_real_receipt_format_reads_citations_from_context(local_deployment):
    config, state, root = local_deployment
    context = state / "experiments/ibex/baseline/query/professional-context.json"
    context.parent.mkdir()
    context.write_text(
        json.dumps(
            {
                "evidence": [
                    {"locator": {"uri": "df://timing/path-35"}},
                    {"locator": {"uri": "df://timing/path-35"}},
                    {"locator": {"uri": "df://routing/net-1"}},
                ],
            }
        )
    )

    async def execute(_):
        return (
            0,
            json.dumps(
                {"context": str(context), "summary": "Scoped answer", "facts": 2}
            ),
            "",
        )

    runner = LocalActionRunner(config, repo_root=root, command_executor=execute)
    outcome = await runner.ask_agent("ibex", "baseline", "Why?")
    assert outcome.summary == "Scoped answer"
    assert outcome.citations == ("df://timing/path-35", "df://routing/net-1")


async def test_resume_and_dispatch_argv_and_preferred_interpreter(local_deployment):
    config, state, root = local_deployment
    python = root / "admin/.venv/bin/python"
    python.parent.mkdir(parents=True)
    python.touch()
    calls = []

    async def execute(command):
        calls.append(command)
        return 0, '{"run_id":"run-new"}', ""

    runner = LocalActionRunner(config, repo_root=root, command_executor=execute)
    source = state / "experiments/ibex/baseline/result.json"
    options = dict(
        source_result=source,
        strategy=("agentic=false", "num_kill=2"),
        rounds=3,
        candidates=6,
    )
    preview = runner.build_dispatch_command("ibex", "flow", "new", **options)
    assert preview == [
        str(python),
        str(root / "chip-evolve.py"),
        "--config",
        str(config),
        "run",
        "--design",
        "ibex",
        "--capability",
        "flow",
        "--key",
        "new",
        "--source",
        str(source),
        "--strategy",
        "agentic=false",
        "--strategy",
        "num_kill=2",
        "--rounds",
        "3",
        "--candidates",
        "6",
    ]
    assert (await runner.dispatch_run("ibex", "flow", "new", **options)).ok
    assert calls[0] == preview
    assert (await runner.resume_experiment("ibex", "baseline")).ok
    assert calls[1][4:] == ["resume", "--design", "ibex", "--key", "baseline"]
    assert runner.build_dispatch_command("ibex", "orfs", "copy", source_result=source)[
        -2:
    ] == ["--operation", "replay"]
    with pytest.raises(ValueError, match="key=value"):
        runner.build_dispatch_command("ibex", "flow", "new", strategy=("bad",))
    with pytest.raises(ValueError, match="Choose a capability"):
        runner.build_dispatch_command("ibex", "query", "new")


async def test_cancel_retry_use_ef_post_contract(local_deployment):
    config, _, root = local_deployment
    calls = []

    def respond(request):
        calls.append(
            (request.method, request.url.raw_path, json.loads(request.content))
        )
        if request.url.path.endswith("/retry"):
            return httpx.Response(202, json={"run": {"status": "queued"}})
        if "/missing/" in request.url.path:
            return httpx.Response(404, json={"error": "unknown run"})
        return httpx.Response(200, json={"run": {"status": "cancelled"}})

    runner = LocalActionRunner(
        config, repo_root=root, transport=httpx.MockTransport(respond)
    )
    cancelled = await runner.cancel_run("r#1")
    retried = await runner.retry_run("r#1", reason="retry after worker recovery")
    missing = await runner.cancel_run("missing")
    assert calls == [
        ("POST", b"/kernel/runs/r%231/cancel", {}),
        (
            "POST",
            b"/kernel/runs/r%231/retry",
            {"reason": "retry after worker recovery"},
        ),
        ("POST", b"/kernel/runs/missing/cancel", {}),
    ]
    assert cancelled.ok and "cancelled" in cancelled.summary
    assert retried.ok and "queued" in retried.summary
    assert (
        not missing.ok
        and "HTTP 404" in missing.summary
        and "unknown run" in missing.detail
    )


async def test_default_executor_runs_cli_argv_without_shell(local_deployment):
    config, _, root = local_deployment
    root.mkdir()
    (root / "chip-evolve.py").write_text(
        "import json, sys\n"
        "assert sys.argv[1] == '--config' and sys.argv[3] == 'diagnose'\n"
        "assert sys.argv[-2] == '--question'\n"
        "print(json.dumps({'summary': sys.argv[-1]}))\n"
    )
    runner = LocalActionRunner(config, repo_root=root)
    question = "Literal $(not-a-command); did setup improve?"
    outcome = await runner.ask_agent("ibex", "baseline", question)
    assert outcome.ok and outcome.summary == question
