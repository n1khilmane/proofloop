"""The random-input stage must stop on time and keep what it found."""

import time
from types import SimpleNamespace

from hypothesis import strategies as st

from proofloop.worker import Subject, fuzz

INPUTS = st.tuples(st.integers()).map(list)


def subject(function, pre=lambda x: True):
    return Subject(function, SimpleNamespace(pre=pre, post=lambda x, result: result == x), "rule", None)


def test_time_limit_reports_only_what_ran():
    def slow(x):
        time.sleep(0.01)
        return x

    start = time.monotonic()
    out = fuzz(subject(slow), INPUTS, tries=100_000, budget=0.5)
    assert time.monotonic() - start < 5
    assert 0 < out["tried"] <= 60 and "example" not in out and "error" not in out


def test_time_limit_while_shrinking_keeps_the_failure():
    def slow_and_wrong(x):
        time.sleep(0.1)
        return x + 1

    out = fuzz(subject(slow_and_wrong), INPUTS, tries=100_000, budget=0.15)
    assert "example" in out and out["detail"].startswith("returned")


def test_time_limit_with_no_matching_input_tried_nothing():
    def never(x):
        time.sleep(0.01)
        return False

    assert fuzz(subject(lambda x: x, never), INPUTS, tries=100_000, budget=0.2) == {"tried": 0}


def test_time_limit_does_not_trust_a_changing_function():
    calls = []

    def wrong_once(x):
        calls.append(x)
        time.sleep(0.2)
        return x + 1 if len(calls) == 1 else x

    out = fuzz(subject(wrong_once), INPUTS, tries=100_000, budget=0.1)
    assert "different answers" in out["error"]
