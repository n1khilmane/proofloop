"""The labels must not claim more than was checked."""

import pytest
from helpers import run, write

from proofloop.check import check
from proofloop.rules import RuleError, approval_changes, approve, load

SIG = 'signature = "f(x: int) -> int"\n'
SAME = SIG + '[[rule]]\nid="r"\ntext="unchanged"\ncheck="result == x"\n'
DEF = "def f(x: int) -> int:\n"


def test_simple_function_is_proved(tmp_path):
    _, v = run(tmp_path, DEF + "    return x\n", SAME)
    assert v["r"].status == "proved"


def test_rare_input_found_by_symbolic_search(tmp_path):
    _, v = run(tmp_path, DEF + "    return 0 if x == 918273645 else x\n", SAME)
    assert v["r"].status == "failed" and v["r"].example == {"x": "918273645"}


def test_unbounded_loop_is_not_called_proved(tmp_path):
    code = "def f(xs: list[int]) -> int:\n    t = 0\n    for x in xs:\n        t += x\n    return t\n"
    rules = 'signature = "f(xs: list[int]) -> int"\n[[rule]]\nid="r"\ntext="sum"\ncheck="result == sum(xs)"\n'
    _, v = run(tmp_path, code, rules, seconds=2)
    assert v["r"].status == "tested"


@pytest.mark.parametrize("body", ["    return int(x * 1.0)\n", "    return int(x / 1)\n"])
def test_float_math_is_never_proved(tmp_path, body):
    report, v = run(tmp_path, DEF + body, SAME)
    assert v["r"].status != "proved", report


def test_hang_is_a_failure(tmp_path):
    _, v = run(tmp_path, DEF + "    while x == 3:\n        pass\n    return x\n", SAME)
    assert v["no-crash"].status == "failed" and "still running" in v["no-crash"].detail


def test_swallowed_exceptions_do_not_hide_a_hang(tmp_path):
    code = DEF + "    while x == 3:\n        try:\n            y = 1\n        except Exception:\n            pass\n    return x\n"
    _, v = run(tmp_path, code, SAME)
    assert v["no-crash"].status == "failed"


def test_impossible_condition_is_not_checked(tmp_path):
    rules = SIG + '[[rule]]\nid="r"\ntext="t"\nwhen="x > 0 and x < 0"\ncheck="result == 99"\n'
    _, v = run(tmp_path, DEF + "    return x\n", rules)
    assert v["r"].status == "unchecked"


def test_side_effects_are_blocked(tmp_path):
    out = tmp_path / "leak.txt"
    _, v = run(tmp_path, DEF + f"    open({str(out)!r}, 'w').write('x')\n    return x\n", SAME)
    assert v["r"].status == "unchecked" and not out.exists()


def test_random_function_is_not_passed(tmp_path):
    code = "import random\n" + DEF + "    return x + random.randint(0, 1)\n"
    _, v = run(tmp_path, code, SAME)
    assert v["r"].status in ("failed", "unchecked")


def test_raises_exactly_when_declared(tmp_path):
    rules = SAME + '[[raises]]\ntext="no negatives"\nerror="ValueError"\nwhen="x < 0"\n'
    good = DEF + "    if x < 0:\n        raise ValueError\n    return x\n"
    report, _ = run(tmp_path, good, rules)
    assert not report.failed and report.complete
    _, v = run(tmp_path, DEF + "    return x\n", rules)
    assert v["raises-1"].status == "failed"
    _, v = run(tmp_path, good.replace("x < 0", "x < 10"), rules)
    assert v["no-crash"].status == "failed"


def test_changing_the_argument_does_not_fool_the_rule(tmp_path):
    code = "def f(xs: list[int]) -> int:\n    n = len(xs)\n    xs.clear()\n    return n + 1\n"
    rules = 'signature = "f(xs: list[int]) -> int"\n[[rule]]\nid="r"\ntext="count"\ncheck="result == len(xs)"\n'
    _, v = run(tmp_path, code, rules)
    assert v["r"].status == "failed"


def test_weak_rules_warn(tmp_path):
    rules = SIG + '[[rule]]\nid="r"\ntext="small"\nwhen="x >= 0"\ncheck="result <= x"\n'
    report, _ = run(tmp_path, DEF + "    return x\n", rules)
    assert "always returns 0" in report.warnings[0]
    report, _ = run(tmp_path, DEF + "    return x + 1\n", SIG + '[[rule]]\nid="r"\ntext="t"\ncheck="result == x + 1"\n')
    assert report.warnings == []


def test_weak_rules_warn_before_code_exists(tmp_path):
    root = tmp_path.resolve()
    path = write(root, "", SIG + '[[rule]]\nid="r"\ntext="small"\nwhen="x >= 0"\ncheck="result <= x"\n')
    (root / "sample.py").unlink()
    report = check(load(path), root)
    assert "does not exist" in report.error and "always returns 0" in report.warnings[0]


def test_signature_change_stops_the_check(tmp_path):
    report, _ = run(tmp_path, "def f(x: bool) -> int:\n    return x\n", SAME)
    assert "signature differs" in report.error and not report.complete


def test_approval_tracks_every_edit(tmp_path):
    root = tmp_path.resolve()
    path = write(root, DEF + "    return x\n", SAME)
    assert approval_changes(load(path), root) == ["never approved"]
    approve(load(path), root)
    assert approval_changes(load(path), root) == []
    path.write_text(SAME.replace("result == x", "True") + '[[given]]\ntext="g"\ncheck="x > 5"\n')
    assert approval_changes(load(path), root) == ["added given: g", "changed rule: r"]
    assert not check(load(path), root, seconds=1).complete


@pytest.mark.parametrize("bad", [
    'signature = "f(x) -> int"\n[[rule]]\nid="r"\ntext="t"\ncheck="result"\n',
    'signature = "f(x: Thing) -> int"\n[[rule]]\nid="r"\ntext="t"\ncheck="result"\n',
    SIG,
    SIG + '[[rule]]\nid="r"\ntext="t"\ncheck="reslt == x"\n',
    SIG + '[[rule]]\nid="r"\ntext="t"\ncheck="__import__(\'os\')"\n',
    SIG + '[[rule]]\nid="r"\ntext="t"\nchekc="x"\n',
    SIG + 'rule = "x"\n',
    "not toml",
])
def test_bad_rule_files_are_rejected(tmp_path, bad):
    with pytest.raises(RuleError):
        load(write(tmp_path, "", bad))
