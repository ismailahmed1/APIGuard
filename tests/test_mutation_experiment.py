"""Checks for experiment verdicts, independent of Docker and AI services."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "mutation_experiment", Path(__file__).parents[1] / "scripts/evaluate_mutations.py"
)
experiment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(experiment)


def attempt(outcome, detail=None):
    return {"results": [{"id": "test", "outcome": outcome, "detail": detail}]}


def test_detection_requires_same_baseline_passing_test_twice():
    assert experiment.classify([attempt("failed"), attempt("failed")], {"test"}) == (
        "detected",
        ["test"],
    )
    assert experiment.classify([attempt("failed"), attempt("passed")], {"test"}) == (
        "inconclusive",
        [],
    )
    assert experiment.classify([attempt("failed"), attempt("failed")], set()) == ("survived", [])


def test_infrastructure_problems_are_not_survivors_or_detections():
    assert experiment.classify([attempt("error"), attempt("error")], {"test"}) == (
        "inconclusive",
        [],
    )
    assert experiment.classify([attempt("error", "request timed out")], {"test"}) == ("timeout", [])
    assert experiment.classify([attempt("not_run")], {"test"}) == ("timeout", [])
