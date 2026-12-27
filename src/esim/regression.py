from __future__ import annotations

import os
import random
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import cast

import yaml

from esim.application import EsimApplication, ResolvedCase
from esim.errors import InputError
from esim.model import Action, ResolvedRules, RunRequest, RunStatus
from esim.workspace import BuildArtifacts


@dataclass(frozen=True)
class Case:
    tc: str
    rules: str
    repeat: int
    resolved: ResolvedCase

    @property
    def qualified_name(self) -> str:
        identity = self.resolved.located.identity
        return f"{identity.dtb_key}:{identity.test_key}"


def _key(config: ResolvedRules) -> tuple[object, ...]:
    return (
        config.entry_rules,
        config.simulator,
        config.flow,
        config.filelist,
        config.ff,
        config.build,
    )


def _selector(source: Path, tc: str) -> str:
    if ":" in tc or Path(tc).is_absolute():
        return tc
    home = Path(os.environ.get("DV_HOME", "")).absolute()
    for parent in source.absolute().parents:
        if parent == home or not parent.is_relative_to(home):
            break
        if (parent / "tests").is_dir():
            return ".".join(parent.relative_to(home).parts) + ":" + tc
    raise InputError(f"cannot infer DTB for {tc} from {source}, use dtb:test")


def _flow(**fields: object) -> str:
    return "    - " + yaml.safe_dump(
        fields,
        default_flow_style=True,
        sort_keys=False,
        width=2**31 - 1,
        allow_unicode=True,
    )


def _generate(source: Path, output: Path, cases: list[Case]) -> None:
    if output.exists() and source.samefile(output):
        raise InputError("generation input and output must be different files")
    groups: dict[tuple[object, ...], str] = {}
    builds: list[str] = []
    runs: list[str] = []
    counts: dict[str, int] = {}
    same_directory = source.parent.samefile(output.parent)
    for case in cases:
        tc = case.tc if same_directory else _selector(source, case.tc)
        key = _key(case.resolved.compiled.effective_tc)
        if key not in groups:
            groups[key] = f"build_{len(groups) + 1:03d}"
            builds.append(_flow(name=groups[key], tc=tc, rules=case.rules))
        counts[groups[key]] = counts.get(groups[key], 0) + case.repeat
        runs.append(_flow(tc=tc, build=groups[key], repeat=case.repeat))
    output.write_text(
        "regr:\n  build:\n" + "".join(builds) + "  run:\n" + "".join(runs),
        encoding="utf-8",
    )
    for name, count in counts.items():
        print(f"{name}: {count} runs")
    print(
        f"{len(cases)} entries, {len(groups)} builds, "
        f"{sum(c.repeat for c in cases)} runs -> {output}"
    )


def _load(source: Path) -> object:
    text = source.read_text(encoding="utf-8")
    root = yaml.SafeLoader(text).get_single_node()
    if root is None:
        raise InputError("empty regression")
    pending = [root]
    seen: set[yaml.Node] = set()
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        if isinstance(node, yaml.MappingNode):
            keys: set[str] = set()
            for key, child in node.value:
                if (
                    not isinstance(key, yaml.ScalarNode)
                    or key.tag != "tag:yaml.org,2002:str"
                    or key.value in keys
                ):
                    raise InputError(f"invalid or duplicate key at {key.start_mark}")
                keys.add(key.value)
                pending.append(child)
        elif isinstance(node, yaml.SequenceNode):
            pending.extend(node.value)
    return cast(object, yaml.safe_load(text))


def _mapping(value: object, allowed: set[str]) -> dict[str, object]:
    if not isinstance(value, dict) or not value:
        raise InputError(f"expected nonempty mapping with fields {sorted(allowed)}")
    row = cast(dict[str, object], value)
    unknown = row.keys() - allowed
    if unknown:
        raise InputError(f"unknown regression fields: {unknown}")
    return row


def _rows(value: object, allowed: set[str]) -> list[dict[str, object]]:
    if not isinstance(value, list) or not value:
        raise InputError("expected nonempty regression list")
    rows = [_mapping(item, allowed) for item in cast(list[object], value)]
    for row in rows:
        for field, item in row.items():
            if field == "repeat":
                if type(item) is not int or item < 1:
                    raise InputError("repeat must be a positive integer")
            elif (
                not isinstance(item, str) or not item.strip() or not item.isprintable()
            ):
                raise InputError(f"{field} must be a nonempty single-line string")
    return rows


def _parse(
    app: EsimApplication, source: Path, override: str | None
) -> tuple[dict[str, Case], list[tuple[str, Case]]]:
    data = _mapping(_load(source), {"regr"})["regr"]

    def resolve(row: dict[str, object], rules: str) -> Case:
        if "tc" not in row:
            raise InputError("missing tc")
        rules = override or rules
        tc = str(row["tc"])
        resolved = app.resolve_case(RunRequest(_selector(source, tc), rules))
        return Case(tc, rules, cast(int, row.get("repeat", 1)), resolved)

    if isinstance(data, list):
        rows = _rows(cast(list[object], data), {"tc", "rules", "repeat"})
        return {}, [
            ("", resolve(row, str(row.get("rules", "default")))) for row in rows
        ]

    split = _mapping(data, {"build", "run"})
    specs = _rows(split.get("build"), {"tc", "name", "rules"})
    by_name: dict[str, dict[str, object]] = {}
    for spec in specs:
        name = str(spec.get("name", "build_001"))
        if (len(specs) > 1 and "name" not in spec) or name in by_name:
            raise InputError("multiple builds require unique explicit names")
        if "tc" not in spec and "rules" not in spec:
            raise InputError(f"{name} requires tc or rules")
        by_name[name] = spec
    runs: list[tuple[str, Case]] = []
    builds: dict[str, Case] = {}
    for row in _rows(split.get("run"), {"tc", "build", "repeat"}):
        name = str(row.get("build", next(iter(by_name)) if len(specs) == 1 else ""))
        if name not in by_name:
            raise InputError(f"missing or unknown build reference: {name}")
        spec = by_name[name]
        rules = str(spec.get("rules", "default"))
        case = resolve(row, rules)
        if name not in builds:
            builds[name] = resolve(spec, rules) if "tc" in spec else case
        baseline = builds[name].resolved.compiled
        config = baseline.effective_tc if "tc" in spec else baseline.resolved_rules
        if _key(config) != _key(case.resolved.compiled.effective_tc):
            raise InputError(f"{case.tc} incompatible with {name}, regenerate with -g")
        runs.append((name, case))
    if by_name.keys() != builds.keys():
        raise InputError("unreferenced regression build")
    return {name: builds[name] for name in by_name}, runs


def regression(
    app: EsimApplication,
    source: Path,
    output: Path | None,
    override: str | None,
    submission: datetime,
) -> int:
    try:
        if override is not None and not override.strip():
            raise InputError("empty -f Rules selector")
        builds, runs = _parse(app, source, override)
        if output:
            if builds:
                raise InputError("--generate requires list mode")
            _generate(source, output, [case for _, case in runs])
            return 0
        return _execute(app, builds, runs, submission)
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        raise InputError(f"{source}: {error}") from error


def _execute(
    app: EsimApplication,
    builds: dict[str, Case],
    runs: list[tuple[str, Case]],
    submission: datetime,
) -> int:
    total = sum(case.repeat for _, case in runs)
    if total > 2**31 - 1:
        raise InputError("too many runs for distinct VCS seeds")
    build_names: dict[str, str] = {}
    for name in builds:
        if name in {".", ".."} or any(char in name for char in "/\\:"):
            raise InputError(f"unsafe build name: {name}")
        build_names[name] = name if name.startswith("build_") else f"build_{name}"
    if len(set(build_names.values())) != len(build_names):
        raise InputError("build names must map to distinct directories")
    rng = random.SystemRandom()
    seeds: set[int] = set()
    parent = app.regression_root()
    parent.mkdir(parents=True, exist_ok=True)
    base = f"regr_{submission:%Y__%H_%M__%S}_{submission.microsecond // 10_000:02d}"
    root = parent / base
    number = 1
    while True:
        try:
            root.mkdir(mode=0o700)
            break
        except FileExistsError:
            number += 1
            root = parent / f"{base}_{number}"
    print(f"Regression: {root}")
    artifacts: dict[str, BuildArtifacts] = {}
    for name, case in builds.items():
        directory = root / build_names[name]
        outcome = app.run_case(case.resolved, directory, Action.BUILD)
        if outcome.status is not RunStatus.FAIL:
            artifacts[name] = BuildArtifacts.capture(directory)
        print(f"{name}: {'OK' if name in artifacts else 'FAIL'} {directory}")
    reserved = {case.qualified_name for _, case in runs}
    counts: dict[str, int] = {}
    index = passed = 0
    for name, case in runs:
        for _ in range(case.repeat):
            index += 1
            if builds and name not in artifacts:
                print(f"SKIP {index} {case.tc}: {name} failed")
                continue
            tc = case.qualified_name
            occurrence = counts.get(tc, 0) + 1
            while occurrence > 1 and f"{tc}_{occurrence}" in reserved:
                occurrence += 1
            counts[tc] = occurrence
            directory = root / (tc if occurrence == 1 else f"{tc}_{occurrence}")
            seed = rng.randrange(1, 2**31)
            while seed in seeds:
                seed = rng.randrange(1, 2**31)
            seeds.add(seed)
            result = app.run_case(
                case.resolved,
                directory,
                Action.RUN if builds else Action.FULL,
                seed=seed,
                build=artifacts.get(name),
            )
            passed += result.status is RunStatus.PASS
            print(f"{result.status.value} {case.tc} seed={seed} {directory}")
    print(f"{passed}/{total} passed")
    return int(passed != total)
