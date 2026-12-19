---
name: c1-aw313
description: >-
  AW313 / AW31N（杰理 Jieli）Makefile SDK 的构建工具：发现工程、枚举目标、增量编译、全量重编、
  镜像生成、固件打包、清理、编译日志解析与 ELF 体积分析。默认编译后直接产出 app.bin 等镜像
  以及 jl_isd.fw / update.ufw，烧录交给 c2-jieli-isd。
  只要用户意图是「编译这个嵌入式工程」就触发，包括：编译、构建、build、重编、重新编译、
  全量编译、全量重编、重新全量编译、clean build、清理后重编、只编译不烧录、看看固件多大、
  校验产物。不要要求用户点名芯片或写路径：当前 workspace 只发现一个 AW31N Makefile SDK 时
  直接视为目标工程；用户含糊地说「编一下」「重编一下」「重新全量编译」也要触发，不要反问，
  按「全量 = clean + build」执行（rebuild 子命令）。
  用户提到 AW313、AW31N、杰理、Jieli、bd47、make_prompt.bat、make -j8、q32s、pi32、
  sdk.elf、app.bin、jl_isd.fw 时同样触发。也兼容 /c1-aw313 显式调用。
  反向边界：用户说「烧录 / 烧一下 / 下载固件 / 写片 / 升级固件」时**不要**用本 skill，
  直接转 c2-jieli-isd；本 skill 只编译，不碰硬件。
argument-hint: "[build|rebuild|clean|size|verify] [--project <SDK根>] [--target aw31n_transfer] ..."
---

# c1-aw313 · 杰理 AW31N / AW313N 构建

> 阶段 C1 · 构建

本 skill 面向**杰理私有工具链（clang + q32s-lto-wrapper）+ 纯 Makefile** 的 SDK 工程，提供工程发现、目标枚举、编译、清理、构建日志解析和 ELF 体积分析。

范围说明：当前覆盖 Windows 下 `fw-AW31N_BLE_SDK` 系列（`board/bd47`），工具链路径由 board Makefile 硬编码为 `C:/JL/pi32/bin`。`c1-gcc` 明确不覆盖纯 Makefile 工程，因此这里独立成一个构建后端。

## 何时触发与动作选择

- **触发不看用户是否说出芯片名**：工作区里只有一个 AW31N Makefile SDK 时，「编译一下」「重编一下」「重新全量编译」都应落到本 skill，不要追问芯片型号或工程路径。
- **「全量 / 重新 / clean build / 清理后重编」→ `rebuild`**（先 `make clean_<target>` 再 build），不要只跑增量 `build`，也不要只跑 `clean`。
- **「编译 / 构建 / build / 改完编译一下」→ `build`**（增量，保留已编译对象）。
- **「清理」→ `clean`**；**「多大 / 占用」→ `size`**；**「产物对不对 / 有没有生成」→ `verify`**。
- 用户明确说「只编译不烧录」时仍走本 skill（本 skill 本来就不烧录，烧录是 `c2-jieli-isd`）。
- **用户说「烧录 / 烧一下 / 下载固件」时不要用本 skill**：那是 `c2-jieli-isd`，本 skill 不执行 `isd_download`、不碰硬件。也不要为了回答这类问题去读 `c2-jieli-isd` 的文档。

**默认编译 + 生成镜像 + 打包固件**，三段依次执行：

1. `make -j8 RUN_POST_SCRIPT=true.exe <target>`：编译链接，得 `sdk.elf`
2. **镜像段**：回放 `download.bat` 里的 objdump / objcopy / copy，产出 `sdk.lst` / `sdk.bin` / `data.bin` / `*_overlay.bin` / `app.bin`（只读 `sdk.elf`，不需要板子）
3. **固件段**：把 `isd_download.exe` 的 `-wait` 改成 `0` 后回放，工具走 「Device offline, only package the file.」写出 `jl_isd.fw`；再 `ufw_maker` + `copy` 得到 `update.ufw`

> [!IMPORTANT]
> `-wait 0` 表示**不等待设备**。若此刻烧录器已连好且板子处于编程模式，`isd_download` 会直接写入同一份镜像。需要严格「只打包」时请先断开烧录器。

> 实测该工具在设备离线时写完 `jl_isd.fw` 后**以非零码退出（-11）**，因此固件段以「`jl_isd.fw` 是否刷新」为判据，不看返回码。

开关：`--no-package`（跳过镜像段）、`--no-pack-firmware`（跳过固件段），也可在配置里写 `package_images: false` / `pack_firmware: false`。

## 配置

### 环境级配置（skill/config.json）

复制 `config.example.json` 为 `config.json`：

```json
{
  "make_exe": "",
  "toolchain_dir": "C:/JL/pi32/bin",
  "objdump_exe": "",
  "jobs": 8,
  "timeout_sec": 900,
  "operation_mode": 1
}
```

- `make_exe`：make 可执行文件；留空时优先用 `<SDK>/tools/utils/make.exe`
- `toolchain_dir`：杰理工具链 bin 目录，供 `size` 定位 `llvm-objdump.exe`
- `objdump_exe`：显式指定 `llvm-objdump.exe`，优先于 `toolchain_dir`
- `jobs`：并行数，默认 8
- `timeout_sec`：构建超时，默认 900（实测全量编译约 5 分钟，LTO 链接较慢）
- `operation_mode`：`1` 直接执行 / `2` 输出风险摘要 / `3` 需追加 `--force` 才执行（未带时返回 `status=needs_confirm`、`error.code=confirmation_required`）

### 工程级配置（workspace/.embedded-agent/config.json）

```json
{
  "c1-aw313": {
    "project": ".",
    "target": "aw31n_transfer",
    "post_build_dir": "apps/app/post_build/bd47",
    "log_dir": ".embedded-agent/build"
  }
}
```

- `project`：SDK 根目录（相对 workspace），构建成功后自动写回
- `target`：根 Makefile 目标，默认 `aw31n_transfer`
- `post_build_dir`：产物目录，成功后写回
- `log_dir`：构建日志目录

### 参数解析优先级

`CLI > .embedded-agent/config.json（工程级）> skill/config.json（环境级）> .embedded-agent/state.json > 默认值/自动发现/询问`

SDK 根目录的自动发现顺序：工程级配置 → `state.json` → workspace 自身 → 扫描 workspace 下符合特征的 SDK；**发现多个时只返回候选列表，绝不自动猜测**。

## 子命令

| 子命令 | 用途 | 风险 |
|--------|------|------|
| `build` | `make -j8 RUN_POST_SCRIPT=true.exe <target>` + objcopy 段 + 固件打包段（增量） | 中 |
| `rebuild` | 先 `make clean_<target>` 再执行完整 `build`：全量重编，耗时约 5 分钟 | 中高 |
| `clean` | `make clean_<target>` | 高 |
| `size` | L2 体积分析：`app.bin` / `sdk.elf` section 汇总 | 低 |
| `verify` | L1 产物存在性与新鲜度校验 | 低 |

`aw313_project.py` 另提供 `scan`（发现 SDK 根）与 `targets`（枚举根 Makefile 目标）。

## 执行流程

1. 解析 SDK 根目录并校验结构：根 `Makefile` + `tools/utils` + `apps/app/post_build/*/isd_config.ini`
2. 定位 `make.exe`，把 `<SDK>/tools/utils` 注入 `PATH`（等价于 `make_prompt.bat` 的环境准备）
3. **不调用 `make_prompt.bat`**：该脚本末尾是交互式 `cmd`，不会自行退出，自动化会挂住
4. 构造命令并写入日志 `<workspace>/.embedded-agent/build/aw313-<action>-<时间戳>.log`
5. 解析 errors / warnings / 阶段标记，检查 `sdk.elf`、`app.ld`、`download.bat` 是否齐全且本次刷新
6. 成功后写回工程配置与 `state.json` 的 `last_build`（含 `flash_file` / `debug_file` / `artifacts`，供 `c2-jieli-isd` 与 `w1-workflow` 串联）

## 脚本调用

```bash
# 发现工程 / 枚举目标
python <skill-dir>/scripts/aw313_project.py scan --root <workspace> --json
python <skill-dir>/scripts/aw313_project.py targets --project <SDK根> --json

# 编译 + 生成镜像 + 打包固件（默认，增量）
python <skill-dir>/scripts/aw313_build.py build --workspace <workspace> --project <SDK根> --json

# 全量重编（clean + build），「重新全量编译」走这条
python <skill-dir>/scripts/aw313_build.py rebuild --workspace <workspace> --json

# 预览命令、清理、体积分析、产物校验
python <skill-dir>/scripts/aw313_build.py build --dry-run --json
python <skill-dir>/scripts/aw313_build.py clean --json
python <skill-dir>/scripts/aw313_build.py size --json
python <skill-dir>/scripts/aw313_build.py verify --json
```

通用参数：`--target`、`--jobs`、`--make`、`--objdump`、`--log-dir`、`--timeout`、`--force`。

## 输出格式

统一 JSON：`status` / `action` / `summary` / `details`，可选 `context` / `artifacts` / `metrics` / `state` / `next_actions` / `timing` / `error`。

成功示例：

```json
{
  "status": "ok",
  "action": "build",
  "summary": "build 成功，errors=0 warnings=5",
  "details": { "project": "...", "target": "aw31n_transfer", "log_file": "...", "stages": ["+PRE-BUILD", "+LINK ...", "+POST-BUILD"] },
  "metrics": { "errors": 0, "warnings": 5, "elf_bytes": 1562496 }
}
```

## 核心规则

- 编译 + 生成镜像 + 打包固件；`-wait 0` 下若烧录器已连板可能顺带写入，其余情况不碰硬件
- 不调用 `make_prompt.bat`，不修改 SDK 内任何 Makefile 或配置
- 目标固定为显式 target（默认 `aw31n_transfer`）；**禁止 `make -j8` 无 target**，否则 transfer 与 hid 并发写同一 `post_build/bd47` 目录
- `sdk.bin` / `sdk.lst` / `app.bin` / `data.bin` / `*_overlay.bin` 由本 skill 的 package 步骤生成（回放 `download.bat` 的 objcopy 段）
- `jl_isd.fw` / `update.ufw` 由固件段在编译阶段生成（`isd_download -wait 0` 离线打包 + `ufw_maker`），烧录阶段不再重复打包
- 增量构建出现 `Nothing to be done` 且 `sdk.elf` 存在时视为成功，不误判为产物过期
- 构建失败时优先回显首个 error 与日志路径；`clean` 只在 `rebuild`（用户要求全量/重新编译）或显式 `clean` 时执行，普通 `build` 不隐式清理
- LTO 编译下 `app.map` 的逐目标 `.text` 统计不可靠，L2 只做 section / 文件体积汇总，不做逐模块拆解
- 结果回显始终包含 SDK 根、目标名、日志路径；成功后优先回显 `elf_file`

## 参考

链路细节、产物归属与排错见 `references/build-notes.md`。
