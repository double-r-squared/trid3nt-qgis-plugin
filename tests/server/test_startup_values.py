"""The daemon's startup reads: the log file, the docker engine and the listen address come from settings."""

from __future__ import annotations

import os

from trid3nt_server import main


def test_the_log_file_is_the_setting_else_the_repo_logs_folder(user_settings):
    assert main._resolve_agent_log_file().endswith("logs/agent.log")
    user_settings(AGENT_LOG_FILE="/var/log/trid3nt/agent.log")
    assert main._resolve_agent_log_file() == "/var/log/trid3nt/agent.log"


def test_docker_host_is_the_setting_else_the_users_rootless_socket(monkeypatch, user_settings):
    monkeypatch.setenv("DOCKER_HOST", "restored on teardown")
    monkeypatch.delenv("DOCKER_HOST")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/4242")
    main._bind_docker_host()
    assert os.environ["DOCKER_HOST"] == "unix:///run/user/4242/docker.sock"
    monkeypatch.delenv("DOCKER_HOST")
    user_settings(DOCKER_HOST="tcp://10.0.0.2:2375")
    main._bind_docker_host()
    assert os.environ["DOCKER_HOST"] == "tcp://10.0.0.2:2375"
    # The environment states nothing: the setting stands over a DOCKER_HOST the shell carries.
    monkeypatch.setenv("DOCKER_HOST", "tcp://10.9.9.9:2375")
    main._bind_docker_host()
    assert os.environ["DOCKER_HOST"] == "tcp://10.0.0.2:2375"
