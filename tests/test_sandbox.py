import hashlib
import json
import os
from pathlib import Path

import pytest

from patchpilot.models import Proposal
from patchpilot.pipeline import demo_partial
from patchpilot.repository import apply, snapshot
from patchpilot.sandbox import Sandbox

pytestmark = [pytest.mark.sandbox, pytest.mark.skipif(
    not os.getenv("PATCHPILOT_SANDBOX_IMAGE"), reason="set PATCHPILOT_SANDBOX_IMAGE",
)]
ROOT = Path(__file__).resolve().parents[1] / "fixtures"
FIXTURES = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("entry", FIXTURES, ids=[entry["id"] for entry in FIXTURES])
async def test_each_seeded_bug_fails_independent_contract_and_preserves_invariant(entry):
    source = snapshot(ROOT / "repos", entry["id"])
    hidden = (ROOT / "hidden" / f"{entry['id']}.py").read_bytes()
    assert hashlib.sha256(hidden).hexdigest() == entry["hidden_sha256"]
    result = await Sandbox().run(f"fixture/{entry['id']}", source, [], 15, hidden=hidden.decode("utf-8"))
    assert result.status == "fail"
    assert [case.rsplit("::", 1)[-1] for case in result.failed_cases] == ["test_independent_contract"]


async def test_visible_pass_hidden_failure_and_real_fix():
    source = snapshot(ROOT / "repos", "page_start")
    hidden_bytes = (ROOT / "hidden/page_start.py").read_bytes()
    expected = next(fixture["hidden_sha256"] for fixture in FIXTURES if fixture["id"] == "page_start")
    assert hashlib.sha256(hidden_bytes).hexdigest() == expected
    hidden = hidden_bytes.decode("utf-8")
    sandbox = Sandbox()
    partial, _ = apply(source, demo_partial())
    fixed, _ = apply(source, Proposal(
        diagnosis="one-based page number", rationale="zero-based offset",
        edits=[{"path": "subject.py", "before": "page * size", "after": "(page - 1) * size"}],
    ))
    command = ["python", "-m", "pytest", "-q"]
    assert (await sandbox.run("test/baseline", source, command, 15, hidden=hidden)).status == "fail"
    assert (await sandbox.run("test/visible", partial, command, 15)).status == "pass"
    assert (await sandbox.run("test/hidden-partial", partial, [], 15, hidden=hidden)).status == "fail"
    assert (await sandbox.run("test/hidden-fixed", fixed, [], 15, hidden=hidden)).status == "pass"


async def test_subprocess_timeout_and_restricted_environment():
    sandbox = Sandbox()
    source = {"subject.py": "value = 1\n"}
    result = await sandbox.run("test/timeout", source, ["python"], 1, hang=True)
    assert result.status == "timeout"
    command = [
        "python", "-c",
        "import os,socket; assert os.getuid() == 65534; "
        "assert not os.access('/work', os.W_OK); assert not os.path.exists('/var/run/docker.sock'); "
        "assert 'PATCHPILOT_MODEL_KEY' not in os.environ; assert len(socket.if_nameindex()) == 1",
    ]
    assert (await sandbox.run("test/restrictions", source, command, 8)).status == "pass"
