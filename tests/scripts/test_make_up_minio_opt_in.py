"""``make up`` starts the agent alone; MinIO, the Case.link and remote-runner store, starts only when asked; `make env` names none of it, nor the model, which is a setting."""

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


def test_env_names_no_minio_no_cache_bucket_and_no_model_variable():
    commands = _dry_run("env")
    for name in ("AWS_", "TRID3NT_CACHE_BUCKET", "minioadmin",
                 "'MODEL_PROVIDER=", "TRID3NT_OPENAI_MODEL=", "TRID3NT_OPENAI_BASE_URL="):
        assert name not in commands
    assert "'TRID3NT_OPENAI_API_KEY=" in commands


def test_the_minio_target_prints_the_variables_it_needs():
    commands = _dry_run("minio")
    for name in ("AWS_ENDPOINT_URL", "AWS_ACCESS_KEY_ID=trid3nt", "AWS_SECRET_ACCESS_KEY=trid3nt-local-dev", "AWS_REGION"):
        assert name in commands
