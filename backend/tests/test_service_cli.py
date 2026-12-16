"""Exercise service selection without starting Docker or actual services."""

import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

import pytest


ENTRY = Path(__file__).resolve().parents[2] / "bin/castor_st"


@pytest.fixture
def commands(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        assert kwargs["cwd"] == ENTRY.parents[1]
        assert cmd[:2] == ["sh", "scripts/compose.sh"]
        args = cmd[2:]
        calls.append(args)
        services = ["frontend", "backend", "clsTelegraph", "postgres"]
        output = ""
        if args[0] == "config":
            output = "\n".join(services)
        if args[0] == "ps":
            output = "\n".join(json.dumps({"Service": s, "State": "running", "Health": "healthy"})
                               for s in services)
        return subprocess.CompletedProcess(cmd, 0, stdout=output)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


def invoke(*args):
    command = runpy.run_path(str(ENTRY))
    command["main"](args)


def test_status_order(commands, capsys):
    invoke("--status")
    assert capsys.readouterr().out == (
        "web\n  frontend active\n  backend active\nclsTelegraph active\npostgreSQL active\n"
    )
    assert [c[0] for c in commands] == ["config", "ps"]


def test_web_group(commands, capsys):
    for flag in ("--status", "--start", "--stop", "--restart"):
        invoke(flag, "web")
        assert capsys.readouterr().out == "web\n  frontend active\n  backend active\n"
    invoke("--logs", "web")
    up = ["up", "-d", "--no-deps", "--wait", "--wait-timeout", "75"]
    assert [cmd for cmd in commands if cmd[0] not in {"config", "ps"}] == [
        [*up, "frontend", "backend"],
        ["stop", "frontend", "backend"],
        [*up, "--force-recreate", "--build", "frontend", "backend"],
        ["logs", "--tail", "80", "frontend", "backend"],
    ]


@pytest.mark.parametrize("flag", ["--start", "--stop", "--restart", "--logs"])
def test_all_services_target_each_container_once(commands, flag):
    invoke(flag)
    targets = ["frontend", "backend", "clsTelegraph", "postgres"]
    for cmd in commands:
        if cmd[0] not in {"config", "ps"}:
            assert [arg for arg in cmd if arg in [*targets, "web"]] == targets


def test_terminal_colors_only_on_status_words(commands, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("NO_COLOR", raising=False)
    invoke("--status", "postgreSQL")
    assert capsys.readouterr().out == "postgreSQL \033[32mactive\033[0m\n"
    colors = runpy.run_path(str(ENTRY))["format_status"]
    for status, code in [
        ("inactive", "31"), ("starting", "33"), ("restarting", "33"),
        ("unhealthy", "1;31"), ("notConfigured", "90"), ("unknown", "38;5;208"),
    ]:
        assert colors(status) == f"\033[{code}m{status}\033[0m"
    monkeypatch.setenv("NO_COLOR", "1")
    assert colors("active") == "active"
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("TERM", "dumb")
    assert colors("active") == "active"
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    assert colors("active") == "active"


@pytest.mark.parametrize("name, target", [
    ("frontend", "frontend"), ("backend", "backend"),
    ("clsTelegraph", "clsTelegraph"), ("postgreSQL", "postgres"),
])
def test_single_service(commands, capsys, name, target):
    for flag in ("--status", "--start", "--stop", "--restart"):
        invoke(flag, name)
        assert capsys.readouterr().out == f"{name} active\n"
    actions = [cmd for cmd in commands if cmd[0] not in {"config", "ps"}]
    if name in {"frontend", "backend", "clsTelegraph"}:
        assert [cmd[0] for cmd in actions] == ["up", "stop", "up"]
        assert "--force-recreate" in actions[-1]
        assert ("--build" in actions[-1]) == (name != "clsTelegraph")
    else:
        assert [cmd[0] for cmd in actions] == ["up", "stop", "restart", "up"]
    for cmd in actions:
        assert cmd[-1] == target
        assert cmd[1:-1].count("--no-deps") == (cmd[0] != "stop")
        assert set(cmd).intersection({"postgres", "web", "frontend", "backend", "clsTelegraph"}) == {target}
    invoke("--logs", name)
    assert commands[-1] == ["logs", "--tail", "80", target]


def test_invalid_selection_does_not_touch_services(commands):
    for args in [("--sto",), ("--stop", "noSuchService"), ("--start", "--stop")]:
        with pytest.raises(SystemExit) as error:
            invoke(*args)
        assert error.value.code == 2
    assert not commands


def test_migrate_stops_if_backup_fails(monkeypatch):
    calls = []

    def fail_backup(cmd, **kwargs):
        calls.append(cmd)
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(subprocess, "run", fail_backup)
    with pytest.raises(subprocess.CalledProcessError):
        invoke("--migrate")
    assert calls == [["sh", "scripts/backup_db.sh"]]


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_command_scope(shell, tmp_path):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not installed")
    flags = ["--noprofile", "--norc"] if shell == "bash" else ["-f"]
    script = """
        set -e
        original_path=$PATH
        source "$1/scripts/shell.sh"
        source "$1/scripts/shell.sh"
        cd "$1/backend"
        if [[ -n ${BASH_VERSION:-} ]]; then
            for cmd in "${PROMPT_COMMAND[@]}"; do eval "$cmd"; done
        fi
        castor_st --help
        cd "$2"
        if [[ -n ${BASH_VERSION:-} ]]; then
            for cmd in "${PROMPT_COMMAND[@]}"; do eval "$cmd"; done
        fi
        test "$PATH" = "$original_path"
        ! command -v castor_st
    """
    env = dict(os.environ, PATH=os.defpath)
    out = subprocess.run([shutil.which(shell), *flags, "-c", script, shell, ENTRY.parents[1], tmp_path],
                         env=env, cwd=tmp_path, check=True, text=True, capture_output=True)
    assert "--status" in out.stdout


@pytest.mark.parametrize("system,runtime,endpoint", [
    ("Darwin", None, ["--context", "orbstack"]),
    ("Linux", "/run/user/1234", ["--host", "unix:///run/user/1234/docker.sock"]),
    ("Linux", None, ["--host", f"unix:///run/user/{os.getuid()}/docker.sock"]),
])
def test_compose_and_backup_use_same_local_engine(tmp_path, system, runtime, endpoint):
    root = tmp_path / "work tree"
    (root / "scripts").mkdir(parents=True)
    for name in ("compose.sh", "backup_db.sh"):
        shutil.copyfile(ENTRY.parents[1] / "scripts" / name, root / "scripts" / name)
    (tmp_path / "uname").write_text(f"#!/bin/sh\necho {system}\n")
    (tmp_path / "docker").write_text("""#!/bin/sh
set -eu
test -z "${DOCKER_HOST-}${DOCKER_CONTEXT-}${DOCKER_TLS_VERIFY-}"
printf '%s\\n' "$1" "$2" "$3" "$4" "$5" "$6" "$7" "$8" >> "$LOG"
case "$8" in
    ps) printf '%s\\n' "$9" ;;
    exec) echo dump ;;
    *) exit 2 ;;
esac
""")
    for name in ("uname", "docker"):
        (tmp_path / name).chmod(0o700)
    log = tmp_path / "calls"
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"],
               LOG=str(log), DOCKER_HOST="tcp://example.invalid", DOCKER_CONTEXT="other",
               DOCKER_TLS_VERIFY="1", XDG_RUNTIME_DIR=runtime or "")
    call = subprocess.run(["sh", root / "scripts/compose.sh", "ps", "--all"],
                          cwd=tmp_path, env=env, text=True, capture_output=True, check=True)
    assert call.stdout.strip() == "--all"
    subprocess.run(["sh", root / "scripts/backup_db.sh"], cwd=tmp_path, env=env, check=True)
    prefix = [*endpoint, "compose", "-p", "castor-st", "-f", str(root / "compose.yaml")]
    assert log.read_text().splitlines() == [*prefix, "ps"] + [*prefix, "exec"] * 3
    backup, = (root / "backups/postgresql").glob("*.dump")
    assert backup.read_text() == "dump\n"
