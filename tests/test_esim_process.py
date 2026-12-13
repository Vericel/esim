from pathlib import Path

from esim.process import CommandSpec, SubprocessRunner


def test_subprocess_runner_combines_complete_output_and_returns_nonzero_status(
    tmp_path: Path,
) -> None:
    log = tmp_path / "hook.log"

    result = SubprocessRunner().run(
        CommandSpec(
            argv=(
                "/bin/bash",
                "-c",
                "printf 'stdout line\\n'; printf 'stderr line\\n' >&2; exit 7",
            ),
            cwd=tmp_path,
            log_path=log,
        )
    )

    assert result.returncode == 7
    assert log.read_text(encoding="utf-8") == "stdout line\nstderr line\n"


def test_missing_tool_is_recorded_as_a_command_failure_in_its_log(
    tmp_path: Path,
) -> None:
    log = tmp_path / "vcs.log"

    result = SubprocessRunner().run(
        CommandSpec(
            argv=("definitely-missing-esim-tool", "-version"),
            cwd=tmp_path,
            log_path=log,
        )
    )

    assert result.returncode == 127
    assert log.read_text(encoding="utf-8").startswith(
        "cannot execute command: definitely-missing-esim-tool:"
    )


def test_native_tool_log_keeps_terminal_only_errors_without_duplicate_lines(
    tmp_path: Path,
) -> None:
    from io import BytesIO

    log = tmp_path / "vcs.log"
    terminal = BytesIO()
    result = SubprocessRunner(terminal=terminal).run(
        CommandSpec(
            argv=(
                "/bin/bash",
                "-c",
                'echo banner > "$1"; echo banner; echo "error: bad input" >&2',
                "-l",
                str(log),
            ),
            cwd=tmp_path,
            log_path=log,
        )
    )
    assert result.returncode == 0
    assert terminal.getvalue() == b"banner\nerror: bad input\n"
    assert log.read_bytes() == b"banner\nerror: bad input\n"


def test_tool_output_reaches_terminal_before_command_exits(tmp_path: Path) -> None:
    from io import BytesIO

    class Terminal(BytesIO):
        def flush(self) -> None:
            super().flush()
            if self.getvalue() == b"ready":
                (tmp_path / "ack").touch()

    terminal = Terminal()
    result = SubprocessRunner(terminal=terminal).run(
        CommandSpec(
            argv=(
                "/bin/bash",
                "-c",
                "printf ready; for i in {1..100}; do "
                "test -f ack && exit 0; sleep 0.02; done; exit 1",
            ),
            cwd=tmp_path,
            log_path=tmp_path / "tool.log",
        )
    )
    assert result.returncode == 0
    assert terminal.getvalue() == b"ready"
