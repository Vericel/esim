import shutil
from pathlib import Path

import pytest
import yaml

from esim.cli import main

EXAMPLE = """regr:
  - {tc: func.smoke}
  - {tc: func.reset, repeat: 10}
  - {tc: func.read, repeat: 20}
  - {tc: func.write, repeat: 20}
  - {tc: func.random, repeat: 100}
  - {tc: func.random, rules: coverage, repeat: 50}
  - {tc: func.error, rules: debug, repeat: 10}
"""


@pytest.fixture
def suite(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DV_HOME", str(tmp_path))
    monkeypatch.setenv("SIM_TMP", str(tmp_path / "out"))
    dtb = tmp_path / "chip"
    tests = dtb / "tests/func"
    tests.mkdir(parents=True)
    rules = dtb / "rules"
    rules.mkdir()
    (rules / "top.sv").write_text("module top; endmodule\n")
    (rules / "top.f").write_text(f"{rules}/top.sv\n")
    for name in ("default", "coverage", "debug"):
        (rules / f"{name}.rules").write_text(
            "simulator: vcs\nflow: two-step\nfilelist: top.f\n"
            "run: {args: [+ntb_random_seed=17]}\n"
        )
    for tc in ("smoke", "reset", "read", "write", "random", "error"):
        extra = "build: {args: [+define+DMA]}\n" if tc in ("read", "write") else ""
        (tests / f"{tc}.tc").write_text(extra + f"run: {{args: [+test={tc}]}}\n")
    return dtb / "aaa.regr"


def test_generate_groups_only_compatible_builds(suite, capsys):
    suite.write_text(EXAMPLE)
    output = suite.with_name("Aaa.regr")
    assert main([str(suite), "-g", str(output)]) == 0
    assert "211 runs" in capsys.readouterr().out
    text = output.read_text()
    assert text.count("- {") == 11
    plan = yaml.safe_load(text)["regr"]
    assert [b["tc"] for b in plan["build"]] == [
        "func.smoke",
        "func.read",
        "func.random",
        "func.error",
    ]
    assert [r["build"] for r in plan["run"]] == [
        "build_001",
        "build_001",
        "build_002",
        "build_002",
        "build_001",
        "build_003",
        "build_004",
    ]
    assert [r["repeat"] for r in plan["run"]] == [1, 10, 20, 20, 100, 50, 10]
    assert not (suite.parent.parent / "out").exists()


@pytest.mark.parametrize(
    "content",
    [
        "regr: []",
        "regr: [null]",
        "regr: [{tc: func.reset, repeat: true}]",
        "regr: [{tc: func.reset, repeat: 0}]",
        "regr: [{tc: func.reset, rule: it}]",
        "regr: [{tc: func.reset, rules: ''}]",
        "regr: [{tc: func.reset, tc: func.read}]",
        "regr: [{tc: func.reset}]\nother: []",
        "regr: [{tc: func.missing}]",
        "regr: [{tc: func.reset, rules: absent}]",
        "regr: {build: [{}], run: [{tc: func.reset}]}",
        "regr: {build: [{rules: default}], run: [{tc: func.reset, build: unknown}]}",
        "regr: {build: [{rules: default}, {rules: debug}], run: [{tc: func.reset}]}",
        "regr: {build: [{name: x, rules: default}, {name: x, rules: debug}], run: []}",
        "regr: {build: [{rules: default}], run: [{tc: func.reset}, {tc: func.read}]}",
    ],
)
def test_invalid_suite_never_starts(suite, content, capsys):
    suite.write_text(content)
    assert main([str(suite)]) == 2
    if "func.read" in content and "build:" in content:
        assert "regenerate" in capsys.readouterr().err
    assert not (suite.parent.parent / "out").exists()


def test_rules_override_precedes_resolution_and_grouping(suite):
    suite.write_text("""regr:
  - {tc: func.reset, rules: absent}
  - {tc: func.smoke}
  - {tc: func.read, rules: coverage}
""")
    output = suite.with_name("grouped.regr")
    args = [str(suite), "--generate", str(output)]
    assert main(args) == 2
    assert not output.exists()
    assert main([*args, "-f", "debug"]) == 0
    groups = yaml.safe_load(output.read_text())["regr"]["build"]
    assert [b["rules"] for b in groups] == ["debug", "debug"]


@pytest.fixture
def tools(suite, monkeypatch):
    import os

    root = suite.parent.parent
    monkeypatch.setenv("PATH", f"{root}:{os.environ['PATH']}")
    monkeypatch.delenv("FAIL_DMA", raising=False)
    monkeypatch.setenv("TRACE", str(root / "trace"))
    vcs = root / "vcs"
    vcs.write_text("""#!/bin/bash
echo build >> "$TRACE"
[[ "$FAIL_DMA" == yes && "$*" == *DMA* ]] && exit 1
cat > simv <<'RUN'
#!/bin/bash
echo "$@" >> "$TRACE"
echo complete
RUN
chmod +x simv
""")
    vcs.chmod(0o755)
    return root


@pytest.mark.parametrize("split", [False, True])
def test_runs_use_isolated_workspaces_and_unique_seeds(suite, tools, split):
    suite.write_text(
        """regr:
  build: [{rules: absent}]
  run: [{tc: func.reset, repeat: 2}, {tc: func.smoke}]
"""
        if split
        else """regr:
  - {tc: func.reset, rules: absent, repeat: 2}
  - {tc: func.smoke}
"""
    )
    assert main([str(suite)]) == 2
    assert not (tools / "trace").exists()
    assert main([str(suite), "-f", "debug"]) == 0
    trace = (tools / "trace").read_text().splitlines()
    assert trace.count("build") == (1 if split else 3)
    commands = [line for line in trace if line != "build"]
    assert len(commands) == 3
    assert all(line.count("+ntb_random_seed=") == 1 for line in commands)
    seeds = set()
    logs = sorted((tools / "out").rglob("simv.log"))
    assert len(logs) == 3
    for log, command in zip(logs, commands, strict=True):
        result = yaml.safe_load(log.with_name("result.yaml").read_text())
        seed = result["seed"]
        seeds.add(seed)
        assert f"+ntb_random_seed={seed}" in command.split()
        assert result["status"] == "PASS"
        tc = yaml.safe_load(log.with_name("tc.yaml").read_text())
        assert tc["source"]["entry_rules"].endswith("debug.rules")
        assert tc["run"]["args"][-1] == f"+ntb_random_seed={seed}"
    assert len(seeds) == 3


def test_failed_build_skips_dependents_and_other_group_still_runs(
    suite, tools, capsys, monkeypatch
):
    monkeypatch.setenv("FAIL_DMA", "yes")
    suite.write_text("""regr:
  - {tc: func.read, repeat: 2}
  - {tc: func.reset}
  - {tc: func.write}
""")
    target = suite.with_name("grouped.regr")
    assert main([str(suite), "-g", str(target)]) == 0
    assert main([str(target)]) == 1
    trace = (tools / "trace").read_text().splitlines()
    assert trace[:2] == ["build", "build"]
    assert len(trace) == 3 and "+test=reset" in trace[-1]
    assert capsys.readouterr().out.count("SKIP") == 3


def test_generated_plan_rejects_changed_build_before_start(suite, tools, capsys):
    suite.write_text("regr: [{tc: func.smoke}, {tc: func.reset}]")
    target = suite.with_name("grouped.regr")
    assert main([str(suite), "-g", str(target)]) == 0
    (suite.parent / "tests/func/reset.tc").write_text(
        "build: {hooks: {before: ['echo compile']}}"
    )
    assert main([str(target)]) == 2
    assert "regenerate" in capsys.readouterr().err
    assert not (tools / "trace").exists()


def test_generation_never_overwrites_aliased_source(suite):
    text = "regr: [{tc: func.reset}]"
    suite.write_text(text)
    link = suite.with_name("link.regr")
    link.symlink_to(suite)
    hard = suite.with_name("hard.regr")
    hard.hardlink_to(suite)
    for target in (suite, link, hard):
        assert main([str(suite), "-g", str(target)]) == 2
        assert suite.read_text() == text


def test_generated_file_in_other_directory_keeps_dtb_and_rules(suite, tools):
    suite.write_text("regr: [{tc: func.smoke, rules: missing}]")
    target = tools / "elsewhere.regr"
    assert main([str(suite), "-f", "debug", "-g", str(target)]) == 0
    assert main([str(target)]) == 0
    snapshot = next((tools / "out").rglob("*:*/rules.yaml"))
    assert yaml.safe_load(snapshot.read_text())["name"] == "debug"


def test_seven_entries_execute_four_builds_and_211_stub_runs(suite, tools):
    suite.write_text(EXAMPLE)
    target = suite.with_name("split.regr")
    assert main([str(suite), "-g", str(target)]) == 0
    assert main([str(target)]) == 0
    trace = (tools / "trace").read_text().splitlines()
    assert trace.count("build") == 4
    assert len(trace) == 215
    assert (
        len({line.split("+ntb_random_seed=")[1].split()[0] for line in trace[4:]})
        == 211
    )


def test_three_step_grouping_preserves_order_and_hooks(suite):
    (suite.parent / "rules/default.rules").write_text(
        "simulator: vcs\nflow: three-step\nfilelist: top.f\n"
    )
    tests = suite.parent / "tests/func"
    (tests / "common.yaml").write_text(
        "build: {analyze: {args: [+incdir+a, +incdir+b]}}"
    )
    (tests / "smoke.tc").write_text("include: [common.yaml]")
    (tests / "reset.tc").write_text(
        "include: [common.yaml]\nrun: {hooks: {before: [echo]}}"
    )
    (tests / "read.tc").write_text("build: {analyze: {args: [+incdir+b, +incdir+a]}}")
    (tests / "write.tc").write_text(
        "include: [common.yaml]\nbuild: {elaborate: {args: [-top, other]}}"
    )
    (tests / "random.tc").write_text(
        "include: [common.yaml]\nff: {hooks: {before: [echo]}}"
    )
    suite.write_text(EXAMPLE.split("  - {tc: func.random, rules")[0])
    target = suite.with_name("groups.regr")
    assert main([str(suite), "--generate", str(target)]) == 0
    plan = yaml.safe_load(target.read_text())["regr"]
    assert [b["tc"] for b in plan["build"]] == [
        "func.smoke",
        "func.read",
        "func.write",
        "func.random",
    ]


def test_run_failure_is_recorded_and_next_run_continues(suite, tools):
    (suite.parent / "tests/func/reset.tc").write_text(
        "run: {hooks: {before: ['exit 7']}}"
    )
    suite.write_text("""regr:
  build: [{tc: func.smoke, rules: absent}]
  run: [{tc: func.reset}, {tc: func.smoke}]
""")
    assert main([str(suite), "-f", "coverage"]) == 1
    results = sorted((tools / "out").rglob("*:*/result.yaml"))
    assert [yaml.safe_load(path.read_text())["status"] for path in results] == [
        "FAIL",
        "PASS",
    ]
    assert (tools / "trace").read_text().count("build") == 1


def test_split_links_build_outputs_after_hooks(suite, tools):
    (suite.parent / "tests/func/smoke.tc").write_text("""ff:
  hooks: {before: ["touch .ff_input"], after: ["touch ff_done"]}
build:
  hooks: {before: ["mkdir data"], after: ["echo ready > data/info"]}
run:
  hooks: {before: ["test ! -L simv"], after: ["echo wave > wave.vcd"]}
""")
    assert main(["chip:func.smoke"]) == 0
    single = tools / "out/chip/default/func.smoke"
    suite.write_text("""regr:
  build: [{tc: func.smoke}]
  run: [{tc: func.smoke, repeat: 2}]
""")
    assert main([str(suite)]) == 0
    root = next((tools / "out").glob("regr_*"))
    build = root / "build_001"
    for name in ("chip:func.smoke", "chip:func.smoke_2"):
        run = root / name
        assert {p.name for p in run.iterdir()} == {p.name for p in single.iterdir()}
        for p in run.iterdir():
            if p.name in {
                "rules.yaml",
                "tc.yaml",
                "result.yaml",
                "waive.txt",
                "exclude.txt",
                "simv.log",
                "runverdi",
                "startverdi",
                "esim.log",
                "pre_run.log",
                "post_run.log",
                "wave.vcd",
            }:
                assert not p.is_symlink()
            else:
                assert p.readlink() == Path("../build_001") / p.name
                assert p.samefile(build / p.name)
        assert (run / "data/info").read_text() == "ready\n"
    shutil.rmtree(root / "chip:func.smoke")
    assert (root / "chip:func.smoke_2/data/info").read_text() == "ready\n"
    assert (build / "simv").is_file()


def test_failed_run_links_only_original_build_entries_and_keeps_conflicts(
    suite, tools, capsys
):
    (suite.parent / "tests/func/reset.tc").write_text("""build:
  hooks:
    after: ["echo shared > overlap", "touch .internal.esim.lock", "mkdir nested"]
run:
  hooks:
    before:
      - "test ! -e overlap && echo local > overlap"
      - "touch ../build_001/late"
      - "exit 7"
""")
    suite.write_text("""regr:
  build: [{tc: func.reset}]
  run: [{tc: func.reset, repeat: 2}]
""")
    assert main([str(suite)]) == 1
    assert "keeping local run entry" in capsys.readouterr().err
    root = next((tools / "out").glob("regr_*"))
    build = root / "build_001"
    assert (build / "overlap").read_text() == "shared\n"
    for name in ("chip:func.reset", "chip:func.reset_2"):
        run = root / name
        assert (run / "overlap").read_text() == "local\n"
        assert (run / "nested").is_symlink()
        assert (run / "simv").samefile(build / "simv")
        assert not (run / ".internal.esim.lock").is_symlink()
        assert not (run / "late").is_symlink()
        assert yaml.safe_load((run / "result.yaml").read_text())["status"] == "FAIL"


def test_missing_build_entry_warns_without_leaving_broken_links(suite, tools, capsys):
    (suite.parent / "tests/func/smoke.tc").write_text("""build:
  hooks: {after: ["touch transient"]}
run:
  hooks: {after: ["mv ../build_001/transient saved"]}
""")
    suite.write_text("""regr:
  build: [{tc: func.smoke}]
  run: [{tc: func.smoke}]
""")
    assert main([str(suite)]) == 0
    assert "transient" in capsys.readouterr().err
    run = next((tools / "out").glob("regr_*/chip:func.smoke"))
    assert not (run / "transient").is_symlink()
    assert (run / "saved").is_file()
    assert (run / "simv").is_symlink()


def test_split_uses_project_fallback_and_local_launchers(suite, tools, monkeypatch):
    monkeypatch.delenv("SIM_TMP")
    monkeypatch.setenv("PROJ_DIR", str(tools))
    suite.write_text("regr: {build: [{rules: default}], run: [{tc: func.smoke}]}")
    assert main([str(suite)]) == 0
    root = next((tools / "sim_tmp").glob("regr_*"))
    for name in ("runverdi", "startverdi"):
        script = root / "chip:func.smoke" / name
        assert script.is_file() and not script.is_symlink()
        assert not (root / "build_001" / name).exists()
    for directory in (root / "chip:func.smoke", root / "build_001"):
        log = directory / "esim.log"
        assert not log.is_symlink()
        assert "Total Elapsed Time" in log.read_text()


@pytest.mark.parametrize(
    ("micros", "expected"),
    [
        (109999, "regr_2026__19_25__22_10"),
        (9999, "regr_2026__19_25__22_00"),
        (79999, "regr_2026__19_25__22_07"),
    ],
)
def test_batch_uses_submission_centiseconds_and_never_reuses_root(
    suite, tools, monkeypatch, micros, expected
):
    import time
    from datetime import datetime

    instant = datetime(2026, 12, 27, 19, 25, 22, micros)
    monkeypatch.setattr(
        time, "time_ns", lambda: int(instant.timestamp() * 1_000_000_000)
    )
    suite.write_text("regr: [{tc: func.reset, repeat: 2}]")
    root = tools / "out" / expected
    for suffix in ("", "_2", "_3"):
        assert main([str(suite)]) == 0
        batch = root.with_name(root.name + suffix)
        assert batch.is_dir()
        logs = list(batch.glob("*/esim.log"))
        assert len(logs) == 2
        assert all(
            "Submission Time: 2026-12-27 19:25:22" in p.read_text() for p in logs
        )


def test_qualified_names_reserve_real_tc_names_across_builds(suite, tools):
    tc = suite.parent / "tests/func/smoke.tc"
    tc.with_name("smoke_2.tc").write_text("{}")
    suite.write_text(f"""regr:
  build:
    - {{name: aaa, rules: default}}
    - {{name: build_001, rules: debug}}
  run:
    - {{tc: func.smoke, build: aaa, repeat: 2}}
    - {{tc: {tc}, build: build_001}}
    - {{tc: chip:func.smoke_2, build: aaa}}
""")
    assert main([str(suite)]) == 0
    batch = next((tools / "out").glob("regr_*"))
    for suffix, group in [
        ("", "build_aaa"),
        ("_3", "build_aaa"),
        ("_4", "build_001"),
        ("_2", "build_aaa"),
    ]:
        directory = batch / f"chip:func.smoke{suffix}"
        assert (directory / "simv").readlink() == Path("..") / group / "simv"
        assert str(directory / "simv.log") in (directory / "result.yaml").read_text()


@pytest.mark.parametrize("names", [("../bad", "ok"), ("aaa", "build_aaa"), ("..", "x")])
def test_unsafe_or_colliding_build_paths_fail_before_execution(suite, tools, names):
    first, second = names
    suite.write_text(f"""regr:
  build:
    - {{name: {first}, rules: default}}
    - {{name: {second}, rules: default}}
  run:
    - {{tc: func.smoke, build: {first}}}
    - {{tc: func.smoke, build: {second}}}
""")
    assert main([str(suite)]) == 2
    assert not (tools / "out").exists()


def test_existing_run_directory_is_never_cleaned(suite, tools):
    (suite.parent / "tests/func/smoke.tc").write_text("""build:
  hooks: {post: ["mkdir ../chip:func.smoke && touch ../chip:func.smoke/keep"]}
""")
    suite.write_text("regr: {build: [{tc: func.smoke}], run: [{tc: func.smoke}]}")
    assert main([str(suite)]) == 2
    assert next((tools / "out").glob("regr_*/chip:func.smoke/keep")).is_file()


def test_list_build_uses_vcs_compatible_output_in_colon_directory(suite, tools):
    suite.write_text("regr: [{tc: func.smoke}]")
    assert main([str(suite)]) == 0
    directory = next((tools / "out").glob("regr_*/chip:func.smoke"))
    commands = yaml.safe_load((directory / "result.yaml").read_text())["commands"]
    build = next(c["argv"] for c in commands if c["node"] == "build")
    assert build[build.index("-o") + 1] == "simv"
    assert commands[-1]["argv"][0] == str(directory / "simv")


def test_simultaneous_submissions_claim_distinct_directories(suite, tools):
    import subprocess
    import sys

    suite.write_text("regr: [{tc: func.smoke}]")
    program = """
import sys, time
from datetime import datetime
from esim.cli import main
instant = int(datetime(2026, 12, 27, 19, 25, 22).timestamp()) * 10**9 + 100_000_000
time.time_ns = lambda: instant
sys.exit(main([sys.argv[1]]))
"""
    jobs = [
        subprocess.Popen([sys.executable, "-c", program, str(suite)]) for _ in range(3)
    ]
    assert [job.wait(timeout=30) for job in jobs] == [0, 0, 0]
    assert {p.name for p in (tools / "out").iterdir()} == {
        "regr_2026__19_25__22_10",
        "regr_2026__19_25__22_10_2",
        "regr_2026__19_25__22_10_3",
    }
