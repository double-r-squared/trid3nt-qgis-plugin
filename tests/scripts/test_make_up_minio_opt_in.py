"""``make up`` starts the agent alone; MinIO, the Case.link and remote-runner store, starts only when asked."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")


def _dry_run(*arguments: str) -> str:
    """The commands the target would run, printed and not run."""
    done = subprocess.run(["make", "-n", *arguments], cwd=ROOT, capture_output=True, text=True, check=True)
    return done.stdout


def test_a_plain_up_starts_the_agent_and_no_minio():
    commands = _dry_run("up")
    assert "start_agent.sh" in commands
    assert "minio" not in commands.lower()


def test_up_with_the_flag_starts_minio_and_creates_its_buckets_before_the_agent():
    commands = _dry_run("up", "MINIO=1")
    assert commands.index("start_minio.sh") < commands.index("init_minio.sh") < commands.index("start_agent.sh")


def test_the_minio_target_still_starts_it_and_makes_the_buckets():
    commands = _dry_run("minio")
    assert "start_minio.sh" in commands and "init_minio.sh" in commands
