import asyncio
import hashlib
import json
import shutil
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from . import config
from .models import Check
from .repository import materialize


def settings(source):
    raw = json.loads(source.get(".patchpilot.json", "{}"))
    if not isinstance(raw, dict) or set(raw) - {"protected", "tests", "types", "lint"}:
        raise ValueError("invalid .patchpilot.json settings")
    protected = raw.pop("protected", [])
    if not isinstance(protected, list) or any(not isinstance(name, str) or name not in source for name in protected):
        raise ValueError("protected must list existing repository paths")
    return raw, set(protected)


def checks(source: dict[str, str], reproduction: list[str] | None) -> dict[str, list[str]]:
    defaults = {
        "tests": ["python", "-m", "pytest", "-q"],
        "types": ["python", "-m", "mypy", "--cache-dir=/tmp/mypy", "."],
        "lint": ["python", "-m", "ruff", "check", "--no-cache", "."],
    }
    raw, _ = settings(source)
    for name, argv in raw.items():
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 24
                or not all(isinstance(arg, str) and 0 < len(arg) <= 500 and "\0" not in arg for arg in argv)
                or any(arg.startswith("--junitxml") or arg.startswith("--junit-xml") for arg in argv)):
            raise ValueError(f"invalid argv for {name}")
    return {**defaults, **raw, **({"reproduction": reproduction} if reproduction else {})}


def protected_paths(source, reproduction):
    _, paths = settings(source)
    for argv in checks(source, reproduction).values():
        for index, arg in enumerate(argv):
            if index and argv[index - 1] == "-m":
                module = arg.replace(".", "/")
                paths.update({f"{module}.py", f"{module}/__main__.py"})
            target = arg.partition("::")[0].removeprefix("./").rstrip("/")
            if target and target != ".":
                paths.update(name for name in source if name == target or name.startswith(target + "/"))
    return paths


class Sandbox:
    def __init__(self, image: str | None = config.IMAGE):
        self.image = image

    async def remove(self, name: str) -> None:
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "rm", "-f", name, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
            )
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        except OSError:
            pass

    async def run(self, key, source, argv, seconds, *, hidden=None, hang=False) -> Check:
        start = time.monotonic()
        if not self.image or not shutil.which("docker"):
            return Check(status="error", seconds=0, output="Explicit sandbox image and Docker are required")
        name = "patchpilot-" + hashlib.sha256(key.encode()).hexdigest()[:28]
        await self.remove(name)
        with tempfile.TemporaryDirectory(prefix="patchpilot-") as folder:
            root = Path(folder).resolve()
            root.chmod(0o755)
            worktree = root / "worktree"
            materialize(source, worktree)
            report = root / "report.xml"
            command = [
                "docker", "run", "--rm", "--pull=never", "--name", name, "--network", "none",
                "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--user", "65534:65534", "--cpus", "1", "--memory", "384m", "--memory-swap", "384m",
                "--pids-limit", "64", "--ulimit", "nofile=128:128", "--ulimit", "fsize=8388608:8388608",
                "--log-driver", "none", "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=48m,mode=1777",
                "--mount", f"type=bind,src={worktree},dst=/work,readonly", "--workdir", "/work",
                "--env", "HOME=/tmp", "--env", "PYTHONPATH=/work:/work/src",
                "--env", "PYTHONDONTWRITEBYTECODE=1", "--env", "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
            ]
            if hidden is not None:
                path = root / "hidden"
                materialize({"test_contract.py": hidden}, path)
                command += ["--mount", f"type=bind,src={path},dst=/contract,readonly"]
                argv = ["python", "-m", "pytest", "-c", "/dev/null", "--noconftest", "-q", "/contract"]
            pytest = argv and (argv[0] == "pytest" or argv[:3] == ["python", "-m", "pytest"])
            if pytest:
                report.touch(mode=0o666)
                report.chmod(0o666)
                command += ["--mount", f"type=bind,src={report},dst=/report.xml"]
                argv = [*argv, "-p", "no:cacheprovider", "--junitxml=/report.xml"]
            if hang:
                argv = ["python", "-c", "import time; time.sleep(1000)"]
            command += [self.image, "timeout", "--kill-after=2s", f"{max(1, seconds):.2f}s", *argv]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
                )
                try:
                    async with asyncio.timeout(seconds + 3):
                        preview = bytearray()
                        while chunk := await proc.stdout.read(8192):
                            preview.extend(chunk[: max(0, 12_000 - len(preview))])
                        code = await proc.wait()
                finally:
                    if proc.returncode is None:
                        proc.kill()
                        await self.remove(name)
                        await proc.wait()
            except TimeoutError:
                return Check(status="timeout", seconds=round(time.monotonic() - start, 3), output="Sandbox deadline elapsed")
            except OSError:
                return Check(status="error", seconds=round(time.monotonic() - start, 3), output="Unable to launch sandbox")
            status = "pass" if code == 0 else "fail"
            if code in {124, 137}:
                status = "timeout" if code == 124 else "error"
            if code in {125, 126, 127} or (pytest and code in {2, 3, 4, 5}):
                status = "error"
            reports = test_cases(report)
            failures, executed = reports if reports is not None else ([], [])
            if pytest and not hang and code in {0, 1} and reports is None:
                status = "error"
            if hidden is not None and status in {"pass", "fail"} and {
                name.rsplit("::", 1)[-1] for name in executed
            } != {"test_independent_contract", "test_preserves_other_behavior"}:
                status = "error"
            output = preview.decode(errors="replace").replace("\0", "\ufffd")
            if hidden is not None:
                output = "Independent suite output withheld"
            return Check(
                status=status, code=code, seconds=round(time.monotonic() - start, 3),
                output=output, failed_cases=failures, executed_cases=executed,
            )


def failed_cases(path: Path) -> list[str] | None:
    report = test_cases(path)
    return None if report is None else report[0]


def test_cases(path: Path) -> tuple[list[str], list[str]] | None:
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 2_000_000:
            return None
        root = ET.fromstring(path.read_bytes())
        cases = [case for case in root.iter("testcase") if case.find("skipped") is None]
        if not cases:
            return None
        executed, failures = [], []
        for case in cases:
            label = f"{case.get('classname', '')}::{case.get('name', '')}"
            executed.append(label)
            if case.find("failure") is not None or case.find("error") is not None:
                failures.append(label)
        return sorted(failures), sorted(executed)
    except (ET.ParseError, OSError):
        return None
