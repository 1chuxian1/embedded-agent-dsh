---
name: c2-jieli-isd
description: >-
  杰理 AW31N / AW313N 的 USB 烧录工具（不走 SWD/JTAG）：调用 SDK 的 download.bat 与
  isd_download.exe，把已有的 sdk.elf / app.bin 写进目标板，并维护 update.ufw OTA 包。
  只要用户意图是「把固件写进板子」就触发，包括：烧录、烧一下、烧进去、烧写、下载固件、
  download、flash、写片、升级固件、更新固件、打升级包、USB 升级工具、强制升级、bd47。
  不要求用户点名芯片或路径：当前 workspace 是 AW31N Makefile SDK 时就视为目标，**直接执行 flash**，
  一条命令完成前置校验与烧录，不要先跑 status/plan，**也不要先读 c1-aw313 的文档或源码**。
  编译不归本 skill：用户说「编译 / 重编 / 全量编译」时转 c1-aw313，本 skill 只烧不编。
  用户提到 isd_download、download.bat、jl_isd.fw、update.ufw 时同样触发，也兼容 /c2-jieli-isd。
argument-hint: "[status|plan|flash] [--post-build-dir <目录>] [--file <sdk.elf>] ..."
---

# c2-jieli-isd · 杰理 USB 烧录

> 阶段 C2 · 烧录

本 skill 面向**杰理私有 USB 升级工具链**，与 `c2-jlink` / `c2-openocd` / `c2-probe-rs` 是并列的烧录后端：它不使用 SWD/JTAG，而是调用 SDK `pre_build` 生成的 `download.bat`，由 `isd_download.exe` 通过 USB 升级工具把固件写进目标板。

职责边界：**不重新编译**。输入是 `c1-aw313` 产出的 `sdk.elf` 与 `download.bat`，输出是可烧录镜像与 OTA 包。

## 何时触发与动作选择

- **「烧录一下 / 烧进去 / 下载固件 / 升级一下」→ 直接跑 `flash`，一条命令**。`flash` 自带前置校验：文件不全或上次构建失败会直接拒绝并给出原因，不需要先跑 `status` / `plan`，也不需要读 `c1-aw313` 的文档或源码。
- **不要拆成多条命令**：`status → plan → flash` 只在用户明确要求「先看命令」「先别烧」时用（或直接 `--dry-run`）。默认一次 `python <skill-dir>/scripts/isd_flash.py flash --workspace <ws> --json` 就够。
- **产物缺失或上一次构建失败**：脚本返回 `build_not_clean` / 缺项清单，提示先跑 `c1-aw313 build`（增量）或 `c1-aw313 rebuild`（全量），**不要在本 skill 内顺手编译**。
- **用户说「编译 / 重编 / 全量编译」**：不归本 skill，转 `c1-aw313`；本 skill 既不 clean 也不 make。

## 结果怎么反馈（AI 介入最小化）

脚本已经把「成没成、为什么、下一步做什么」写进结构化结果，**直接转述即可，不要二次推断**：

| 字段 | 含义 |
|---|---|
| `status` / `summary` | 一句话结论，可直接给用户 |
| `error.code` | `device_offline`（没进编程模式，只打包未写板）/ `flash_failed`（工具报错）/ `no_artifact_update`（返回 0 但产物没刷新）/ `build_not_clean`（前置构建不可用）/ `timeout` |
| `details.device_offline` / `details.flashed` | 是否「只打包没写板」、是否真的写入 |
| `details.wait_sec` / `prep_mode` | 本次等待秒数、走的是 `burn_only` 还是完整流程 |
| `next_actions` | 已按错误类型给好的下一步，直接照抄 |

典型：`error.code=device_offline` 时不要再读日志、不要再分析 `-11`，直接转述「未找到处于编程模式的目标板，30 秒内没连上」并给出 `next_actions` 里那三条。

## 配置

### 环境级配置（skill/config.json）

```json
{
  "timeout_sec": 420,
  "wait_sec": 30,
  "operation_mode": 2
}
```

- `timeout_sec`：整体执行超时上限，默认 420（兜底，不是等待窗口）
- `wait_sec`：`isd_download.exe -wait` 的秒数，默认 **30**。SDK 模板里写的是 300（等 5 分钟），本 skill 执行时统一改写成 30：板子已进编程模式就立刻开烧，没进也只需等 30 秒就报错，不必干等 5 分钟。`--wait 120` 可临时放宽
- `operation_mode`：`1` 直接执行 / `2` 执行并回显风险摘要（默认）/ `3` 需 `--force` 才执行

`isd_download.exe`、`ufw_maker.exe`、key 文件都从 `post_build` 目录自动发现，无需配置路径。

### 工程级配置（workspace/.embedded-agent/config.json）

```json
{
  "c2-jieli-isd": {
    "project": ".",
    "post_build_dir": "apps/app/post_build/bd47",
    "elf_name": "sdk",
    "log_dir": ".embedded-agent/build"
  }
}
```

### 参数解析优先级

`CLI > .embedded-agent/config.json（工程级）> skill/config.json（环境级）> .embedded-agent/state.json > 默认值`。

`post_build_dir` 依次尝试：`--post-build-dir` → 工程配置 → `--file` 所在目录 → `state.last_build.artifacts.post_build_dir` → `state.last_build.flash_file` 所在目录 → SDK 默认目录。只有含 `download.bat` 的目录才会被采纳。

## 子命令

| 子命令 | 用途 | 风险 |
|--------|------|------|
| `status` | 检查 `download.bat` / `isd_download.exe` / `ufw_maker.exe` / `isd_config.ini` / key / `sdk.elf` 是否齐全 | 低 |
| `plan` | 输出将要执行的命令与 `isd_download.exe` 参数，不执行 | 低 |
| `flash` | 执行 `download.bat <elf_name>`，完成打包与烧录 | **高** |

## 执行流程

1. 解析 `post_build` 目录与 ELF 名（默认 `sdk`，来自 `w1-workflow` 的 `last_build.flash_file`）
2. `status` 式前置校验：缺失任一必需文件直接拒绝，不猜测
3. 若 `state.last_build.status != ok`，拒绝烧录（防止把失败构建的旧产物写进板子）
4. 按 `operation_mode` 决定是否执行（`3` 且未带 `--force` 返回 `status=needs_confirm`、`error.code=confirmation_required`）；`--dry-run` 永远只返回命令
5. 把 `tools/utils` 注入 `PATH` 后，在 `post_build` 目录执行 `cmd /d /c download.bat sdk`
6. **成功判据**：返回码为 0 **且 `update.ufw` 的 mtime 被刷新**。仅看返回码会误判——`download.bat` 末尾还有 `copy` / `del` / `ping`，即使 `isd_download.exe` 失败也可能返回 0
7. 成功后写回工程配置与 `state.json:last_flash`

## 脚本调用

```bash
python <skill-dir>/scripts/isd_flash.py status --workspace <workspace> --json
python <skill-dir>/scripts/isd_flash.py plan --workspace <workspace> --json
python <skill-dir>/scripts/isd_flash.py flash --workspace <workspace> --json
```

通用参数：`--project`、`--post-build-dir`、`--file`、`--elf-name`、`--timeout`、`--log-dir`、`--dry-run`、`--force`。

## 输出格式

统一 JSON：`status` / `action` / `summary` / `details`，可选 `context` / `artifacts` / `metrics` / `state` / `next_actions` / `timing` / `error`。

成功示例：

```json
{
  "status": "ok",
  "action": "flash",
  "summary": "烧录流程完成，update.ufw 已刷新，共 6 个产物更新",
  "details": { "post_build_dir": "...", "log_file": "...", "refreshed": ["sdk.lst", "sdk.bin", "app.bin", "update.ufw"], "risk_summary": "物理写入结果无法在仓库内验证，请人工确认目标板行为" }
}
```

## 核心规则

- 不重新编译、不修改 `download.bat` 或任何 SDK 文件；`-wait` 只在执行时改写（`burn_only` 直接改命令行，完整模式写同目录临时副本、执行后删除）
- 烧录前必须确认 **USB 升级工具已连接、目标板进入编程模式**（SDK `README.md` / `CLAUDE.md` 的硬性要求）
- 缺少前置文件、最近一次构建失败时一律拒绝，不自动尝试更激进参数
- `jl_isd.fw` / `update.ufw` 由 `c1-aw313` 在编译阶段打包好；`app.bin` 不比 `sdk.elf` 旧且固件已存在时，默认进入 **burn_only** 模式——**只执行 `isd_download` 一行**，不重跑 objcopy，也不重跑 `ufw_maker`
- 成功判据：`update.ufw` 刷新，或 burn_only 下 `jl_isd.fw` 刷新（此时不重打包，`update.ufw` 保持编译阶段那份）
- 镜像或固件缺失/陈旧时退回完整 `download.bat`；`--full-prep` 可强制完整流程
- `app.bin` 落后于 `sdk.elf` 时会在 `status` 中标记陈旧；执行 `flash` 会由 `download.bat` 重新生成
- 物理写入结果无法在仓库内验证，成功只代表「工具链跑通且产物刷新」，最终需人工确认目标板行为
- 结果回显始终包含 `post_build_dir`、日志路径、`isd_command`；其中 `-key` 后的密钥文件名已遮蔽为 `<key文件名>.key`（厂商私有信息，禁止写入报告、提交说明或文档）

## 参考

`download.bat` 逐行说明与排错见 `references/download-notes.md`。
