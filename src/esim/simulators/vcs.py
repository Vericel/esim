from __future__ import annotations

import os
import shlex
import stat
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from esim.errors import ConfigurationError
from esim.model import Flow
from esim.simulators import SimulatorPlan, SimulatorPlanRequest, ToolStep


def _vcs_detector(text: str) -> tuple[str, ...]:
    return ("vcs:fatal",) if "fatal" in text.lower() else ()


def _is_executable_file(path: Path) -> bool:
    if not path.is_file():
        return False
    mode = stat.S_IMODE(path.stat().st_mode)
    return bool(mode & 0o111) and os.access(path, os.X_OK)


def _wave_files(directory: Path) -> dict[str, tuple[int, int, int, int]]:
    files: dict[str, tuple[int, int, int, int]] = {}
    for path in directory.glob("*.fsdb"):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(info.st_mode):
            files["./" + path.name] = (
                info.st_ino,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            )
    return files


@contextmanager
def _verdi_launchers(directory: Path) -> Generator[None, None, None]:
    before = _wave_files(directory)
    yield
    after = _wave_files(directory)
    waves = sorted(name for name in after if before.get(name) != after[name])
    _write_launcher(directory / "runverdi", waves, load_design=True)
    _write_launcher(directory / "startverdi", waves, load_design=False)


def _write_launcher(script: Path, waves: list[str], *, load_design: bool) -> None:
    body = "#!/bin/sh\n"
    command = "verdi"
    if load_design:
        command += " -dbdir simv.daidir"
        body += """if [ ! -d simv.daidir ]; then
    echo 'Missing simv.daidir' >&2
    exit 1
fi
"""
    if waves:
        body += f"""set --
for wave in {shlex.join(waves)}; do
    [ -f "$wave" ] && set -- "$@" "$wave"
done
[ "$#" -gt 0 ] && set -- -ssf "$@"
"""
        command += ' "$@"'
    body += command + "\n"
    fd, name = tempfile.mkstemp(dir=script.parent, prefix=f".{script.name}.")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as stream:
            stream.write(body)
        temporary.chmod(0o755)
        temporary.replace(script)
    finally:
        temporary.unlink(missing_ok=True)


class VcsAdapter:
    def create_plan(self, request: SimulatorPlanRequest) -> SimulatorPlan:
        layout = request.layout
        # VCS rejects a colon in -o. Compilation runs in the simulation directory.
        output = layout.simv.name if ":" in layout.directory.name else str(layout.simv)
        if request.flow is Flow.TWO_STEP:
            self._reject_managed_options("build", request.build_argv)
            build_steps = (
                ToolStep(
                    phase="build",
                    argv=(
                        "vcs",
                        "-f",
                        str(layout.flattened_filelist),
                        *request.build_argv,
                        "-o",
                        output,
                        "-l",
                        str(layout.vcs_log),
                    ),
                    log_path=layout.vcs_log,
                    detector=_vcs_detector,
                ),
            )
        else:
            self._reject_managed_options("analyze", request.analyze_argv)
            self._reject_managed_options("elaborate", request.elaborate_argv)
            build_steps = (
                ToolStep(
                    phase="analyze",
                    argv=(
                        "vlogan",
                        "-f",
                        str(layout.flattened_filelist),
                        *request.analyze_argv,
                        "-l",
                        str(layout.vlogan_log),
                    ),
                    log_path=layout.vlogan_log,
                    detector=_vcs_detector,
                ),
                ToolStep(
                    phase="elaborate",
                    argv=(
                        "vcs",
                        *request.elaborate_argv,
                        "-o",
                        output,
                        "-l",
                        str(layout.vcs_log),
                    ),
                    log_path=layout.vcs_log,
                    detector=_vcs_detector,
                ),
            )
        self._reject_managed_options("run", request.run_argv)
        run_step = ToolStep(
            phase="run",
            argv=(
                str(layout.simv),
                *request.run_argv,
                "-l",
                str(layout.simv_log),
            ),
            log_path=layout.simv_log,
            detector=_vcs_detector,
        )
        return SimulatorPlan(
            build_steps=build_steps,
            run_step=run_step,
            build_artifacts=(layout.simv,),
            artifact_validator=_is_executable_file,
            primary_log=layout.simv_log,
            run_context=_verdi_launchers,
        )

    @staticmethod
    def _reject_managed_options(phase: str, argv: tuple[str, ...]) -> None:
        for option in argv:
            if option not in {"-f", "-o", "-l"}:
                continue
            raise ConfigurationError(
                "VCS option conflicts with an esim-managed path\n"
                f"  phase: {phase}\n"
                f"  option: {option}"
            )


__all__ = ["VcsAdapter"]
