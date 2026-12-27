# Changelog

本项目遵循 Semantic Versioning。所有面向用户的重要变化记录在此文件。

## Unreleased

### Changed
- 仅在 `--debug` 时显示 Log Summary，FAIL 字符画下方展示首条未豁免的错误、仿真目录和失败阶段日志。
- 结果行前显示绿色 PASS 或红色 FAIL 字符画，不加分隔线。在结果路径下方对齐显示提交时间、完成时间和总耗时。失败阶段以 ERROR 级别打印 Phase Aborted。
- 独立 ff 和 esim 的 FF 阶段默认以 INFO 打印 filelist 读取、嵌套展开和源码路径解析过程。

- Hook 字段统一为 `pre` / `post`，兼容读取 `before` / `after`，同一时机混用新旧字段会报错。
- 每个阶段结束后依次显示实际耗时和日志绝对路径，在仿真目录生成 `esim.log`。

- `DV_HOME` 缺失或为空时默认使用当前目录并打印警告。

- 回归批次按本地提交时间命名，编译目录使用组名，运行目录使用完整 TC 名。
- `SIM_TMP` 缺失或为空时发出警告，回退到 `$PROJ_DIR/sim_tmp` 或当前目录下的 `sim_tmp`。
- 仿真工作目录根环境变量由 `DV_TMP` 更名为 `SIM_TMP`，目录布局保持不变。

- 日志运行依赖迁移到带 PEP 561 内联类型的
  `onelogg>=0.1.4,<0.2`，删除重复的本地 `onelog` stub。
- 简化 esim TC/Rules phase hooks：`before`/`after` 直接使用命令列表，
  `continue_on_error` 上移到 hooks 层并同时作用于两个列表。
- 将 demo 中覆盖 two-step TC 全部受支持字段的参考实体统一为
  `complete.tc`，并保留 `complete.yaml` 相对符号链接。

### Added

- 支持 `.regr` 逐次执行、共享编译、产物补链、`-g` 自动分组和 `-f` 统一覆盖 Rules。

- 新增 `esim -d`，等价于 `-r +dump`，支持完整运行和 `-a run`。
- VCS 仿真 PASS 或 FAIL 后均在仿真目录生成 `runverdi` 和 `startverdi`。两者均按需加载本次 FSDB 波形，只有前者指定设计数据库。默认编译参数保持不变。
- esim 默认实时显示各阶段工具和 hook 输出，使用 NOTE 标记起止，`--debug` 增加 FF 跟踪。 退出时仅在 `--debug` 时显示 Log Summary。

- 新增 `esim` CLI，支持 TC/Rules YAML 组合、VCS two-step/three-step、
  hooks、统一日志判定、waiver 合并、stage action 和独立 `check`。
- 新增 `PyYAML>=6.0,<7` 运行依赖，仅使用 safe load/dump 解析配置。
- 新增 VS Code 与 Vim/gVim 编辑器支持，将 `*.tc` 和 `*.rules`
  按标准 YAML 语法高亮。
- ff 与 esim User Guide 现在同时提供 Markdown 和可离线打开的 HTML，
  HTML 从唯一 Markdown 内容源确定性生成，并提供 YAML/Bash 语法高亮、
  代码语言标签、篇章结构和响应式两级章节导航。

## 0.2.0 - 2026-08-03

### Changed

- 最低运行版本提升为 CPython 3.11，正式支持 Linux 和 WSL2。
- 项目和 Python 分发名统一为 `esim`，独立 `ff` 命令保持可用。
- onelog 运行依赖使用 `BottiCelle/onelog` 声明的发行名
  `botticelle-onelog>=0.1,<0.2`。

### Added

- GitHub Actions、Dependabot 和统一的本地质量门禁。
- 完整离线 wheelhouse 构建、校验和与干净环境 smoke test。
- Ruff、Pyright、pre-commit 和 90% branch coverage 门禁。
- 按 public seam 与稳定能力拆分的可选择回归测试。
- Markdown/HTML 本地链接和 fragment 检查命令。
