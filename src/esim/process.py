from __future__ import annotations

import os
import subprocess
import tempfile
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol


@dataclass(frozen=True)
class CommandSpec:
    argv: tuple[str, ...]
    cwd: Path
    log_path: Path
    append: bool = False


@dataclass(frozen=True)
class ProcessResult:
    returncode: int


class ProcessRunner(Protocol):
    def run(self, command: CommandSpec) -> ProcessResult: ...


class SubprocessRunner:
    def __init__(
        self,
        terminal: BinaryIO | None = None,
        *,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        self._environment = environment
        self._terminal = terminal

    def run(self, command: CommandSpec) -> ProcessResult:
        # A simulator may open its own -l path. Never share its file offset.
        if command.argv[-2:] == ("-l", str(command.log_path)):
            command.log_path.unlink(missing_ok=True)
            with tempfile.TemporaryFile(dir=command.cwd) as capture:
                result = self._run(command, capture)
                self._complete_tool_log(command.log_path, capture)
                return result

        with command.log_path.open("ab" if command.append else "wb") as log:
            return self._run(command, log)

    @staticmethod
    def _complete_tool_log(path: Path, capture: BinaryIO) -> None:
        # Keep native -l details and add only output absent from that log.
        capture.seek(0)
        with path.open("a+b") as log:
            log.seek(0)
            native = Counter(log)
            for line in capture:
                if native[line]:
                    native[line] -= 1
                else:
                    log.write(line)

    def _run(self, command: CommandSpec, log: BinaryIO) -> ProcessResult:
        try:
            child = subprocess.Popen(
                command.argv,
                cwd=command.cwd,
                env=self._environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except OSError as error:
            executable = command.argv[0] if command.argv else "<empty argv>"
            self._write(
                log, f"cannot execute command: {executable}: {error}\n".encode()
            )
            return ProcessResult(returncode=127)

        with child:
            assert child.stdout is not None
            while chunk := os.read(child.stdout.fileno(), 65536):
                self._write(log, chunk)
        return ProcessResult(returncode=child.returncode)

    def _write(self, log: BinaryIO, chunk: bytes) -> None:
        log.write(chunk)
        log.flush()
        if self._terminal is not None:
            self._terminal.write(chunk)
            self._terminal.flush()


__all__ = [
    "CommandSpec",
    "ProcessResult",
    "ProcessRunner",
    "SubprocessRunner",
]
