import json
import subprocess
import sys

import pytest
from helpers import write

from proofloop.cli import main
from proofloop.rules import approve, load

RULES = 'signature = "f(x: int) -> int"\n[[rule]]\nid="r"\ntext="unchanged"\ncheck="result == x"\n'
GOOD, BAD = ("def f(x: int) -> int:\n    return x" + tail for tail in ("\n", " + 1\n"))


def hook(root, name, stop_active=False, **tool_input):
    event = {"hook_event_name": name, "cwd": str(root), "tool_input": tool_input, "stop_hook_active": stop_active}
    return subprocess.run(
        [sys.executable, "-m", "proofloop", "hook"], input=json.dumps(event), text=True, capture_output=True
    )


@pytest.fixture
def project(tmp_path):
    root = tmp_path.resolve()
    approve(load(write(root, BAD, RULES)), root)
    return root


def test_edit_and_stop_report_failures_until_fixed(project):
    code = project / "sample.py"
    r = hook(project, "PostToolUse", file_path=str(code))
    assert r.returncode == 2 and "x=0" in r.stderr
    assert hook(project, "Stop").returncode == 2
    assert hook(project, "Stop", stop_active=True).returncode == 0
    code.write_text(GOOD)
    assert hook(project, "PostToolUse", file_path=str(code)).returncode == 0
    assert hook(project, "Stop").returncode == 0


def test_deleting_approved_rules_blocks_stop(project):
    (project / "sample.rules.toml").unlink()
    r = hook(project, "Stop")
    assert r.returncode == 2 and "deleted" in r.stderr


@pytest.mark.parametrize("command,denied", [
    ("proofloop approve --yes a.rules.toml", True),
    ("/x/python -m proofloop approve --yes", True),
    ("echo {} > .proofloop/approvals.json", True),
    ("proofloop check", False),
    ("git commit -m 'approve refund'", False),
])
def test_agent_cannot_approve(project, command, denied):
    assert ("deny" in hook(project, "PreToolUse", command=command).stdout) is denied


def test_init_keeps_existing_settings_and_is_repeatable(tmp_path):
    settings = tmp_path / ".claude/settings.local.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "mine"}]}]}}))
    main(["init", str(tmp_path)])
    main(["init", str(tmp_path)])
    data = json.loads(settings.read_text())
    assert data["model"] == "x" and len(data["hooks"]["Stop"]) == 2 and len(data["hooks"]["PostToolUse"]) == 1
    assert "{{" not in (tmp_path / ".claude/skills/proofloop/SKILL.md").read_text()
