from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import time
import traceback
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from itertools import islice
from pathlib import Path
from typing import cast

from onelog import get_logger

from esim.application import EsimApplication
from esim.configuration import ConfigurationCompiler
from esim.errors import InputError
from esim.execution import ExecutionEngine
from esim.log_policy import LogPolicy
from esim.model import Action, RunOutcome, RunRequest, RunStatus
from esim.process import SubprocessRunner
from esim.regression import regression
from esim.simulators import SimulatorRegistry
from esim.workspace import WorkspaceManager
from esim.yaml_codec import decode_mapping
from ff.reporting import flatten_with_logging

_PASS_BANNER = """\
██████   █████   ██████  ██████
██   ██ ██   ██ ██      ██
██████  ███████  █████   █████
██      ██   ██      ██      ██
██      ██   ██ ██████  ██████"""


_FAIL_BANNER = """\
███████  █████  ██████ ██
██      ██   ██   ██   ██
█████   ███████   ██   ██
██      ██   ██   ██   ██
██      ██   ██ ██████ ███████"""


def _print_banner(status: RunStatus) -> None:
    if status is RunStatus.PASS:
        banner, color = _PASS_BANNER, "32"
    elif status is RunStatus.FAIL:
        banner, color = _FAIL_BANNER, "31"
    else:
        return
    print()
    print(_color(banner, color))


def _color(text: str, color: str) -> str:
    if (sys.stdout.isatty() or os.getenv("FORCE_COLOR")) and not os.getenv("NO_COLOR"):
        return f"\033[1;{color}m{text}\033[0m"
    return text


def _diagnostic(path: Path, line: int, fallback: str) -> str:
    # Keep continuation lines, stopping before the next diagnostic.
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            block = list(islice(stream, line - 1, line + 11))
    except OSError:
        return fallback
    if not block or (fallback and block[0].rstrip() != fallback.rstrip()):
        return fallback
    lines = [block[0].rstrip()]
    for text in block[1:]:
        if (
            not text.strip()
            or not text[0].isspace()
            or re.match(r"\s*(?:UVM_)?(?:error|fatal|warning)\b", text, re.I)
        ):
            break
        lines.append(text.rstrip())
    return "\n".join(lines)


def _print_field(label: str, value: Path | str) -> None:
    width = 4 if label in {"Path", "Log"} else 18
    prefix = _color(f"  │ {label:<{width}}:", "36")
    print(f"{prefix} {value}")


def _print_failure(outcome: RunOutcome) -> None:
    result = decode_mapping(outcome.result_yaml, "result.yaml", InputError)
    commands = cast(list[dict[str, object]], result.get("commands", []))
    findings = cast(list[dict[str, object]], result.get("findings", []))
    first = next((f for f in findings if f.get("waived") is False), None)
    failed = next((c for c in reversed(commands) if c.get("returncode")), None)
    record = failed or first or (commands[-1] if commands else {})
    directory = outcome.simulation_directory
    path = directory / Path(str(record.get("log") or "esim.log")).name
    message = "No diagnostic recorded. Check the expected build artifacts."
    location = ""
    if first:
        source = directory / Path(str(first["log"])).name
        line = cast(int, first["line"])
        location = f"  {source.name}:{line}"
        message = _diagnostic(source, line, str(first["text"]))
    elif failed:
        message = f"{failed['node']} exited with code {failed['returncode']}"
        if failed["node"] == "ff":
            message = _diagnostic(path, 1, "") or message
    print("\n" + _color("First Error", "31") + location)
    for text in message.splitlines():
        print(_color("  │ ", "31") + text)
    print()
    _print_field("Path", directory)
    _print_field("Log", path)


def _warning(message: str) -> None:
    print(f"WARNING: {message}", file=sys.stderr)


def _application(
    environment: Mapping[str, str],
    debug: bool,
    timing: dict[str, str],
    submission: datetime,
) -> EsimApplication:
    started_at = time.perf_counter()
    submitted_at = submission.strftime("%Y-%m-%d %H:%M:%S")
    log = get_logger(
        __name__,
        level=logging.DEBUG if debug else logging.INFO,
        show_summary=debug,
        gen_log=False,
    )
    ff_log = get_logger("ff")

    @contextmanager
    def run_log(path: Path, action: str) -> Generator[None, None, None]:
        nonlocal started_at
        if timing:
            started_at = time.perf_counter()
        if action == "check":
            if path.is_symlink():
                raise InputError(f"cannot append to a symlink: {path}")
            mode = "a"
        else:
            path.unlink(missing_ok=True)
            mode = "x"
        handler = logging.FileHandler(path, mode=mode, encoding="utf-8")
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s | %(levelname)-8s | %(message)s", datefmt="[%H:%M:%S]"
            )
        )

        def file_record(level: int, message: str) -> None:
            handler.handle(
                log.makeRecord(log.name, level, __file__, 0, message, (), None)
            )

        log.addHandler(handler)
        try:
            file_record(logging.INFO, f"esim {action} log: {path}")
            yield
            if action != "check":
                total_elapsed = time.perf_counter() - started_at
                completed_at = time.strftime("%Y-%m-%d %H:%M:%S")
                timing.update(
                    {
                        "Submission Time": submitted_at,
                        "Completion Time": completed_at,
                        "Total Elapsed Time": f"{total_elapsed:.3f} s",
                    }
                )
                for label, value in timing.items():
                    file_record(logging.INFO, f"{label}: {value}")
        except Exception as error:
            # The CLI prints this diagnostic separately after the workspace closes.
            file_record(logging.ERROR, str(error))
            raise
        finally:
            log.removeHandler(handler)
            handler.close()

    phase_started: float | None = None

    def phase_note(name: str, log_path: Path | None, failed: bool) -> None:
        nonlocal phase_started
        if log_path is None:
            if phase_started is not None:
                print()
            log.note(f"[{name}] Phase Start")
            phase_started = time.perf_counter()
            return

        assert phase_started is not None
        elapsed = time.perf_counter() - phase_started
        if failed:
            log.error(f"[{name}] Phase Aborted")
        else:
            log.note(f"[{name}] Phase Complete")
        log.info(f"[{name}] Elapsed Time: {elapsed:.3f} s")
        log.info(f"[{name}] Log: {log_path}")

    configuration = ConfigurationCompiler(environment=environment)
    if not environment.get("DV_HOME"):
        _warning(f"DV_HOME is unset or empty, using {configuration.dv_home}")
        environment = {**environment, "DV_HOME": str(configuration.dv_home)}
    policy = LogPolicy()
    return EsimApplication(
        environment=environment,
        configuration=configuration,
        workspaces=WorkspaceManager(),
        execution=ExecutionEngine(
            process_runner=SubprocessRunner(
                terminal=sys.stdout.buffer, environment=environment
            ),
            log_policy=policy,
            note=phase_note,
            flattener=lambda request: flatten_with_logging(request, ff_log),
        ),
        log_policy=policy,
        simulators=SimulatorRegistry.default(),
        warning=_warning,
        run_log=run_log,
    )


def _run_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="esim")
    parser.add_argument("tc")
    parser.add_argument("-g", "--generate", type=Path, help="group a .regr list")
    parser.add_argument("-f", "--rules")
    parser.add_argument("-a", "--action", choices=("build", "run"))
    parser.add_argument("-k", "--keep", action="store_true")
    parser.add_argument("-b", dest="build_args", action="append", default=[])
    parser.add_argument("-e", dest="elaborate_args", action="append", default=[])
    parser.add_argument("-r", dest="run_args", action="append", default=[])
    parser.add_argument(
        "-d",
        dest="run_args",
        action="append_const",
        const="+dump",
        help="request waveform dumping (equivalent to -r +dump)",
    )
    parser.add_argument("--debug", action="store_true")
    return parser


def _check_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="esim check")
    parser.add_argument("simulation_directory", type=Path)
    parser.add_argument("--debug", action="store_true")
    return parser


def _normalize_phase_options(arguments: list[str]) -> list[str]:
    phase_options = {"-b", "-e", "-r"}
    cli_options = {
        "-h",
        "--help",
        "-f",
        "--rules",
        "-a",
        "--action",
        "-k",
        "--keep",
        "-b",
        "-e",
        "-r",
        "-d",
        "-g",
        "--generate",
        "--debug",
    }
    normalized: list[str] = []
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if (
            token in phase_options
            and index + 1 < len(arguments)
            and arguments[index + 1] not in cli_options
        ):
            normalized.append(f"{token}={arguments[index + 1]}")
            index += 2
            continue
        normalized.append(token)
        index += 1
    return normalized


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(argv) if argv is not None else sys.argv[1:]
    timing: dict[str, str] = {}
    check_mode = bool(arguments and arguments[0] == "check")
    if check_mode:
        parsed = _check_parser().parse_args(arguments[1:])
        debug = cast(bool, parsed.debug)
    else:
        parsed = _run_parser().parse_args(_normalize_phase_options(arguments))
        debug = cast(bool, parsed.debug)
    try:
        seconds, nanos = divmod(time.time_ns(), 1_000_000_000)
        submission = datetime.fromtimestamp(seconds).replace(microsecond=nanos // 1000)
        if check_mode:
            application = _application(dict(os.environ), debug, timing, submission)
            outcome = application.check(cast(Path, parsed.simulation_directory))
        else:
            action_value = cast(str | None, parsed.action)
            action = Action.FULL if action_value is None else Action(action_value)
            build_args = tuple(cast(list[str], parsed.build_args))
            elaborate_args = tuple(cast(list[str], parsed.elaborate_args))
            run_args = tuple(cast(list[str], parsed.run_args))
            if action is Action.RUN and (build_args or elaborate_args):
                raise InputError("run action only accepts -r or -d phase arguments")
            if action is Action.BUILD and run_args:
                raise InputError(
                    "build action does not accept -r or -d phase arguments"
                )
            application = _application(dict(os.environ), debug, timing, submission)
            if parsed.tc.endswith(".regr") and ":" not in parsed.tc:
                if any(
                    (action_value, parsed.keep, build_args, elaborate_args, run_args)
                ):
                    raise InputError(
                        "regression accepts only -f, -g/--generate and --debug"
                    )
                return regression(
                    application,
                    Path(parsed.tc),
                    parsed.generate,
                    parsed.rules,
                    submission,
                )
            if parsed.generate is not None:
                raise InputError("--generate requires a .regr list")
            outcome = application.run(
                RunRequest(
                    tc_selector=cast(str, parsed.tc),
                    rules_selector=cast(str | None, parsed.rules),
                    action=action,
                    keep=cast(bool, parsed.keep),
                    build_args=build_args,
                    elaborate_args=elaborate_args,
                    run_args=run_args,
                )
            )
    except InputError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except Exception as error:
        print(
            f"ERROR: esim internal error: {type(error).__name__}: {error}",
            file=sys.stderr,
        )
        if debug:
            traceback.print_exc()
        return 3
    _print_banner(outcome.status)
    if outcome.status is RunStatus.FAIL:
        _print_failure(outcome)
    else:
        if outcome.status is RunStatus.PASS:
            print()
        label = "NOT_RUN" if outcome.status is RunStatus.NOT_RUN else "Path"
        _print_field(label, outcome.simulation_directory)
    for label, value in timing.items():
        _print_field(label, value)
    return 1 if outcome.status is RunStatus.FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main"]
