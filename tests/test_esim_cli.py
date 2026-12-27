from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from esim.cli import main


def test_cli_maps_a_controlled_input_error_to_exit_two(
    monkeypatch,
    capsys,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DV_HOME", raising=False)
    monkeypatch.delenv("SIM_TMP", raising=False)

    returncode = main(["xxx.yyy:func.smoke"])

    captured = capsys.readouterr()
    assert returncode == 2
    assert f"WARNING: DV_HOME is unset or empty, using {tmp_path}" in captured.err
    assert "TC selector did not match" in captured.err
    assert "Traceback" not in captured.err


def test_cli_rejects_phase_arguments_that_do_not_belong_to_the_action(
    monkeypatch,
    capsys,
) -> None:
    monkeypatch.delenv("DV_HOME", raising=False)
    monkeypatch.delenv("SIM_TMP", raising=False)

    returncode = main(["xxx.yyy:func.smoke", "-a", "run", "-b", "-full64"])

    captured = capsys.readouterr()
    assert returncode == 2
    assert "run action only accepts -r" in captured.err
    assert "DV_HOME" not in captured.err


@pytest.mark.parametrize("root", ["explicit", "cwd", "project", "dv_cwd", "dv_empty"])
def test_real_cli_runs_the_demo_through_the_vcs_process_boundary(
    root: str,
    tmp_path: Path,
) -> None:
    fixture = Path(__file__).parent / "fixtures" / "esim-demo-project"
    project = tmp_path / "project"
    shutil.copytree(fixture, project)
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    vcs = bin_directory / "vcs"
    vcs.write_text(
        "#!/bin/bash\n"
        "set -eu\n"
        "output=\n"
        "while (($#)); do\n"
        "  if [[ $1 == -o ]]; then output=$2; shift 2; else shift; fi\n"
        "done\n"
        "printf '#!/bin/bash\\necho UVM_INFO simulation complete\\n' > \"$output\"\n"
        'chmod +x "$output"\n'
        "echo VCS compilation complete\n",
        encoding="utf-8",
    )
    vcs.chmod(0o755)
    sim_tmp = tmp_path / "runs"
    environment = dict(os.environ)
    environment["COLUMNS"] = "300"
    environment.pop("NO_COLOR", None)
    environment["FORCE_COLOR"] = "1"
    environment.pop("DV_TMP", None)
    environment.update(
        {
            "DV_HOME": str(project / "dv"),
            "SIM_TMP": str(sim_tmp),
            "PATH": f"{bin_directory}:{environment['PATH']}",
            "PYTHONPATH": str(Path(__file__).parents[1] / "src"),
        }
    )

    environment.pop("PROJ_DIR", None)
    launch_dir = tmp_path
    if root in {"dv_cwd", "dv_empty"}:
        launch_dir = project / "dv"
        environment["PROJ_DIR"] = str(tmp_path / "unrelated")
        environment.pop("DV_HOME")
        if root == "dv_empty":
            environment["DV_HOME"] = ""
    elif root == "explicit":
        environment["PROJ_DIR"] = str(project)
    else:
        environment.pop("SIM_TMP")
        sim_tmp = tmp_path / "sim_tmp"
        if root == "project":
            environment["PROJ_DIR"] = str(project)
            sim_tmp = project / "sim_tmp"

    completed = subprocess.run(
        cwd=launch_dir,
        args=[
            sys.executable,
            "-m",
            "esim.cli",
            "xxx.yyy:func.smoke",
            "-b",
            "-debug_access+all",
            "-r",
            "+ntb_random_seed=17",
        ],
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    if root in {"dv_cwd", "dv_empty"}:
        assert completed.stderr.count("WARNING: DV_HOME") == 1
        assert str(launch_dir) in completed.stderr
    else:
        assert "WARNING: DV_HOME" not in completed.stderr
    if root in {"explicit", "dv_cwd", "dv_empty"}:
        assert "SIM_TMP" not in completed.stderr
    else:
        assert completed.stderr.count("WARNING: SIM_TMP") == 1
        assert str(sim_tmp) in completed.stderr
    assert "\x1b[1;32m██████" in completed.stdout
    assert "────" not in completed.stdout
    completed.stdout = re.sub(r"\x1b\[[0-9;]*m", "", completed.stdout)
    assert (
        completed.stdout.index("[SIMV] Log:")
        < completed.stdout.index("██████")
        < completed.stdout.index("Path:")
        < completed.stdout.index("Submission Time   :")
        < completed.stdout.index("Completion Time   :")
        < completed.stdout.index("Total Elapsed Time:")
    )
    assert "First Error" not in completed.stdout and "│ Log :" not in completed.stdout
    assert "Log Summary" not in completed.stdout
    assert "PASS:" not in completed.stdout
    lines = completed.stdout.splitlines()
    for line in lines:
        if "NOTE" in line and " Phase " in line:
            assert re.match(r"^\[\d{2}:\d{2}:\d{2}\]\s+NOTE\s+", line), line
    notes = [line.split("NOTE", 1)[1].strip() for line in lines if "NOTE" in line]
    assert "[FF] Phase Start" in notes
    assert "[FF] Phase Complete" in notes
    assert "[VCS] Phase Start" in notes and "[VCS] Phase Complete" in notes
    assert "[RUN.PRE] Phase Start" in notes and "[RUN.PRE] Phase Complete" in notes
    assert "[SIMV] Phase Start" in notes and "[SIMV] Phase Complete" in notes
    for index, line in enumerate(lines):
        if "NOTE" in line and "Phase Start" in line and index:
            assert lines[index - 1] == ""
            assert "Log: " in lines[index - 2]
        if "NOTE" in line and "Phase Complete" in line:
            phase = line.split("NOTE", 1)[1].split(" Phase Complete")[0].strip()
            assert re.fullmatch(
                re.escape(phase) + r" Elapsed Time: \d+\.\d{3} s",
                lines[index + 1].split("INFO", 1)[-1].strip(),
            )
            assert "INFO" in lines[index + 2]
            assert f"{phase} Log: " in lines[index + 2]
    assert "VCS compilation complete" in lines
    assert "xxx.yyy smoke testcase setup complete" in lines
    assert "UVM_INFO simulation complete" in lines
    assert "flattened output:" in completed.stdout
    assert re.search(r"INFO\s+reading filelist:", completed.stdout)
    assert re.search(r"INFO\s+resolved source:", completed.stdout)
    simulation_directory = sim_tmp / "xxx.yyy/default/func.smoke"
    assert f"  │ Path: {simulation_directory}" in lines
    assert f"[RUN.PRE] Log: {simulation_directory}/pre_run.log" in completed.stdout
    own_log = (simulation_directory / "esim.log").read_text(encoding="utf-8")
    assert re.search(
        r"INFO\s+\| Submission Time: \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", own_log
    )
    assert re.search(
        r"INFO\s+\| Completion Time: \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", own_log
    )
    assert re.search(r"INFO\s+\| Total Elapsed Time: \d+\.\d{3} s", own_log)
    assert f"[RUN.PRE] Log: {simulation_directory}/pre_run.log" in own_log
    assert re.search(r"INFO\s+\| \[SIMV\] Log: ", own_log)
    assert "[SIMV] Phase Complete" in own_log
    assert "[SIMV] Elapsed Time: " in own_log
    assert "VCS compilation complete" not in own_log
    assert "smoke testcase setup complete" not in own_log
    assert "flattened output:" not in own_log
    result = yaml.safe_load(
        (simulation_directory / "result.yaml").read_text(encoding="utf-8")
    )
    assert result["status"] == "PASS"
    testcase = yaml.safe_load(
        (simulation_directory / "tc.yaml").read_text(encoding="utf-8")
    )
    assert testcase["build"]["args"][-1] == "-debug_access+all"
    assert testcase["run"]["args"][-1] == "+ntb_random_seed=17"
    assert (simulation_directory / "simv").is_file()
    assert "UVM_INFO simulation complete" in (
        simulation_directory / "simv.log"
    ).read_text(encoding="utf-8")


def test_cli_shows_ff_failure_before_end_and_skips_vcs(tmp_path: Path) -> None:
    fixture = Path(__file__).parent / "fixtures" / "esim-demo-project" / "dv"
    dv = tmp_path / "dv"
    shutil.copytree(fixture, dv)
    (dv / "xxx/yyy/tb/top.f").write_text("missing-source.sv\n", encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, "-m", "esim.cli", "xxx.yyy:func.smoke", "--debug"],
        env={
            **os.environ,
            "FORCE_COLOR": "1",
            "NO_COLOR": "",
            "DV_HOME": str(dv),
            "SIM_TMP": str(tmp_path / "runs"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 1
    assert "\x1b[1;31m██████" in completed.stdout
    output = re.sub(r"\x1b\[[0-9;]*m", "", completed.stdout)
    assert "flattening input:" in output
    assert "missing-source.sv" in output
    assert re.search(r"ERROR\s+\[FF\] Phase Aborted", output)
    assert (
        output.index("FATAL")
        < output.index("[FF] Phase Aborted")
        < output.index("██████")
        < output.index("First Error")
        < output.index("Path:")
        < output.index("Log :")
        < output.index("Submission Time   :")
        < output.index("Completion Time   :")
        < output.index("Total Elapsed Time:")
        < output.index("Log Summary")
    )
    assert output.count("Log Summary") == 1
    detail = output.split("Path: ", 1)[1]
    assert "Log : " in detail and "ff.log" in detail
    assert "missing-source.sv" in output.split("First Error", 1)[1].split("Path:", 1)[0]
    assert "FAIL:" not in output
    assert "[VCS] Phase Start" not in output


def test_check_creates_log_then_preserves_earlier_entries(tmp_path: Path) -> None:
    directory = tmp_path / "simulation"
    directory.mkdir()
    for _ in range(2):
        completed = subprocess.run(
            [sys.executable, "-m", "esim.cli", "check", str(directory)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 2
    records = (directory / "esim.log").read_text(encoding="utf-8")
    assert records.count("esim check") == 2
    assert records.count("ERROR") == 2
    assert "rules.yaml" in records


def test_failure_shows_only_first_unwaived_diagnostic(tmp_path: Path) -> None:
    fixture = Path(__file__).parent / "fixtures" / "esim-demo-project" / "dv"
    vcs = tmp_path / "vcs"
    vcs.write_text(
        "#!/bin/bash\necho 'Error-[ONE] missing file'\necho '  first.sv:12'\n"
        "echo 'Error-[TWO] second error'\nexit 1\n",
        encoding="utf-8",
    )
    vcs.chmod(0o755)
    completed = subprocess.run(
        [sys.executable, "-m", "esim.cli", "xxx.yyy:func.smoke"],
        env={
            **os.environ,
            "DV_HOME": str(fixture),
            "SIM_TMP": str(tmp_path),
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 1
    directory = tmp_path / "xxx.yyy/default/func.smoke"
    output = re.sub(r"\x1b\[[0-9;]*m", "", completed.stdout)
    paths = f"  │ Path: {directory}\n"
    paths += f"  │ Log : {directory}/vcs.log"
    assert paths in output
    detail = completed.stdout.split("First Error", 1)[1]
    assert "Error-[ONE] missing file" in detail and "first.sv:12" in detail
    assert "Error-[TWO]" not in detail
    assert "Log Summary" not in detail
