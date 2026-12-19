---
name: w1-workflow
description: >-
  embedded-agent 的薄编排层，用于在当前 workspace 中发现工程、选择 build/flash/debug/observe
  后端、串联 .embedded-agent/state.json，并聚合底层 skill 的结果。
  当用户明确输入以下命令之一："一键构建烧录"、"自动诊断"、"串起 build -> flash -> debug -> observe" 或显式调用 /w1-workflow 时触发。
  首次接入新 MCU 工程时用于「初始化配置」「检查还缺什么环境参数」，build 前会自动做前置体检并给出待问清单。
argument-hint: "[plan|build|build-flash|build-debug|observe|verify-hardware|generate-firmware [--compile]|diagnose|init|preflight] ..."
---

# w1-workflow · 流程编排

> 阶段 W1 · 流程编排

本 skill 不重复实现底层逻辑，只做发现、选择、串联和聚合。

支持 **c1-keil** / **c1-gcc** / **c1-eide** / **c1-aw313** 四种构建后端，以及 **c2-jlink** / **c2-openocd** / **c2-probe-rs** 三种 flash/debug/observe 后端；**c2-jieli-isd** 是杰理 AW31N 专用的 USB 烧录后端，仅提供 flash 能力。

AW313 组合：`build-flash` 走 `c1-aw313`（编译 + 生成镜像 + 打包固件）→ `c2-jieli-isd`（只烧录），经 `state.json` 的 `last_build.flash_file` 传递 `sdk.elf`；`preferred_build` 为 `auto` 时靠根 Makefile + `tools/utils/make.exe` + `apps/app/post_build` 自动发现该工程。

`observe` 阶段当前会给出 `c2-jlink:rtt`、`c2-jlink:swo`、`c2-openocd:semihosting`、`c2-openocd:itm`、`c2-probe-rs:rtt` 这几类候选观测后端。

## 命令

```bash
# 首次接入工程：生成配置骨架（--dry-run 只预览）
python <skill-dir>/scripts/workflow_init.py --workspace <workspace> --dry-run --json
python <skill-dir>/scripts/workflow_init.py --workspace <workspace> --json

# 只读体检：列出还缺什么
python <skill-dir>/scripts/workflow_preflight.py --workspace <workspace> --action build-flash --json

python <skill-dir>/scripts/workflow_plan.py --json
python <skill-dir>/scripts/workflow_run.py plan --json
python <skill-dir>/scripts/workflow_run.py build --json
python <skill-dir>/scripts/workflow_run.py build-flash --json          # 只构建并停在烧录前确认闸门
python <skill-dir>/scripts/workflow_run.py build-flash --confirm --json  # 已确认：通过闸门并烧录
python <skill-dir>/scripts/workflow_run.py build-debug --json
python <skill-dir>/scripts/workflow_run.py observe --json
python <skill-dir>/scripts/workflow_run.py verify-hardware --json
python <skill-dir>/scripts/workflow_run.py generate-firmware --json
python <skill-dir>/scripts/workflow_run.py diagnose --json
```

## 初始化与前置体检

**全量安装 skill 不等于知道本机环境**：安装包里只有脚本，工具链路径、芯片型号都在本机，且 `config.json` / `.embedded-agent/` 均不进版本库。因此 `build` / `build-flash` / `build-debug` 执行前会强制做一次只读前置体检（`workflow_preflight.py`）。

- 检查项：工程能否唯一定位 → 构建/烧录/调试后端是否确定 → 工具 exe 能否解析且文件真实存在 → `device` / `chip` / `board` / `preset` / `config` 等必填参数是否齐全。
- 按 action 分级：`build` 只查构建后端，`build-flash` 才查烧录后端，`build-debug` 才查调试后端。`plan` / `diagnose` / `observe` / `verify-hardware` 是只读动作，不拦截。`generate-firmware` 串联 B 阶段（b1 骨架 → b2 驱动桩 → b3 校验），工程目录固定为 workspace 下的 `firmware/`；
加 `--compile` 时 b3 会追加真实编译联调（需工具链与 HAL 就绪，未配置时该步优雅降级）。
- 工具路径解析顺序：`skill/config.json` → 系统 `PATH` → 常见安装路径；疑似同名误命中（如 JDK 自带的 `JLink.exe`）只告警、不采信。
- 缺项时**不启动编译**，返回 `status=error` + `error.code=config_required` + `details.missing[]`，每项含 `question`（要问开发者的话）、`target_file`（写到哪）、`reason`。补 `--no-preflight` 可跳过（老工程 / CI）。
- `workflow_init.py` 复用同一份体检结果，只写入已可靠探明的项（工程路径、首选后端、通过校验的工具路径），**不覆盖已有值**；芯片型号等一律留空交给人确认。`--dry-run` 不落盘。

## 配置询问协议（AI 会话层必读）

脚本运行在纯 JSON 契约下，**没有交互式输入能力**；「显式问开发者」的执行者是 AI 会话层，体检结果只是问的清单。

1. 收到 `config_required` 时，**按 `details.missing[]` 的顺序逐项向开发者提问**，一次问齐，不要失败一次问一个。
2. `kind=chip_param` 的项（芯片型号、板级组合、烧录地址）**禁止代猜、禁止填示例值**；`kind=tool_exe` 的项可先给出本机探测到的候选路径让开发者确认，疑似误命中必须明确提示。
3. 把确认后的值写入 `missing[].target_file`：工具路径 → `<skills>/<skill>/config.json`；工程/芯片参数 → `<workspace>/.embedded-agent/config.json`。
4. 补齐后重跑原命令，前置体检通过才会真正开始编译。
5. 开发者明确表示"这是已配置好的老工程"时，才建议 `--no-preflight`，不要主动推荐。

## build-flash 两段式确认

`build-flash` 分成两段执行，烧录前必须人工确认：

1. 不带 `--confirm`：完成构建并按需做 ELF 尺寸分析，返回 `status=needs_confirm`、`error.code=confirmation_required`，`details.size` 给出 `flash_percent` / `ram_percent` / `exceeded`，**不调用烧录**。
2. 带 `--confirm`：重新构建（增量）后烧录，并把 `--force` 透传给烧录后端；后端仍会执行自己的探针预检。

烧录前还会做产物新鲜度校验：产物早于工程内最新源码时返回 `error.code=stale_artifact`，要求先重新构建。收到 `needs_confirm` 时应把尺寸与 `exceeded` 展示给用户，等用户明确确认后再加 `--confirm`，不得自行加。

## 配置说明

w1-workflow 不再维护独立的工程配置结构，所有工程参数统一从 `.embedded-agent/config.json` 读取。

### 配置结构

`.embedded-agent/config.json` 中的 `w1-workflow` 段仅包含首选后端配置：

```json
{
  "w1-workflow": {
    "preferred_build": "auto",
    "preferred_flash": "auto",
    "preferred_debug": "auto",
    "preferred_observe": "auto"
  }
}
```

w1-workflow 通过读取 `.embedded-agent/config.json` 中其他 skill 的配置段来获取工程参数（如 `c1-keil.project`、`c1-eide.project`、`c1-eide.config`、`c1-aw313.project`、`c2-jlink.device`、`c2-probe-rs.chip`、`c2-jieli-isd.post_build_dir` 等）。

### 参数解析顺序

按以下决策树依次判断，命中即停止：

1. **CLI 参数**（优先级最高）
   - 条件：用户在命令行传入 `--build-backend`、`--flash-backend` 等参数
   - 示例：`workflow_run.py build-flash --build-backend=c1-keil --flash-backend=c2-jlink`
   - `--build-backend` 可选值：`auto` / `c1-keil` / `c1-gcc` / `c1-eide` / `c1-aw313`
   - `--flash-backend` 可选值：`auto` / `c2-jlink` / `c2-openocd` / `c2-probe-rs` / `c2-jieli-isd`
   - 行为：直接使用该参数指定的后端，跳过后续步骤

2. **配置文件**（次优先）
   - 条件：CLI 未指定，且 `.embedded-agent/config.json` 的 `w1-workflow` 段中对应 `preferred_*` 字段不为 `"auto"`
   - 示例：`"preferred_build": "c1-keil"` → 使用 c1-keil 作为构建后端
   - 行为：读取配置值并使用，跳过自动发现

3. **自动发现**（兜底）
   - 条件：CLI 未指定，且配置中 `preferred_*` 为 `"auto"` 或字段缺失
   - 示例：`"preferred_flash": "auto"` → 扫描 workspace 自动推断可用 flash 后端
   - 行为：枚举候选后端列表；若唯一则直接使用，若多个则返回列表请用户确认

成功执行后，实际使用的后端会自动写回 `.embedded-agent/config.json` 的 `w1-workflow` 段。

## 规则

- `build` 前强制前置体检；缺配置时返回 `config_required` 待问清单，不启动编译
- `build-flash` 未带 `--confirm` 时只构建并返回 `needs_confirm`，不烧录；确认闸门在脚本层，不依赖提示词
- 烧录前检查产物新鲜度，`stale_artifact` 时先重新构建，不得跳过
- `w1-workflow build` 是**增量**构建；用户要求「全量编译 / 重新编译 / clean build」时不要用本 skill 的 `build`，直接调用对应构建 skill 的全量动作（如 `c1-aw313 rebuild`），或先 `c1-aw313 clean` 再 `build`
- 前置体检与 init 共用同一份规则（`workflow_preflight.py`），不得在别处另写一套缺项判断
- 发现多个工程或多个候选后端时，只返回候选列表，不自动猜测
- 构建、烧录、调试、观测之间优先通过 `.embedded-agent/state.json` 串联
- `observe` 只生成推荐命令，不在 workflow 内直接长时间占用观测通道
- 失败时优先返回哪个阶段失败，以及底层脚本的结构化错误
- w1-workflow 与其他 Skill 的协同只通过 `.embedded-agent/config.json`、`.embedded-agent/state.json` 和子进程调用底层 Skill
