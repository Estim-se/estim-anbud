"""scripts/exam-run.sh: the exam detached from the shell that starts it, its preflight, and its status. A fake `uv`
stands in for the exam; nothing here runs the harness on any tender."""

from __future__ import annotations

import os
import re
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "exam-run.sh"
FAKE_UV = """#!/bin/sh
# Stands in for `uv run --quiet --frozen anbud eval exam co-002`: two status lines, a pause, an exit code.
echo "anbud eval prospective: 4 tenders"
echo "a line that is not a status line"
sleep "${FAKE_SECONDS:-3}"
echo "paid exam: not complete; its one total over both splits prints when every tender has an attempt"
exit 3
"""


def _fake_path(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(FAKE_UV)
    uv.chmod(uv.stat().st_mode | stat.S_IXUSR)
    return {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}


def _wait(path: Path, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if path.exists() and path.read_text().strip():
            return True
        time.sleep(0.1)
    return False


def test_the_exam_outlives_the_shell_that_started_it(tmp_path: Path) -> None:
    """The parent shell, and its whole process group, is killed while the exam runs; the exam still finishes and
    writes its log and exit code. Mutation: dropping `POSIX::setsid();` from launch makes it fail."""
    env = _fake_path(tmp_path)
    run, checkout = tmp_path / "run", tmp_path / "checkout"
    checkout.mkdir()
    parent = subprocess.Popen(
        ["bash", "-c", f'"{SCRIPT}" launch "{run}" "{checkout}" eval exam co-002; sleep 60'],
        env=env,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert _wait(run / "pid", 10), "launch wrote no pid"
        time.sleep(0.5)
        os.killpg(parent.pid, signal.SIGKILL)  # the session stops, the terminal closes, a usage limit hits
        parent.wait(5)
        assert not (run / "exit").exists()  # the exam was still running when its parent died
        assert _wait(run / "exit", 20), "the exam died with its parent"
    finally:
        if parent.poll() is None:
            os.killpg(parent.pid, signal.SIGKILL)
    assert (run / "exit").read_text().strip() == "3"
    assert "paid exam: not complete" in (run / "log").read_text()
    assert (run / "command").read_text().strip() == "anbud eval exam co-002"
    assert stat.S_IMODE(run.stat().st_mode) == 0o700


def test_status_prints_state_counts_and_status_lines_and_of_a_traceback_only_its_type(tmp_path: Path) -> None:
    run = tmp_path / "run"
    run.mkdir()
    (run / "pid").write_text("999999\n")  # no such process
    (run / "exit").write_text("1\n")
    (run / "log").write_text(
        "anbud eval prospective: 4 tenders\n"
        "some other line, kept in the log\n"
        "Traceback (most recent call last):\n"
        '  File "x.py", line 1, in <module>\n'
        "ValueError: a message that may hold a path or a name\n"
        "estimate id: 0123456789ab\n"
    )
    out = subprocess.run([SCRIPT, "status", str(run)], capture_output=True, text=True, check=True).stdout
    assert out.splitlines()[0] == "status: ended; exit 1; log 6 lines, 2 status lines"
    assert "anbud eval prospective: 4 tenders" in out and "estimate id: 0123456789ab" in out
    assert "ending in ValueError (its message stays in the log)" in out
    assert "may hold a path" not in out and "some other line" not in out and "x.py" not in out


def test_start_refuses_when_the_preflight_fails_and_starts_nothing(tmp_path: Path, data_root: Path) -> None:
    """A checkout that isn't a git checkout at the commit fails the preflight; no run folder is made."""
    env = {**_fake_path(tmp_path), "ANBUD_DATA_ROOT": str(data_root), "FAKE_SECONDS": "0"}
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    done = subprocess.run(
        [SCRIPT, "start", "co-002", "0" * 40, "--checkout", str(checkout)], capture_output=True, text=True, env=env
    )
    assert done.returncode == 2 and "preflight failed; nothing started" in done.stderr
    lines = done.stdout.splitlines()
    failed = {x.split(" ")[1] for x in lines if x.startswith("preflight: ") and "FAILED" in x}
    assert {"checkout", "commit"} <= failed  # power and key too, where there's no pmset or Keychain (CI)
    assert lines[-1].startswith("preflight: ") and lines[-1].endswith(" failed")
    assert not (data_root / "predictions" / "co-002" / "exam-runs").exists()


@pytest.mark.parametrize(
    "args",
    [
        ["start", "co-2", "abc"],  # not a company id
        ["start", "co-002", "abc", "--budget", "ten"],  # not a number
        ["status"],
        ["nothing"],
    ],
)
def test_bad_arguments_are_refused(args: list[str]) -> None:
    done = subprocess.run([SCRIPT, *args], capture_output=True, text=True)
    assert done.returncode == 2 and done.stderr.startswith("exam-run: ")


FAKE_SECURITY = """#!/bin/sh
# Stands in for macOS `security`: with -w it prints a made-up secret and exits 0; without -w it exits 44. With
# FAKE_KEY_HANG set it never answers, as an access prompt nobody clicks.
[ -n "${FAKE_KEY_HANG:-}" ] && exec sleep 30
for arg in "$@"; do [ "$arg" = -w ] && { echo "sk-made-up-not-a-key"; exit 0; }; done
exit 44
"""


def _with_security(tmp_path: Path) -> dict[str, str]:
    env = _fake_path(tmp_path)
    security = tmp_path / "bin" / "security"
    security.write_text(FAKE_SECURITY)
    security.chmod(security.stat().st_mode | stat.S_IXUSR)
    return env


def _preflight(env: dict[str, str], checkout: Path, commit: str = "0" * 40) -> list[str]:
    done = subprocess.run(
        [SCRIPT, "preflight", "co-002", commit, "--checkout", str(checkout)],
        capture_output=True, text=True, env=env, timeout=60,
    )  # fmt: skip
    return done.stdout.splitlines()


def _line(lines: list[str], name: str) -> str:
    (line,) = [x for x in lines if x.startswith(f"preflight: {name} ")]
    return line


def test_the_key_check_reads_the_key_and_prints_only_its_exit_code(tmp_path: Path, data_root: Path) -> None:
    """Mutation: dropping `-w` from the key check makes it fail (the fake exits 44 without it)."""
    env = {**_with_security(tmp_path), "ANBUD_DATA_ROOT": str(data_root)}
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    lines = _preflight(env, checkout)
    assert _line(lines, "key").endswith(", read: exit 0)") and "key ok" in _line(lines, "key")
    assert not any("sk-made-up" in x for x in lines)


def test_a_key_read_that_never_answers_fails_within_its_timeout(tmp_path: Path, data_root: Path) -> None:
    """A locked Keychain or an access prompt hangs the read: the preflight fails instead of waiting. Mutation:
    calling `security` without `with_timeout` makes it fail (the read waits its 30 s, past the test's limit)."""
    env = {**_with_security(tmp_path), "ANBUD_DATA_ROOT": str(data_root), "FAKE_KEY_HANG": "1", "KEY_TIMEOUT_S": "1"}
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    began = time.monotonic()
    lines = _preflight(env, checkout)
    assert time.monotonic() - began < 15
    assert "key FAILED" in _line(lines, "key") and "exit 143, no answer within 1 s" in _line(lines, "key")


def test_a_failed_fetch_fails_the_main_check(tmp_path: Path, data_root: Path) -> None:
    """The checkout's origin/main is at the commit, but the fetch fails: the last fetched origin/main may be a commit
    main has moved on from. Mutation: `|| true` after the fetch, as before, makes it fail."""
    env = {**_with_security(tmp_path), "ANBUD_DATA_ROOT": str(data_root)}
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    git = ["git", "-C", str(checkout)]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty",
                    "-m", "x"], check=True)  # fmt: skip
    head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run([*git, "update-ref", "refs/remotes/origin/main", head], check=True)
    subprocess.run([*git, "remote", "add", "origin", str(tmp_path / "no-such-remote")], check=True)
    lines = _preflight(env, checkout, head)
    assert "commit ok" in _line(lines, "commit")
    assert _line(lines, "main") == "preflight: main FAILED (the fetch failed)"


def test_a_pid_reused_by_another_process_is_not_a_running_exam(tmp_path: Path) -> None:
    """After a reboot the run folder's pid can belong to an unrelated process: its start time tells them apart.
    Mutation: dropping the start-time comparison from `alive` makes it fail."""
    other = subprocess.Popen(["sleep", "30"])
    try:
        run = tmp_path / "run"
        run.mkdir()
        (run / "pid").write_text(f"{other.pid}\n")
        (run / "log").write_text("")
        (run / "pid_start").write_text("Thu Jan  1 00:00:00 1970\n")  # the exam's process, long gone
        out = subprocess.run([SCRIPT, "status", str(run)], capture_output=True, text=True, check=True).stdout
        assert out.startswith("status: ended;")
        started = subprocess.run(["ps", "-o", "lstart=", "-p", str(other.pid)], capture_output=True, text=True)
        (run / "pid_start").write_text(started.stdout.strip() + "\n")  # the same process it started as
        out = subprocess.run([SCRIPT, "status", str(run)], capture_output=True, text=True, check=True).stdout
        assert out.startswith("status: running;")
    finally:
        other.kill()
        other.wait()


def test_launch_records_the_start_time_of_the_pass(tmp_path: Path) -> None:
    env = {**_fake_path(tmp_path), "FAKE_SECONDS": "2"}  # still running when launch reads its start time
    run, checkout = tmp_path / "run", tmp_path / "checkout"
    checkout.mkdir()
    subprocess.run([SCRIPT, "launch", str(run), str(checkout), "eval", "exam", "co-002"], env=env, check=True,
                   capture_output=True)  # fmt: skip
    assert _wait(run / "pid_start", 10) and _wait(run / "exit", 20)
    assert re.match(r"^\w{3} \w{3} +\d+ \d\d:\d\d:\d\d \d{4}$", (run / "pid_start").read_text().strip())
