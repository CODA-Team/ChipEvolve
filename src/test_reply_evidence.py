"""Executed Tcl, analysis and usage must refer to the same actual model calls."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

import LLM_call


@pytest.mark.parametrize("command", [
    "eco_resize_gate u1 BUF_X2; exec id",
    "eco_resize_gate [exec id] BUF_X2",
    "eco_resize_gate u1 BUF_X2\r",
    "# comment\rtext\neco_resize_gate u1 BUF_X2",
    "eco_resize_gate $u1 BUF_X2",
    "eco_resize_gate `u1` BUF_X2",
    "eco_resize_gate {{u1}} BUF_X2",
    "eco_resize_gate {u1}extra BUF_X2",
    "eco_resize_gate u1 BUF_X2\\",
])
def test_tcl_recipe_rejects_unsafe_syntax(command):
    reply = LLM_call.sanitize_tcl_output(f"```tcl\n{command}\n```")
    assert not LLM_call.validate_reply(reply, [], {"u1"})[0]


@pytest.mark.parametrize("head", ["eval", "exec", "uplevel", "source", "open", "file", "puts", "exit", "catch", "set"])
def test_tcl_recipe_rejects_non_eco_command_alongside_allowed_command(head):
    reply = LLM_call.sanitize_tcl_output(f"eco_resize_gate u1 BUF_X2\n{head}")
    assert not LLM_call.validate_reply(reply, [], {"u1"})[0]


@pytest.mark.parametrize("recipe", [
    "eco_resize_gate {block/u1} BUF_X2",
    "eco_remove_buffer {block/u1}",
    "eco_clone_gate {block/u1} new_clone {load1/A load2/A}",
    "eco_clone_gate_worst_half {block/u1} new_clone 0.5",
    "replace_cell {block/u1} BUF_X2",
    "remove_buffers u2 {block/u1}",
])
def test_mutating_commands_require_each_existing_target_in_context(recipe):
    assert LLM_call.validate_reply(recipe, [], {"block/u1", "u2"}) == (True, "")
    assert LLM_call.validate_reply(recipe, [], set()) == (True, "")
    ok, reason = LLM_call.validate_reply(recipe, [], {"u2"})
    assert not ok
    assert "instance 'block/u1'" in reason


def test_braced_lists_and_coordinates_remain_literal_arguments():
    recipe = "eco_insert_buffer net_a {u1/Y} BUF_X2 new_buffer -sinks {u2/A u3/A} -at {1 2}"
    assert LLM_call.validate_reply(recipe, [], {"u1"}) == (True, "")


@pytest.mark.parametrize("recipe", ["remove_buffers", "remove_buffers {}", "remove_buffers u*"])
def test_remove_buffers_requires_explicit_nonempty_targets(recipe):
    assert not LLM_call.validate_reply(recipe, [], set())[0]


class ReplyEvidenceTests(unittest.TestCase):
    def run_iteration(self, retry, command="eco_net_sink_report net_a", context=None):
        primary = (
            "### Analysis\nprimary refused\n### Tcl recipe\n```tcl\n# no commands\n```"
        )
        selected = f"### Analysis\nretry stage diagnosis\n### Tcl recipe\n```tcl\n{command}\n```"
        responses = [
            (
                primary,
                {
                    "usage_reported": {
                        "input_tokens": 100,
                        "output_tokens": 10,
                        "cache_read_input_tokens": 20,
                    }
                },
            ),
            (
                selected,
                {
                    "usage_reported": {
                        "input_tokens": 300,
                        "output_tokens": 30,
                        "cache_read_input_tokens": 40,
                    }
                },
            ),
        ]
        if not retry:
            responses = [(selected, responses[0][1])]
        with (
            tempfile.TemporaryDirectory() as temporary,
            contextlib.ExitStack() as stack,
        ):
            root = Path(temporary)
            for name in (
                "STATIC_GUIDE_FILE",
                "HIST_FILE",
                "RPT_PATH",
                "DYNAMIC_CONTEXT_FILE",
                "PROMPT_DUMP",
                "ECO_OUT",
                "ANALYSIS_OUT",
                "LLM_SESSION_LOG",
            ):
                stack.enter_context(patch.object(LLM_call, name, root / name))
            LLM_call.RPT_PATH.write_text("new timing report")
            LLM_call.DYNAMIC_CONTEXT_FILE.write_text(json.dumps(context or {}))
            LLM_call.ECO_OUT.write_text("eco_net_sink_report prior_net\n")
            stack.enter_context(
                patch.object(
                    LLM_call,
                    "build_prompt",
                    return_value=("native strategy", "native facts"),
                )
            )
            stack.enter_context(
                patch.object(LLM_call, "call_claude", side_effect=responses)
            )
            stack.enter_context(patch.object(LLM_call, "append_llm_session_log"))
            stack.enter_context(
                patch(
                    "sys.argv",
                    [
                        "LLM_call.py",
                        "--max-iter",
                        "1",
                        "--claude-log-dir",
                        str(root / "logs"),
                    ],
                )
            )
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            LLM_call.main()
            return {
                "tcl": LLM_call.ECO_OUT.read_text(),
                "analysis": LLM_call.ANALYSIS_OUT.read_text(),
                "calls": [
                    json.loads(line)
                    for line in (root / "logs/token_log.jsonl").read_text().splitlines()
                ],
                "reply": next((root / "logs").glob("reply.*.md")).read_text(),
            }

    def test_successful_primary_keeps_original_action_and_usage(self):
        actual = self.run_iteration(False)
        self.assertEqual(
            LLM_call.parse_commands(actual["tcl"]), ["eco_net_sink_report net_a"]
        )
        self.assertIn("retry stage diagnosis", actual["analysis"])
        self.assertEqual(len(actual["calls"]), 1)
        self.assertEqual(actual["calls"][0]["input_tokens"], 100)

    def test_retry_analysis_describes_the_actually_executed_response(self):
        actual = self.run_iteration(True)
        self.assertEqual(
            LLM_call.parse_commands(actual["tcl"]), ["eco_net_sink_report net_a"]
        )
        self.assertIn("retry stage diagnosis", actual["analysis"])
        self.assertNotIn("primary refused", actual["analysis"])
        self.assertIn("retry stage diagnosis", actual["reply"])

    def test_retry_logs_each_real_call_without_dropping_its_cost(self):
        actual = self.run_iteration(True)
        self.assertEqual(len(actual["calls"]), 2)
        self.assertEqual(sum(c["input_tokens"] for c in actual["calls"]), 400)
        self.assertEqual(sum(c["output_tokens"] for c in actual["calls"]), 40)
        self.assertEqual(sum(c["cache_read_input_tokens"] for c in actual["calls"]), 60)
        self.assertTrue(all(c["total_cost_usd"] is None for c in actual["calls"]))

    def test_failed_retry_replaces_previous_commands_with_no_op(self):
        for command in (
            "eco_resize_gate u1 BUF_X2; exec id",
            "eco_resize_gate [exec id] BUF_X2",
            "eco_resize_gate unlisted BUF_X2",
        ):
            with self.subTest(command=command):
                actual = self.run_iteration(True, command, {"path": [{"driver_pin": "u1/Y"}]})
                self.assertEqual(actual["tcl"], "# ECO rejected by validation\n")
                self.assertEqual(actual["analysis"], "")
                self.assertEqual(len(actual["calls"]), 2)
                self.assertIn(command, actual["reply"])

    def test_hierarchical_context_target_runs_after_retry(self):
        command = "eco_resize_gate {block/u1} BUF_X2"
        context = {"path": [{"driver_pin": "block/u1/Y"}]}
        actual = self.run_iteration(True, command, context)
        self.assertEqual(LLM_call.parse_commands(actual["tcl"]), [command])


if __name__ == "__main__":
    unittest.main()
