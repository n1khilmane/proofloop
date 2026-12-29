from pathlib import Path

from proofloop.check import check
from proofloop.rules import approve, load


def write(root: Path, code: str, rules: str, name: str = "sample"):
    (root / ".proofloop").mkdir(exist_ok=True)
    (root / f"{name}.py").write_text(code)
    path = root / f"{name}.rules.toml"
    path.write_text(rules)
    return path


def run(root: Path, code: str, rules: str, seconds: float = 5):
    root = root.resolve()
    rf = load(write(root, code, rules))
    approve(rf, root)
    report = check(rf, root, seconds=seconds)
    return report, {v.id: v for v in report.verdicts}
