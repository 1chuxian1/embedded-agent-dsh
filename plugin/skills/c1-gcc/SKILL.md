---
name: c1-gcc
description: >-
  GCC 嵌入式工程构建工具（CMake + arm-none-eabi-gcc），用于扫描 CMake 型嵌入式工程、
  列出预设、配置、编译、重建、清理和分析 ELF 大小。当用户提到 GCC、arm-none-eabi、
  CMake 嵌入式编译、Ninja 构建、ELF 大小分析、arm-gcc、交叉编译、cmake --build、
  cmake --preset 时自动触发，也兼容 /c1-gcc 显式调用。即使用户只是说"编译一下"或
  "看看固件多大"，只要上下文涉及 CMake 嵌入式 GCC 工程就应触发此 skill。
argument-hint: "[scan|presets|configure|build|rebuild|clean|size] ..."
---

# c1-gcc · GCC 嵌入式工程构建

> 阶段 C1 · 构建

本 skill 提供基于 CMake + arm-none-eabi-gcc 的嵌入式工程发现、preset 枚举、配置生成、增量编译、全量重建、清理和 ELF 大小分析能力。

范围说明：当前仅支持 **CMake 型** GCC 嵌入式工程，不覆盖纯 `Makefile` 工程。

## 配置

### 环境级配置（skill/config.json）

skill 目录下的 `config.json` 包含环境级配置，首次使用前确认 `cmake_exe` 路径正确：

```json
{
  "cmake_exe": "cmake",
  "toolchain_prefix": "arm-none-eabi-",
  "toolchain_path": "",
  "operation_mode": 1,
  "limits": {
    "flash_size_kb": 64,
    "ram_size_kb": 20,
    "max_flash_used_pct": 90,
    "max_ram_used_pct": 85
  }
}
```

- `cmake_exe`：cmake 可执行文件路径，默认从 PATH 查找（也可写在工程级配置里）
- `toolchain_prefix`：工具链前缀，默认 `arm-none-eabi-`，用于定位 size 等工具
- `toolchain_path`：工具链 bin 目录；注入到子进程 PATH 最前（build 的 configure/build
  因此能找到 `arm-none-eabi-gcc`，无需改系统环境变量）。可用 `os.pathsep` 分隔多个目录，
  例如 gcc 与 ninja 不在同一处时一次配好\n- `env`：需要透传给构建的环境变量字典（如 HAL 库根目录），会写入进程环境
- `operation_mode`：`1` 直接执行 / `2` 输出风险摘要但不阻塞 / `3` 执行前确认
- `limits`：尺寸阈值与芯片容量（可选）。`flash_size_kb` / `ram_size_kb` 在没有链接脚本时用于计算占比；`max_flash_used_pct` / `max_ram_used_pct` 用于判定 `summary.exceeded`

### 工程级配置（workspace/.embedded-agent/config.json）

工程级共享配置统一保存在工作区的 `.embedded-agent/config.json` 中：

```json
{
  "c1-gcc": {
    "project": "",
    "preset": "",
    "log_dir": ".embedded-agent/build"
  }
}
```

- `project`：默认工程路径（相对 workspace），构建成功后会自动更新
- `preset`：默认 CMake preset 名称，构建成功后会自动更新
- `log_dir`：构建日志输出目录，默认 `.embedded-agent/build`

### 参数解析优先级

参数解析顺序（从高到低）：
1. CLI 显式参数
2. 环境级配置（skill/config.json）
3. 工程级配置（.embedded-agent/config.json）
4. state.json（上次构建记录）
5. 搜索/询问

冲突解决规则：同一参数存在多个来源时，以序号最小的来源为准；高序号来源仅在低序号来源未提供该参数时生效。例如：CLI 已指定 `--preset Debug`，则忽略 state.json 中记录的上次 preset。

## 子命令

| 子命令 | 用途 | 风险 |
|--------|------|------|
| `scan` | 搜索当前目录下的 CMake 嵌入式工程 | 低 |
| `presets` | 列出 CMakePresets.json 中的 configure/build preset | 低 |
| `configure` | 执行 `cmake --preset` 生成构建系统 | 中 |
| `build` | 增量编译 `cmake --build` | 中 |
| `rebuild` | 清理后全量重建 | 中 |
| `clean` | 清理构建目录 | 高 |
| `size` | 分析 ELF 文件大小（text/data/bss 和内存使用） | 低 |

## 执行流程

1. 读取 `config.json`，确认 `cmake_exe` 路径有效
2. 未提供有效子命令时默认执行 `scan`
3. 未提供工程路径时先执行 `scan` 搜索工程
4. 发现多个工程或多个 preset 时列出选项让用户选择，绝不自动猜测
5. `configure/build/rebuild/clean` 按 `operation_mode` 决定是否需要确认
6. `build` 前自动检测是否已 configure，未配置时提示先执行 configure
7. `build/rebuild` 成功后返回 `elf_file`，供 `c2-jlink/c2-openocd` 继续使用
8. `size` 默认分析最近一次构建产物的 .elf 文件

## 脚本调用

skill 目录下有三个 Python 脚本，使用标准库实现，无额外依赖。

### gcc_project.py — 工程扫描与 preset 枚举

```bash
# 扫描工程
python <skill-dir>/scripts/gcc_project.py scan --root <搜索目录> --json

# 列出 preset
python <skill-dir>/scripts/gcc_project.py presets --project <工程目录> --json
```

### gcc_build.py — 配置 / 编译 / 重建 / 清理

```bash
python <skill-dir>/scripts/gcc_build.py <configure|build|rebuild|clean> \
  --cmake <cmake路径> \
  --project <工程根目录> \
  --preset <preset名称> \
  --log-dir <日志目录> \
  --json
```

### gcc_size.py — ELF 大小分析

```bash
# 基本分析
python <skill-dir>/scripts/gcc_size.py analyze \
  --elf <elf文件路径> \
  --toolchain-prefix arm-none-eabi- \
  --linker-script <链接脚本路径> \
  --json

# 对比分析
python <skill-dir>/scripts/gcc_size.py compare \
  --elf <elf文件1> \
  --compare <elf文件2> \
  --toolchain-prefix arm-none-eabi- \
  --json
```

## 输出格式

所有脚本以 JSON 格式返回，基础字段为 `status`（ok/error）、`action`、`summary`、`details`，并可能附带 `context`、`artifacts`、`metrics`、`state`、`next_actions`、`timing`。

成功示例：
```json
{
  "status": "ok",
  "action": "build",
  "summary": "build 成功，errors=0 warnings=2",
  "details": { "project": "...", "preset": "Debug", "build_dir": "...", "elf_file": "...", "log_file": "..." },
  "metrics": { "errors": 0, "warnings": 2, "flash_bytes": 99328, "ram_bytes": 46080 },
  "errors": []
}
```

错误示例：
```json
{
  "status": "error",
  "action": "build",
  "error": { "code": "build_failed", "message": "src/uart.c:42:5: error: ..." },
  "errors": [
    { "file": "src/uart.c", "line": 42, "column": 5, "code": "error", "message": "'foo' undeclared" }
  ]
}
```

- `errors[]` 是构建失败的唯一定位依据（`file` / `line` / `column` / `code` / `message`，封顶 5 条），只引用 `errors[0]`，最多再列 2 条；`log_file` 仅用于事后诊断，不整段贴进回答
- `size` 的 `summary` 在配置了 `limits` 时附带 `flash_percent` / `ram_percent` / `exceeded`（超限项列表），未配置时只报字节数

## 核心规则

- 不修改 CMakeLists.txt 或任何 CMake 配置文件
- 当前 skill 仅覆盖 CMake 型 GCC 工程，不对纯 Makefile 工程做识别和构建
- 不自动猜测工程路径或 preset，有歧义时必须询问用户
- 参数解析优先级为：CLI 显式参数 > 环境级配置 > 工程级配置 > `.embedded-agent/state.json` > 搜索/询问
- `clean` 不在自动流程中隐式执行
- 构建失败时优先展示 `errors[0]` 的 `file:line` 与原文（最多再列 2 条），并附 `log_file` 路径，不把完整日志贴进回答
- 结果回显中始终包含工程名、preset 名、构建目录路径；构建成功时优先回显 `elf_file`
