# esim User Guide

`esim` 是面向 Synopsys VCS 的 EDA 仿真运行器，支持单用例和回归。单用例从一个 TC 入口和
一个 Rules 入口出发，按 Rules→TC→CLI 合并 YAML，在固定仿真目录中执行
ff→build→run，并保存配置、日志、waiver 和结果快照。本指南面向 Linux/WSL2
上的 TC 作者和仿真使用者。

## 第一章 入门与环境 {#getting-started}

### 了解 esim {#overview}

单用例模式运行一个 Effective TC。流程如下。

```text
TC selector + Rules selector
          │
          ▼
YAML include 与配置合并
          │
          ▼
ff → build → run → 日志判定
          │
          ▼
tc.yaml / rules.yaml / result.yaml / 完整日志
```

首版只实现 VCS adapter，支持 two-step 和 three-step。esim 不是 Makefile
或通用任务编排器：TC/Rules 不提供回归列表、任意 cwd、timeout、全局
environment、enabled、prepare、on_failure 或 finalize。

### 安装与环境 {#install}

esim 需要 CPython 3.11+，支持 Linux 和 WSL2。推荐从离线 wheelhouse 安装：

```bash
python3 -m pip install \
  --no-index \
  --find-links ./wheelhouse \
  esim==0.2.0
```

安装后检查：

```bash
esim --help
ff --help
```

运行前设置：

```bash
export DV_HOME=/proj/aaa/dv
export SIM_TMP=/proj/aaa/sim_tmp
```

- `$DV_HOME` 是 TC、Rules、环境脚本和 testbench 的项目根。若 `DV_HOME` 未设置或为空，`esim` 和 `esim check` 使用启动时的当前目录作为 `DV_HOME`，并打印一条包含该绝对路径的 WARNING。该值也用于配置展开、FF、hooks 和仿真工具。 例如在包含 `top/` 的 `dv/` 目录内可直接执行 `esim top:func.demo`。
- 仿真目录根可选。优先使用非空的 `SIM_TMP`。当它未设置或为空时，esim 打印一条 WARNING，指出实际使用的仿真根目录。若 `PROJ_DIR` 非空，使用 `$PROJ_DIR/sim_tmp`，否则使用启动 esim 时工作目录下的 `sim_tmp`。

下文路径中的 `$SIM_TMP` 表示实际使用的根目录。回退不会设置调用方 Shell 的环境变量。

### 项目目录 {#project-layout}

推荐组织方式：

```text
$DV_HOME/
├── dtb_common/
│   ├── env/
│   └── rules/
│       ├── default.rules
│       ├── waive.txt
│       └── exclude.txt
└── xxx/yyy/
    ├── env/
    ├── rules/
    │   ├── coverage.rules
    │   ├── waive.txt
    │   └── exclude.txt
    ├── tb/
    │   └── top.f
    └── tests/
        ├── base.tc
        └── func/smoke.tc
```

waiver 文件位于 `rules/`，不是 `tb/`。`dtb_common` 规则始终生效，入口
TC 所属 DTB 的规则在其后补充。

### 快速开始 {#quick-start}

最常用命令：

```bash
# 逻辑 TC，缺省选择 default Rules
esim xxx.yyy:func.smoke

# 选择 coverage Rules，追加 run 参数
esim xxx.yyy:func.smoke -f coverage -r "+ntb_random_seed=17"

# 使用绝对 TC/Rules
esim /proj/aaa/dv/xxx/yyy/tests/func/smoke.tc \
  -f /proj/aaa/dv/dtb_common/rules/coverage.rules
```

默认完整运行会清理这一个目标仿真目录，重新执行 ff、build 和 run。成功后
检查：

```bash
cat "$SIM_TMP/xxx.yyy/default/func.smoke/result.yaml"
```

### 用例回归 {#regression}

把 `aaa.regr` 放在 `$DV_HOME` 下的 DTB 目录或其子目录。短名 `func.reset`
使用最近一个含 `tests/` 的上级目录作为 DTB。在其他位置可写完整的
`xxx.yyy:func.reset` 或绝对 TC 路径。文件只含一个顶层键 `regr`。

```yaml
regr:
  - {tc: func.smoke}
  - {tc: func.reset, repeat: 10, rules: it}
```

```bash
esim aaa.regr
esim aaa.regr -f coverage
esim aaa.regr -f coverage -g grouped.regr
esim grouped.regr
```

前两条命令分别执行 11 次完整流程。`repeat` 必须是正整数，默认 1。
列表、分离模式和生成模式都先使用命令行 `-f`，其次使用文件中的 `rules`，
最后查找 `default`（优先 `default.rules`）。被覆盖的 Rules 不会加载。

`-g` 或 `--generate` 只分析列表并输出分组摘要，不创建批次目录、不执行工具或抽取种子。
生成文件写入实际生效的 Rules。
输出必须与输入是不同文件，注意链接及文件系统的大小写规则。
只有 Rules 入口、simulator、flow、filelist、ff 和合并后的编译、展开配置
（含参数顺序和 hooks）一致才共享编译。run 参数、seed、日志、waiver 和次数
不影响分组。若两条用例仅运行参数不同，第三条命令生成如下内容。

```yaml
regr:
  build:
    - {name: build_001, tc: func.smoke, rules: coverage}
  run:
    - {tc: func.smoke, build: build_001, repeat: 1}
    - {tc: func.reset, build: build_001, repeat: 10}
```

第四条命令按生成文件中的 coverage 编译一次，依次仿真 11 次。
如执行 `esim grouped.regr -f it`，所有编译组及其运行项都改用 `it`，并重新校验编译兼容性。
单组可省略 `name` 和运行项的 `build`。多组须有唯一名称并显式引用。
编译项可只写 `{rules: coverage}`，此时运行 TC 不能改变 Rules 的编译配置。
运行项继承组 Rules。输入错误或配置已不兼容时退出 2，修正后从原列表重新生成。
编译失败只跳过依赖该组的运行。全部通过退出 0，执行失败退出 1。

回归只接受 `-f`、`-g/--generate` 和 `--debug`。两种运行模式都使用整批的本地提交时间（与日志中的 `Submission Time` 同源）。
批次目录直接建在 `$SIM_TMP` 下。变量为空或未设置时使用 `${PROJ_DIR:-$PWD}/sim_tmp`。
目录格式为 `regr_YYYY__HH_MM__SS_cc`，不含月日。`cc` 截取秒的小数前两位，不足两位补零。
例如 2026 年 19:25:22.109 提交，编译组名为 `aaa`，重复两次的目录如下。

```text
$SIM_TMP/regr_2026__19_25__22_10/
├── build_aaa/
├── xxx.yyy:func.smoke/
└── xxx.yyy:func.smoke_2/
```

批次目录原子创建，重名依次追加 `_2`、`_3`，不会清理旧批次。
只有分离模式有编译目录。组名已有 `build_` 前缀时直接使用，如 `build_001`。
组名不能含路径分隔符或冒号，不能为 `.`、`..`，加前缀后也不能重名。
运行目录使用解析后的完整 TC 名，短名和绝对路径都转换为 `dtb:test`。
同名运行跨组统一编号，首次不加后缀，重复时跳过其他 TC 的原名。
例如存在 `func.smoke_2` 时，第二次 `func.smoke` 使用 `func.smoke_3` 后缀形式。
列表模式在含冒号的目录内用 `vcs -o simv` 编译，避免 VCS 拒绝带冒号的输出参数。

随机种子在同次回归内不重复，覆盖原有
`+ntb_random_seed` 或 `+ntb_random_seed_automatic`。复现时查看对应
`result.yaml` 的 `seed` 和 run 命令，在相同环境和产物下使用相同参数。
日志和输入快照保存在该次运行目录。终端逐次显示结果、种子和目录，最后显示通过数与总数。

分离模式在每组编译成功后记录构建目录的顶层条目。仿真直接调用组内的
`simv`。当次运行和后处理都结束后，即使运行失败，esim 也会在已创建的
运行目录中逐项补上相对软链接，例如 `simv -> ../build_aaa/simv`。
链接包括 `flattened.f`、编译日志、`simv.daidir/`、三步流的 `vlogan.log`
和构建阶段 hook 创建的文件及目录。运行期间的 hook 看不到这些补链。

配置、结果、waiver、运行日志、`esim.log`、当次生成的波形和 Verdi 启动脚本保留在本地。若运行产生同名条目，
esim 保留本地条目并警告。源条目丢失或链接创建失败时也会警告，不改变仿真判定。
**通过链接修改文件或清理目录内容会影响整组运行。** 清理单次运行时只删除该次
运行目录，不要跟随软链接。移动结果时请保留编译目录与运行目录的相对位置。

## 第二章 选择器与配置模型 {#selectors-and-configuration}

### Selector 与搜索 {#selectors}

#### TC selector

位置参数接受：

1. `.tc`/`.yaml` 文件的绝对路径；
2. `<dotted-dtb>:<dotted-test>` 逻辑 selector。

`xxx.yyy:func.smoke` 按顺序搜索：

```text
$DV_HOME/xxx/yyy/tests/func/smoke.tc
$DV_HOME/xxx/yyy/tests/func/smoke.yaml
```

绝对 TC 必须位于 `$DV_HOME/<dtb>/tests/` 结构内。显式相对路径非法。

#### Rules selector

`-f/--rules` 接受 Rules 逻辑名或 `.rules`/`.yaml` 绝对路径；缺省等价于
`-f default`。逻辑名按以下顺序搜索：

```text
$DV_HOME/<dtb>/rules/<name>.rules
$DV_HOME/<dtb>/rules/<name>.yaml
$DV_HOME/dtb_common/rules/<name>.rules
$DV_HOME/dtb_common/rules/<name>.yaml
```

Rules 绝对路径必须位于入口 DTB 或 `dtb_common` 的合法 `rules/` 目录。

### Rules 与 TC schema {#configuration}

`.tc`、`.rules` 和 `.yaml` 都是标准 YAML。文件路径决定角色；源文件不要用
`type` 或 `name` 声明身份。

需要一份复杂、覆盖 two-step TC 全部受支持字段的参考时，查看
[`tests/fixtures/esim-demo-project/dv/xxx/yyy/tests/features/complete.tc`](../../tests/fixtures/esim-demo-project/dv/xxx/yyy/tests/features/complete.tc)。
同目录的 `complete.yaml` 是指向它的兼容符号链接。Rules-only 字段和
three-step-only 字段不属于该 TC。

#### 共享字段

| 字段 | 类型 | 作用 |
|---|---|---|
| `include` | `list[str]` | 按顺序组合其他配置片段 |
| `description` | 非空字符串 | 只采用 CLI 入口文件的值 |
| `tags` | `list[str]` | 按合并顺序追加并稳定去重 |
| `ff` | phase mapping | filelist 展平阶段 |
| `build` | build mapping | two-step 或 three-step build |
| `run` | phase mapping | 仿真运行阶段 |

#### Rules-only 字段

| 字段 | 类型 | 要求 |
|---|---|---|
| `filelist` | path string | 整个有效配置必须恰好声明一次 |
| `simulator` | enum | 首版只接受小写 `vcs` |
| `flow` | enum | 小写 `two-step` 或 `three-step` |

多个 Rules 可以重复声明相同 simulator/flow；冲突值报错。filelist 即使展开
后相同也不能多次声明。Rules 不能声明 `owner`。

#### TC-only 字段

`owner` 是可选的非空单行字符串，只采用入口 TC 的值。TC 不能声明
`filelist`、`simulator` 或 `flow`。

`tags` 建议主要写在 TC；Rules 只标记 `vcs`、`coverage` 等有意义的执行
特征。未知字段会被忽略，终端打印 WARNING，并以来源路径和字段路径记录到
`result.yaml.ignored_fields`；已知字段放错角色或 flow 则直接报错。

### include 与合并 {#include-merge}

include 即使只有一个文件也必须写成列表：

```yaml
include:
  - ../base.tc
  - ./fragments/feature.yaml
```

- TC 和 Rules 可以 include 对方或同类片段。
- include 必须写带 `.tc`、`.rules` 或 `.yaml` 后缀的精确路径。
- 相对路径以声明 include 的 YAML 文件目录为基准。
- 支持 `$NAME`/`${NAME}` 递归展开；缺失、空值和循环引用报错。
- 不支持 shell default、命令替换、反引号、tilde 或 glob。
- include 图按列表顺序深度优先后序合并。
- 活动链重复是循环；菱形重复只合并第一次并记录诊断。

完整优先级从低到高：

```text
较早 Rules includes
→ 较晚 Rules includes
→ 入口 Rules
→ 较早 TC includes
→ 较晚 TC includes
→ 入口 TC
→ CLI 阶段参数
```

phase args 和 pre/post 命令列表依次追加并保留重复；tags 追加后稳定去重；
phase 的 `hooks.continue_on_error` 由后层显式值覆盖，缺省为 `false`。

## 第三章 仿真流程 {#simulation-flow}

### 终端输出 {#terminal-output}

每次完整运行、keep 或单阶段执行都会在仿真目录重新生成 `esim.log`，只记录 esim 自身的日志消息。工具与 hook 输出分别保存在各阶段日志中。同一 hook 组的多条 shell 命令按执行顺序合并标准输出和错误输出。`esim check` 向 `esim.log` 追加本次记录，文件缺失时自动创建。日志在锁定并准备好仿真目录后开始记录，包括此后发生的配置错误。

默认运行时，esim 在每个实际执行的工具和非空 hook 组开始时用 NOTE 打印 `[阶段名] Phase Start`。成功时用 NOTE 打印 `[阶段名] Phase Complete`，命令失败或日志检查未通过时用 ERROR 打印 `[阶段名] Phase Aborted`。每条阶段标记都显示 `[HH:MM:SS]` 时间戳，同一秒内也完整显示。相邻阶段之间空一行。
工具和 hook 的标准输出与错误输出在收到时原样显示，工具内部缓冲可能延迟显示。
FF 默认以 INFO 显示输入文件、filelist 读取与嵌套展开、源码路径解析和展平结果。
每条 Phase Complete 或 Phase Aborted 后先用 INFO 打印该阶段的实际耗时（如 `[BUILD.PRE] Elapsed Time: 1.234 s`，包含等待时间），再用 INFO 显示该阶段日志的绝对路径，例如 `[BUILD.PRE] Log: /path/to/pre_build.log`，再空一行进入下一阶段。失败时仍显示当前阶段的结束标记，跳过的阶段没有标记。
esim 和 `esim check` 在结果行前显示字符画，彩色终端中 PASS 为绿色，FAIL 为红色。路径下方依次显示提交时间（`Submission Time`）、完成时间（`Completion Time`）和总耗时（`Total Elapsed Time`），并以 INFO 级别写入 `esim.log`。前两项采用本地时间 `YYYY-MM-DD HH:MM:SS`，总耗时以秒为单位，保留三位小数，包含配置准备和阶段间等待。`esim check` 不打印这三项。PASS 字符画下方用 `Path: <仿真目录>` 显示路径。NOT_RUN 不显示字符画，保留原有状态行。

FAIL 字符画下方依次显示 First Error、仿真目录绝对路径（Path）和失败阶段日志绝对路径（Log）。首条未豁免的错误附带日志行号和缩进的上下文，最多显示 12 行。若命令失败但未匹配到错误，显示 FF 诊断或命令退出码。

esim 和 `esim check` 默认隐藏 Log Summary，仅在使用 `--debug` 时在末尾打印一次 Log Summary，统计 onelog 各级别消息。直接转发的工具和 hook 输出不计入汇总。

安装时需要 `onelogg>=0.1.4,<0.2`。

### two-step 配置 {#two-step}

Rules 示例：

```yaml
description: VCS default build rules
tags: [vcs]

include:
  - ./common.rules

filelist: $DV_HOME/xxx/yyy/tb/top.f
simulator: vcs
flow: two-step

ff:
  args:
    - -d FPGA USE_DDR

build:
  args:
    - -full64 -sverilog -top top_tb
  hooks:
    post:
      - python $DV_HOME/xxx/yyy/tb/check_build.py

run:
  args:
    - +UVM_VERBOSITY=UVM_MEDIUM
```

TC 示例：

```yaml
description: Basic smoke testcase
owner: dv-team
tags: [smoke, func]

include:
  - ../base.tc

build:
  args:
    - +define+SMOKE_TEST

run:
  args:
    - +UVM_TESTNAME=smoke_test +ntb_random_seed=1
```

two-step 只允许直接的 `build.args` 和 build hooks；出现
`build.analyze`/`build.elaborate`，即使是空映射也报错。

### three-step 配置 {#three-step}

```yaml
filelist: $DV_HOME/xxx/yyy/tb/top.f
simulator: vcs
flow: three-step

build:
  hooks:
    pre:
      - echo build-ready
  analyze:
    args:
      - -full64 -sverilog
  elaborate:
    args:
      - -full64 top_tb

run:
  args:
    - +UVM_TESTNAME=smoke_test
```

three-step 不允许直接 `build.args`。执行顺序固定为：

```text
build.pre
→ analyze.pre → analyze → analyze log check → analyze.post
→ elaborate.pre → elaborate → elaborate log check → elaborate.post
→ build.post
```

任一用户 hook、主命令或日志检查失败都会截断其后用户节点；esim 自身的
cleanup 仍会保存结果和释放资源。

### CLI 阶段参数与 args {#arguments}

| flow | `-b` | `-e` | `-r` |
|---|---|---|---|
| `two-step` | `build.args` | 非法 | `run.args` |
| `three-step` | `build.analyze.args` | `build.elaborate.args` | `run.args` |

每个选项可重复，每次接收一个 POSIX argv fragment：

```bash
esim xxx.yyy:func.smoke \
  -b "-full64 -debug_access+all" \
  -r "+ntb_random_seed=7 +UVM_VERBOSITY=UVM_HIGH"
```

- args 必须是字符串列表；每个字符串可以包含多个参数。
- fragments 合并后使用 POSIX `shlex` 分词并直接构造 argv，不经过 shell。
- `&&`、`;`、`|` 在 args 中只是普通 token。
- token 支持 `$NAME`/`${NAME}` 递归展开；引号只分组，不抑制展开。
- args 中 `$$` 产生一个字面量 `$`。
- 非字符串、不配对 quoting、shell default、命令替换、tilde 和 glob 非法。
- `ff.args` 首版只开放 `-d/--define`；ff 输入、输出、日志和 debug 由 esim
  管理，不能在 YAML 中覆盖。

### Phase hooks {#hooks}

ff、two-step build、three-step 外层 build、analyze、elaborate 和 run 均可配置：

```yaml
run:
  hooks:
    pre:
      - source $DV_HOME/xxx/yyy/env/setup.sh && echo ready
      - csh -f -c 'source setup.csh; ./prepare.csh'
    post:
      - python post_process.py --mode check
    continue_on_error: false
```

- `hooks` 是可选 mapping，空 mapping 合法。
- 同一 hooks 节点中，同一时机只能配置一个字段名，重复指定新旧名称会报错。
- `pre`/`post` 必须是字符串列表，不能使用标量简写。
- 每条 command 必须是非空单行字符串。
- 每条 command 在仿真目录中由独立的
  `/bin/bash -o pipefail -c <command>` 执行。
- 同一 hook 的 commands 不共享 `cd`、export 或 shell function。
- 需要 csh/zsh 时在 command 中显式调用，或执行带 shebang 的脚本。
- phase 级 `continue_on_error: true` 同时作用于 pre/post，只会继续当前列表的剩余命令；hook 最终仍失败，
  不进入后续节点。Command failure 不能被 waiver 放过。
- 合并后没有 command 的 hook 不执行，也不产生空日志。

## 第四章 Workspace、缓存与 VCS {#workspace-cache-vcs}

### 仿真目录与锁 {#simulation-directory}

单个 TC 的目标目录如下。批量运行的目录见第一章「用例回归」。

```text
$SIM_TMP/<dotted-dtb-key>/<rules-file-stem>/<dotted-test-key>/
```

例如：

```text
$SIM_TMP/xxx.yyy/default/func.smoke/
```

所有命令都以该目录为工作目录。YAML 不能覆盖 cwd；args/commands 中的相对
路径自然相对此目录解释。

esim 在清理、缓存读取或写入之前获取目标目录的非等待式内核锁。锁冲突时
立即退出 2；锁文件存在本身不代表锁仍有效。主运行和 `esim check` 使用同一
把锁。

### 完整运行、keep 与 Stage action {#cache-actions}

#### 默认与 keep

- 默认完整运行只删除精确目标仿真目录，然后重建。
- `-k/--keep` 保留 simulator cache/build artifacts，但仍完整执行
  ff→build→run，并重写快照、waiver 和本次日志。
- keep 不表示自动 cache hit；首版不计算 HDL fingerprint，也不跳过阶段。

#### build action

```bash
esim xxx.yyy:func.smoke -a build -b "-debug_access+all"
```

- 隐含 `--keep`，复用兼容且可读的 `flattened.f`，只重做 build。
- two-step 只允许 `-b`；three-step 允许 `-b/-e`；`-r` 和 `-d` 非法。
- build 成功后 status 为 `NOT_RUN`，CLI 返回 0，并保留既有主仿真日志。

#### run action

```bash
esim xxx.yyy:func.smoke -a run -r "+ntb_random_seed=18"
```

- 要求 ff/filelist/build 上游配置兼容且 simulator build artifact 有效。
- 阶段参数只允许 `-r` 和 `-d`，只执行 run，并得到 PASS 或 FAIL。

Stage action 会重新解析当前 TC/Rules，并在兼容性校验成功后更新快照。esim
不 hash HDL、header 或 `-y` library；选择 action 即表示用户确认未执行的
上游源码依赖没有变化。

### VCS 命令与受管产物 {#vcs}

two-step：

```text
vcs -f <absolute-flattened.f> <merged-build-argv> \
    -o <absolute-simv> -l <absolute-vcs.log>

<absolute-simv> <merged-run-argv> -l <absolute-simv.log>
```

three-step：

```text
vlogan -f <absolute-flattened.f> <merged-analyze-argv> \
       -l <absolute-vlogan.log>

vcs <merged-elaborate-argv> -o <absolute-simv> \
    -l <absolute-vcs.log>

<absolute-simv> <merged-run-argv> -l <absolute-simv.log>
```

esim 在进程内调用共享 ff engine，固定生成 `flattened.f` 和 `ff.log`。VCS
若当前目录名含冒号，编译或展开使用当前工作目录下的 `-o simv`。
build artifact 固定为 `simv` 及其关联目录。用户 args 中出现会覆盖受管输入、
输出或日志的 `-f/-o/-l` 时执行前退出 2。

## 第五章 日志、结果与排错 {#logs-results-troubleshooting}

### 日志、finding 与 waiver {#logging-waivers}

| 节点 | 日志 |
|---|---|
| esim 自身 | `esim.log` |
| ff | `ff.log` |
| three-step analyze | `vlogan.log` |
| two-step build / three-step elaborate | `vcs.log` |
| run | `simv.log` |
| hook pre / post | `pre_<phase>.log` / `post_<phase>.log` |

同一 hook 的 commands 依次写入同一日志。受管日志每次覆盖、不追加；没有
执行的 hook 不生成空日志。

日志 checker 逐行、不区分大小写搜索 `fail`/`error` 子串，包括单词内部；
工具日志还叠加 VCS/ff 专用规则。同一行命中多条规则只产生一个 finding，但
保留全部原因。任一未放过 finding 使节点失败。进程非零退出是独立的
Command failure，不能被文本 waiver 放过。

waiver 来源依次为：

1. esim built-in（首版为空）；
2. `$DV_HOME/dtb_common/rules/`；
3. 入口 TC 所属 `$DV_HOME/<dtb>/rules/`。

每行一条规则：

- 空行、`#` 和 `//` 整行注释忽略；不支持行尾注释。
- `waive.txt` 使用区分大小写的 shell glob，对整行匹配。
- `exclude.txt` 使用区分大小写的 regex search，可显式写 `(?i)`。
- 所有 glob/regex 在执行命令前统一严格校验，并一次报告全部非法模式。
- include 文件所在 DTB 不增加 waiver 来源。

仿真目录中总是生成本次实际使用的 `waive.txt` 和 `exclude.txt`。非空来源块
带 `// source: <absolute-path>`，保留来源顺序、规则顺序和重复项。

### 快照与结果 {#snapshots}

第一个用户 hook 之前生成：

- `rules.yaml`：Resolved Rules；
- `tc.yaml`：包含 CLI 最终参数的 Effective TC。

两者删除 include，只保存合并后的已知有效字段和规范化绝对路径，并分别用
`source` 记录入口和实际 merge order。`rules.yaml.name`、`tc.yaml.name` 来自
CLI 入口文件 stem，不读取源 YAML 的 name。

`result.yaml` 是可原子更新的动态结果，至少记录：

- `status`: `PASS`、`FAIL` 或 `NOT_RUN`；
- 本次 action；
- 实际阶段/hook、命令退出码和日志；
- findings、waiver 命中和 `ignored_fields`。

主要可审计产物：

```text
rules.yaml  tc.yaml  result.yaml
waive.txt  exclude.txt
esim.log  flattened.f  ff.log  vcs.log  vlogan.log  simv.log
pre_<phase>.log  post_<phase>.log
```

### 用 Verdi 查看本次波形 {#runverdi}

如果测试平台使用 `$test$plusargs("dump")` 控制波形输出，可以在完整运行或单独仿真时使用 `-d`。

```bash
esim xxx.yyy:func.smoke -d
esim xxx.yyy:func.smoke -a run -d
```

每个 `-d` 等价于同位置的 `-r +dump`，无需参数。默认不追加 `+dump`。
波形格式、文件名和所需辅助文件由测试平台决定。`ff -d` 仍用于定义宏。

VCS 的 `simv` 返回后，仿真目录中会生成两个可独立执行的脚本。

| 命令 | 有本次波形 | 无本次波形 |
| --- | --- | --- |
| `./runverdi` | 加载设计和波形 | 只加载设计 |
| `./startverdi` | 只传入波形 | 直接执行 `verdi` |

请确保 `verdi` 在 PATH 中。只有 `runverdi` 要求编译生成带 KDB 的 `simv.daidir`。如需波形请按测试平台要求开启 FSDB dump。
esim 默认不加 `-kdb`。需要时可在 two-step 使用 `-b "-kdb"`，
在 three-step 使用 `-b "-kdb" -e "-kdb"`。已有 Rules 提供该参数时无需重复添加。

回归时，在 Rules 或 TC 的 `run.args` 中添加 `+dump` 来请求波形，在 Rules 中配置所需的 `-kdb`。
分离模式请等运行和后处理结束，`simv.daidir` 软链接就绪后再从对应运行目录启动 Verdi。例如：

```bash
cd "$SIM_TMP/regr_2026__19_25__22_10/xxx.yyy:func.smoke"
./runverdi     # 加载设计和本次波形
# 或执行 ./startverdi 只查看本次波形
```

完整运行、`--keep` 和 `-a run` 都会在 simv 返回后、run.post 前更新脚本，
包括仿真 FAIL 的情况。两个脚本都用 `-ssf` 加载本次仿真在目录顶层
新增或修改的所有普通 `*.fsdb` 文件，按文件名排序，跳过未变化的旧文件。
脚本会跳过已移走的波形。没有可加载的波形时，两个脚本都省略 `-ssf`。
若缺少设计目录 `simv.daidir`，只有 `runverdi` 会报错并退出 1。
仅编译、编译失败、run.pre 阻断和 `esim check` 不生成新脚本。

### 独立日志重检 {#recheck}

更新 waiver 后可以只重判既有仿真主日志：

```bash
esim check /proj/aaa/sim_tmp/xxx.yyy/default/func.smoke
```

`check` 获取同一把锁，重新读取快照、合并 waiver，并且只重检 adapter 指定
的主日志；VCS 为 `simv.log`。它不执行 ff、hook、compiler、elaborator 或
simulator。

已记录的 run 非零退出仍导致 FAIL。主日志缺失时只打印 warning、保持当前
result 状态并返回 0；不会拿 build/hook 日志代替仿真结论。

### 错误与退出码 {#errors}

#### 主命令

| 退出码 | 含义 |
|---|---|
| `0` | 完整运行 PASS，或 build action 成功 |
| `1` | 执行后的 Command failure 或未放过 finding |
| `2` | CLI、selector、YAML、schema、路径、waiver、缓存或锁等输入错误 |
| `3` | esim 内部程序错误 |

#### `esim check`

| 退出码 | 含义 |
|---|---|
| `0` | 未判定为 FAIL；可能 PASS，也可能主日志缺失且状态保持 |
| `1` | 未放过 finding，或已有 run 非零退出 |
| `2` | 仿真目录、快照、waiver 或 CLI 输入错误 |
| `3` | esim 内部程序错误 |

调用方要区分 PASS 与 NOT_RUN 时必须读取 `result.yaml`，不能只看退出码 0。

执行前错误优先检查：

1. TC/Rules selector 是否为逻辑名或合法绝对路径；
2. YAML 顶层及结构字段类型是否正确；
3. 已知字段是否放在正确角色和 flow；
4. include/filelist 环境变量、后缀和可读性；
5. filelist 是否恰好声明一次，simulator/flow 是否存在且一致；
6. args quoting 和 adapter 保留参数；
7. waiver glob/regex；
8. Stage action 所需缓存和上游兼容性。

## 第六章 参考 {#reference-chapter}

### 配置速查 {#reference}

| 任务 | 命令或位置 |
|---|---|
| 默认运行 | `esim xxx.yyy:func.smoke` |
| 选择 Rules | `-f coverage` |
| two-step build 参数 | `-b FRAGMENT` |
| three-step analyze/elaborate 参数 | `-b FRAGMENT -e FRAGMENT` |
| run 参数 | `-r FRAGMENT` |
| 请求输出波形 | `-d`，等价于 `-r +dump` |
| 保留 cache 的完整运行 | `-k` |
| 只做 build/run | `-a build` / `-a run` |
| 只重检主日志 | `esim check <absolute-sim-dir>` |
| TC | `$DV_HOME/<dtb>/tests/**/*.tc|yaml` |
| Rules | `$DV_HOME/<dtb>/rules/*.rules|yaml` 或 `dtb_common/rules/` |
| waiver | 两层 `rules/waive.txt`、`exclude.txt` |
| 生成分组 | `esim aaa.regr -f coverage -g grouped.regr` |
| 回归运行目录 | `$SIM_TMP/regr_YYYY__HH_MM__SS_cc/<dtb-key>:<test-key>/` |
| 单跑目录 | `$SIM_TMP/<dtb-key>/<rules-key>/<test-key>/` |

filelist 规则见 [ff User Guide](ff-user-guide.md)。`.tc`/`.rules` 的 VS Code 和
Vim/gVim 文件关联见 [编辑器支持](../../tools/editors/README.md)。
