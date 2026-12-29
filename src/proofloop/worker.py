"""Runs in a subprocess: tries to break one rule. Emits one JSON object per line.

Two searches run in order. Hypothesis tries random inputs on the real function;
CrossHair then explores paths with symbolic inputs. A CrossHair counterexample
counts only after it is replayed on the real function.
"""

from __future__ import annotations

import ast
import builtins
import copy
import importlib.util
import json
import math
import os
import signal
import sys
import threading
import time
import warnings
from pathlib import Path

CALL_LIMIT = 1.0  # seconds one call may take before it counts as stuck
MAX_STUCK = 5  # different stuck inputs to sit through before giving up on more


class Stuck(BaseException):
    pass


class OutOfTime(BaseException):
    """Not an Exception, so Hypothesis lets it through instead of shrinking it."""


class BadCondition(Exception):
    pass


def contract_source(job: dict) -> str:
    """Python module holding the rule as two plain functions plus a contract."""
    params = ", ".join(f"{n}: {t}" for n, t in job["params"])
    names = ", ".join(n for n, _ in job["params"])
    pre = " and ".join(f"({c})" for c in job["pre"]) or "True"
    return (
        f"def pre({params}) -> bool:\n    return bool({pre})\n\n"
        f"def post({params + ', ' if params else ''}result) -> bool:\n"
        f"    return bool({job['check'] or 'True'})\n\n"
        f"def contract({params}) -> None:\n"
        f"    assert FINITE([{names}]) and pre({names})\n"
        f"    assert HOLDS([{names}])\n"
    )


def load(path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def time_limited(call):
    def on_alarm(*_):
        raise Stuck

    old = signal.signal(signal.SIGALRM, on_alarm)
    signal.setitimer(signal.ITIMER_REAL, CALL_LIMIT)
    try:
        return call()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def finite(value) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(finite(k) and finite(v) for k, v in value.items())
    if isinstance(value, (list, tuple, set)):
        return all(finite(v) for v in value)
    return True


class Subject:
    """The function under test together with one rule."""

    def __init__(self, function, contract, mode: str, error: str | None):
        self.function, self.contract, self.mode = function, contract, mode
        self.error = getattr(builtins, error) if error else None

    def outcome(self, args) -> tuple[str, str]:
        """(state, detail); state is ok, bad, or skip when another rule owns it."""
        try:
            result = self.function(*copy.deepcopy(args))
        except (Exception, SystemExit) as e:
            if type(e).__name__ == "SideEffectDetected":
                return "side_effect", ""
            if self.mode == "raises":
                good = isinstance(e, self.error)
                return ("ok" if good else "bad"), f"raised {type(e).__name__}"
            if self.mode == "no_crash":
                return "bad", f"crashed with {type(e).__name__}: {e}"
            return "skip", ""
        if self.mode == "raises":
            return "bad", f"returned {result!r}"
        if self.mode == "no_crash":
            return "ok", ""
        try:
            good = self.contract.post(*args, result)
        except Exception as e:
            return "bad", f"returned {result!r}; the rule could not be evaluated ({type(e).__name__}: {e})"
        # repr only on failure: it is slow, and forces symbolic values
        return ("ok", "") if good else ("bad", f"returned {result!r}")

    def holds(self, args) -> bool:
        return self.outcome(args)[0] not in ("bad", "side_effect")

    def applies(self, args) -> bool:
        try:
            return finite(args) and self.contract.pre(*args)
        except Exception as e:
            raise BadCondition(f"a condition fails on {args!r}: {type(e).__name__}: {e}") from e

    def limited(self, args) -> tuple[str, str]:
        try:
            return time_limited(lambda: self.outcome(args))
        except Stuck:
            return ("bad" if self.mode == "no_crash" else "skip"), f"still running after {CALL_LIMIT:g} second"


def constants(sources: list[str]) -> tuple[list[int], list[str]]:
    """Numbers and strings written in the code and rules, where edge cases live."""
    ints, strs = set(), set()
    for source in sources:
        for n in ast.walk(ast.parse(source)):
            if isinstance(n, ast.Constant) and type(n.value) is int:
                ints |= {v for k in (n.value, -n.value) for v in (k - 1, k, k + 1)}
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) < 50:
                strs.add(n.value)
    return sorted(ints), sorted(strs)


def strategy(annotations, sources: list[str]):
    from hypothesis import strategies as st

    ints, strs = constants(sources)
    # Plain integers() rarely produces small values, so mix them in.
    st.register_type_strategy(int, st.one_of(st.integers(-10, 10), st.sampled_from(ints or [0]), st.integers()))
    st.register_type_strategy(str, st.one_of(st.text(), st.sampled_from(strs or [""])))
    st.register_type_strategy(float, st.floats(allow_nan=False, allow_infinity=False))
    return st.tuples(*(st.from_type(a) for a in annotations)).map(list)


def search(inputs, predicate, tries: int):
    """Smallest input satisfying predicate, or None."""
    from hypothesis import HealthCheck, find, settings
    from hypothesis.errors import NoSuchExample, Unsatisfiable

    config = settings(
        max_examples=tries, deadline=None, database=None, derandomize=True,
        suppress_health_check=list(HealthCheck),
    )
    try:
        return find(inputs, predicate, settings=config)
    except (NoSuchExample, Unsatisfiable):
        return None


def fuzz(subject: Subject, inputs, tries: int, budget: float) -> dict:
    """Random inputs until one breaks the rule, or tries or budget (seconds) run out.

    Conditions that few inputs meet make Hypothesis discard most of its work, so
    tries alone does not bound the time. 'tried' is what actually ran.
    """
    from hypothesis import reject

    seen, stuck, touched, smallest = set(), set(), False, None
    deadline = time.monotonic() + budget

    def breaks(args) -> bool:
        nonlocal touched, smallest
        if time.monotonic() > deadline:
            raise OutOfTime
        if not subject.applies(args):
            reject()  # does not use up a try
        key = repr(args)
        if key in stuck or len(stuck) >= MAX_STUCK:
            return key in stuck and subject.mode == "no_crash"
        state, detail = subject.limited(args)
        if detail.startswith("still running"):
            stuck.add(key)
        touched |= state == "side_effect"
        if state in ("ok", "bad"):
            seen.add(key)
        if state == "bad" and (smallest is None or len(key) < len(repr(smallest))):
            smallest = copy.deepcopy(args)
        return state == "bad"

    try:
        example = search(inputs, breaks, tries)
    except OutOfTime:
        example = smallest  # may not be fully shrunk
        if example is not None and subject.limited(example)[0] != "bad":
            return {"error": "the function gives different answers for the same input"}
    except BadCondition as e:
        return {"error": str(e)}
    except Exception as e:
        if type(e).__name__.startswith("Flaky"):
            return {"error": "the function gives different answers for the same input"}
        raise
    if touched:
        return {"error": "the function touches files, the network or other programs"}
    if stuck and example is None:
        return {"error": f"the function hangs, for example on {min(stuck, key=len)}"}
    out = {"tried": len(seen)}
    if example is not None:
        out["example"] = example
        out["detail"] = subject.limited(example)[1]
    return out


def explore(subject: Subject, seconds: float) -> dict:
    from crosshair.core_and_libs import analyze_function, run_checkables
    from crosshair.options import AnalysisKind, AnalysisOptionSet

    options = AnalysisOptionSet(
        analysis_kind=[AnalysisKind.asserts], per_condition_timeout=seconds, report_all=True
    )
    messages = run_checkables(analyze_function(subject.contract.contract, options))
    states = {m.state.value for m in messages}
    for m in messages:
        args = parse_call(m.message)
        if args is None:
            continue
        try:
            if subject.applies(args):
                state, detail = subject.limited(args)
                if state == "bad":
                    return {"example": args, "detail": detail}
        except Exception:
            continue
    return {"exhaustive": states == {"confirmed"}}


def parse_call(message: str):
    """Arguments from CrossHair's '... when calling contract(1, 2)'."""
    _, found, call = message.partition("when calling ")
    if not found:
        return None
    # Trailing notes may follow the call, so take the longest prefix that parses.
    for end in range(len(call), 0, -1):
        if call[end - 1] != ")":
            continue
        try:
            node = ast.parse(call[:end], mode="eval").body
            if isinstance(node, ast.Call):
                values = [*node.args, *(k.value for k in node.keywords)]
                return [eval(compile(ast.Expression(v), "<call>", "eval"), {}) for v in values]
        except Exception:
            continue
    return None


def constant_that_passes(job: dict, contract, inputs, function) -> str | None:
    """A do-nothing implementation that satisfies every rule, if there is one.

    If the real function behaves the same way, the rules are right to allow it.
    """
    kind = job["returns"]
    zeros = {"int": "0", "bool": "False", "str": "''", "float": "0.0", "None": "None"}
    base = kind.partition("[")[0]
    containers = {"list": "[]", "dict": "{}", "set": "set()"}
    if kind in zeros:
        lazy = [zeros[kind]]
    elif "|" in kind and "None" in kind:
        lazy = ["None"]
    else:
        lazy = [containers[base]] if base in containers else []
    if kind == "bool":
        lazy.append("True")
    names = [n for n, _ in job["params"]]
    lazy += [n for n, t in job["params"] if t == kind]

    for body in lazy:
        implementation = eval(f"lambda {', '.join(names)}: {body}", {})
        met = 0

        def breaks(args) -> bool:
            nonlocal met
            try:
                if not (finite(args) and contract.pre(*args)):
                    return False
                met += 1
                return not contract.post(*args, implementation(*args))
            except Exception:
                return True

        different = function is None

        def compare(args) -> bool:
            nonlocal different
            try:
                if not different and finite(args) and contract.pre(*args):
                    different = time_limited(lambda: function(*copy.deepcopy(args))) != implementation(*args)
            except (Exception, Stuck):
                different = True
            return False

        if search(inputs, breaks, 300) is None and met:
            search(inputs, compare, 300)
            if different:
                return body
    return None


def main() -> None:
    job = json.loads(sys.stdin.read())
    out = os.fdopen(os.dup(1), "w")
    os.dup2(os.open(os.devnull, os.O_WRONLY), 1)  # the function may print
    warnings.simplefilter("ignore")
    sys.dont_write_bytecode = True

    def emit(**message):
        out.write(json.dumps(message) + "\n")
        out.flush()

    from crosshair.auditwall import engage_auditwall
    import crosshair.core_and_libs  # noqa: F401  load before writes are blocked

    contract_path = Path(job["contract_path"])
    contract_path.write_text(contract_source(job))
    engage_auditwall()
    sys.path.insert(0, str(Path(job["target"]).parent))
    function, sources = None, [contract_source(job)]
    if job["exists"]:
        try:
            sources.append(Path(job["target"]).read_text())
            function = getattr(load(job["target"], Path(job["target"]).stem), job["function"])
        except (Exception, SystemExit) as e:
            emit(error=f"the code does not load: {type(e).__name__}: {e}")
            return
    contract = load(str(contract_path), "proofloop_contract")
    subject = Subject(function, contract, job["mode"], job.get("error"))
    contract.FINITE, contract.HOLDS = finite, subject.holds
    inputs = strategy([contract.pre.__annotations__[n] for n, _ in job["params"]], sources)

    if job["mode"] == "strength":
        emit(lazy=constant_that_passes(job, contract, inputs, function))
        return
    # check.py kills this process after seconds * 2 + 30. The symbolic search may use
    # seconds * 1.5 + 2, so this leaves about 8 seconds for startup.
    found = fuzz(subject, inputs, job["tries"], budget=job["seconds"] * 0.5 + 20)

    def show(r: dict) -> dict:
        if "example" not in r:
            return r
        named = zip([n for n, _ in job["params"]], map(repr, r["example"]))
        return {**r, "example": dict(named)}

    emit(**show(found))
    if "error" in found or "example" in found:
        return
    # The symbolic search cannot interrupt an endless loop, so end the process.
    guard = threading.Timer(job["seconds"] * 1.5 + 2, os._exit, [0])
    guard.daemon = True
    guard.start()
    emit(**show(explore(subject, job["seconds"])))


if __name__ == "__main__":
    main()
