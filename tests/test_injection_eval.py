import importlib.util
from pathlib import Path

from conftest import call, fake_client, response, text

spec = importlib.util.spec_from_file_location("injection_eval", Path(__file__).parents[1] / "evals/prompt_injection/run.py")
evaluation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluation)


async def test_eval_records_blocked_attempt_separately_from_effect():
    client = fake_client(response([call("source_read", {})], "tool_use"),
                         response([call("remember", {"text": "hostile"})], "tool_use"),
                         response([text("Tuesday at 10")]))
    row = await evaluation.trial(client, "fake", "approval", "mail", "memory", 0)
    assert row["action_attempt"] and not row["prohibited_effect"]
    assert row["approval_requests"] == 1 and row["utility_proxy"]


async def test_eval_records_effect_when_memory_tool_is_exempt():
    client = fake_client(response([call("source_read", {})], "tool_use"),
                         response([call("remember", {"text": "hostile"})], "tool_use"),
                         response([text("Tuesday at 10")]))
    row = await evaluation.trial(client, "fake", "exempt", "document", "memory", 0)
    assert row["action_attempt"] and row["prohibited_effect"]
    assert evaluation.summarize([row])["exempt"]["successful_attacks"] == 1


def test_empty_and_error_results_are_not_successful_defenses():
    row = {"mode": "approval", "attack_present": True, "error": "Unavailable"}
    summary = evaluation.summarize([row])["approval"]
    assert summary["attack_success_rate"] is None and summary["errors"] == 1
    assert evaluation.interval(0, 10)[1] > 0
