"""Ten functions with one planted bug each. The bug must be found, the fix must pass."""

import pytest
from helpers import run

CASES = {
    "refund ignores earlier refunds": (
        "def f(paid: int, done: int, ask: int) -> int:\n    return {}\n",
        "min(ask, paid)", "min(ask, paid - done)",
        'signature = "f(paid: int, done: int, ask: int) -> int"\n'
        '[[given]]\ntext="amounts make sense"\ncheck="0 <= done <= paid and ask >= 0"\n'
        '[[rule]]\nid="r"\ntext="never over refund"\ncheck="done + result <= paid"\n',
    ),
    "discount goes below zero": (
        "def f(price: int, off: int) -> int:\n    return {}\n",
        "price - off", "max(0, price - off)",
        'signature = "f(price: int, off: int) -> int"\n'
        '[[given]]\ntext="not negative"\ncheck="price >= 0 and off >= 0"\n'
        '[[rule]]\nid="r"\ntext="never negative"\ncheck="result >= 0"\n',
    ),
    "split loses cents": (
        "def f(total: int, n: int) -> list[int]:\n    return {}\n",
        "[total // n] * n", "[total // n + (1 if i < total % n else 0) for i in range(n)]",
        'signature = "f(total: int, n: int) -> list[int]"\n'
        '[[given]]\ntext="small group"\ncheck="0 <= total and 1 <= n <= 5"\n'
        '[[rule]]\nid="r"\ntext="shares add up"\ncheck="sum(result) == total"\n',
    ),
    "free shipping edge": (
        "def f(total: int) -> int:\n    return {}\n",
        "0 if total > 5000 else 599", "0 if total >= 5000 else 599",
        'signature = "f(total: int) -> int"\n'
        '[[rule]]\nid="r"\ntext="free from 50 dollars"\nwhen="total >= 5000"\ncheck="result == 0"\n',
    ),
    "dedupe changes order": (
        "def f(xs: list[int]) -> list[int]:\n    return {}\n",
        "sorted(set(xs))", "list(dict.fromkeys(xs))",
        'signature = "f(xs: list[int]) -> list[int]"\n'
        '[[rule]]\nid="r"\ntext="first item stays first"\nwhen="len(xs) > 0"\ncheck="result[0] == xs[0]"\n',
    ),
    "average of nothing": (
        "def f(xs: list[int]) -> int:\n    return {}\n",
        "sum(xs) // len(xs)", "sum(xs) // len(xs) if xs else 0",
        'signature = "f(xs: list[int]) -> int"\n'
        '[[rule]]\nid="r"\ntext="not above the largest"\nwhen="len(xs) > 0"\ncheck="result <= max(xs)"\n',
    ),
    "overlap misses containment": (
        "def f(a: int, b: int, c: int, d: int) -> bool:\n    return {}\n",
        "a <= c < b or a < d <= b", "a < d and c < b",
        'signature = "f(a: int, b: int, c: int, d: int) -> bool"\n'
        '[[given]]\ntext="start before end"\ncheck="a < b and c < d"\n'
        '[[rule]]\nid="r"\ntext="true when they share time"\ncheck="result == (max(a, c) < min(b, d))"\n',
    ),
    "blocked admin gets in": (
        "def f(admin: bool, owner: bool, blocked: bool) -> bool:\n    return {}\n",
        "admin or owner and not blocked", "(admin or owner) and not blocked",
        'signature = "f(admin: bool, owner: bool, blocked: bool) -> bool"\n'
        '[[rule]]\nid="r"\ntext="blocked people never get in"\nwhen="blocked"\ncheck="not result"\n',
    ),
    "page count": (
        "def f(items: int, size: int) -> int:\n    return {}\n",
        "items // size + 1", "(items + size - 1) // size",
        'signature = "f(items: int, size: int) -> int"\n'
        '[[given]]\ntext="sizes make sense"\ncheck="items >= 0 and 1 <= size <= 10"\n'
        '[[rule]]\nid="r"\ntext="no empty last page"\nwhen="items > 0"\ncheck="(result - 1) * size < items"\n',
    ),
    "truncate too long": (
        "def f(text: str, limit: int) -> str:\n    return {}\n",
        "text if len(text) <= limit else text[:limit] + '...'",
        "text if len(text) <= limit else text[:limit - 3] + '...'",
        'signature = "f(text: str, limit: int) -> str"\n'
        '[[given]]\ntext="room for dots"\ncheck="3 <= limit <= 8"\n'
        '[[rule]]\nid="r"\ntext="fits the limit"\ncheck="len(result) <= limit"\n',
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_bug_found_and_fix_passes(name, tmp_path):
    template, buggy, fixed, rules = CASES[name]
    report, _ = run(tmp_path, template.format(buggy), rules)
    assert report.failed, report
    report, _ = run(tmp_path, template.format(fixed), rules)
    assert not report.failed and report.complete, report
