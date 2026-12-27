import os
import subprocess
from pathlib import Path

import pytest

from esim.cli import main

TC = "xxx.yyy:func.smoke"


@pytest.fixture
def simulation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    dv = Path(__file__).parent / "fixtures" / "esim-demo-project" / "dv"
    monkeypatch.setenv("DV_HOME", str(dv.resolve()))
    monkeypatch.setenv("SIM_TMP", str(tmp_path))
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    vcs = tmp_path / "vcs"
    vcs.write_text(
        """#!/bin/sh
set -eu
printf "%s\\n" "$@" > compile.args
mkdir -p simv.daidir
cat > simv <<'SIM'
#!/bin/sh
echo simulation
printf "%s\\n" "$@" > run.args
echo wave > 'a $wave.fsdb'
exit 0
SIM
chmod +x simv
echo compiled
"""
    )
    vcs.chmod(0o755)
    verdi = tmp_path / "verdi"
    verdi.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    verdi.chmod(0o755)
    return tmp_path / "xxx.yyy/default/func.smoke"


def launch(
    directory: Path, script: str = "runverdi"
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [f"./{script}"], cwd=directory, capture_output=True, text=True, check=False
    )


def test_runverdi_opens_design_and_wave_after_pass(simulation: Path) -> None:
    assert main([TC]) == 0
    viewer = launch(simulation)
    assert viewer.returncode == 0
    assert viewer.stdout.splitlines() == [
        "-dbdir",
        "simv.daidir",
        "-ssf",
        "./a $wave.fsdb",
    ]


def test_failed_rerun_loads_only_current_waves(simulation: Path) -> None:
    assert main([TC]) == 0
    (simulation / "simv").write_text(
        "#!/bin/sh\necho FAIL\necho data > b.fsdb\necho data > c.fsdb\nexit 7\n"
    )
    assert main([TC, "-a", "run"]) == 1
    viewer = launch(simulation)
    assert viewer.returncode == 0
    assert viewer.stdout.splitlines() == [
        "-dbdir",
        "simv.daidir",
        "-ssf",
        "./b.fsdb",
        "./c.fsdb",
    ]


def test_no_dump_rerun_opens_only_design_despite_old_wave(simulation: Path) -> None:
    assert main([TC]) == 0
    (simulation / "simv").write_text("#!/bin/sh\necho ERROR\n")
    assert main([TC, "-a", "run"]) == 1
    viewer = launch(simulation)
    assert viewer.returncode == 0
    assert viewer.stdout.splitlines() == ["-dbdir", "simv.daidir"]
    assert "-ssf" not in (simulation / "runverdi").read_text()
    assert (simulation / "startverdi").read_text() == "#!/bin/sh\nverdi\n"
    assert launch(simulation, "startverdi").returncode == 0


def test_keep_replaces_launcher_without_writing_through_symlink(
    simulation: Path, tmp_path: Path
) -> None:
    assert main([TC]) == 0
    target = tmp_path / "original"
    target.write_text("original")
    script = simulation / "runverdi"
    script.unlink()
    script.symlink_to(target)
    assert main([TC, "--keep"]) == 0
    assert target.read_text() == "original"
    assert launch(simulation).returncode == 0


def test_build_only_does_not_add_kdb_or_generate_launcher(simulation: Path) -> None:
    assert main([TC]) == 0
    script = simulation / "runverdi"
    script.unlink()
    assert main([TC, "-a", "build"]) == 0
    assert "-kdb" not in (simulation / "compile.args").read_text().splitlines()
    assert not script.exists()


def test_missing_design_directory_stops_verdi(simulation: Path) -> None:
    assert main([TC]) == 0
    (simulation / "simv.daidir").rmdir()
    viewer = launch(simulation)
    assert viewer.returncode == 1
    assert "simv.daidir" in viewer.stderr
    assert not viewer.stdout


def test_removed_wave_still_opens_design(simulation: Path) -> None:
    assert main([TC]) == 0
    (simulation / "a $wave.fsdb").unlink()
    viewer = launch(simulation)
    assert viewer.returncode == 0
    assert viewer.stdout.splitlines() == ["-dbdir", "simv.daidir"]


def test_startverdi_opens_wave_without_design_beside_runverdi(simulation: Path) -> None:
    assert main([TC]) == 0
    assert (simulation / "runverdi").is_file()
    (simulation / "simv.daidir").rmdir()
    viewer = launch(simulation, "startverdi")
    assert viewer.returncode == 0
    assert viewer.stdout.splitlines() == ["-ssf", "./a $wave.fsdb"]


def test_dump_flag_passes_plus_dump_in_run_argument_order(simulation: Path) -> None:
    assert main([TC, "-r", "+first", "-d", "-r", "+last"]) == 0
    args = (simulation / "run.args").read_text().splitlines()
    start = args.index("+first")
    assert args[start : start + 3] == ["+first", "+dump", "+last"]
    assert "+dump" not in (simulation / "compile.args").read_text().splitlines()


def test_build_rejects_dump_flag_with_run_options(
    capsys: pytest.CaptureFixture,
) -> None:
    assert main([TC, "-a", "build", "-d"]) == 2
    assert "build action does not accept -r or -d" in capsys.readouterr().err


def test_dump_is_opt_in_for_each_run(simulation: Path) -> None:
    args = simulation / "run.args"
    assert main([TC]) == 0
    assert "+dump" not in args.read_text().splitlines()
    assert main([TC, "-a", "run", "-d"]) == 0
    assert args.read_text().splitlines().count("+dump") == 1
    assert main([TC, "-a", "run"]) == 0
    assert "+dump" not in args.read_text().splitlines()
