---
name: b3-validate
description: >-
  生成代码校验 skill：对生成的四层架构工程执行架构 lint（分层越界、接口纯净、
  驱动层边界、中断黑名单、魔法数字、include 环），可选触发 c1-gcc 编译联调并把
  错误回灌给 b1/b2 修正。当用户提到校验代码、检查分层、架构 lint、编译联调时触发，
  也兼容 /b3-validate 显式调用。
argument-hint: "[--project-dir firmware] [--compile]"
---

# b3-validate · 生成代码校验

> 阶段 B3 · 生成即校验

对工程执行机器可查的架构规则（规则文本见 b0-standard，本 skill 是其可执行形态），
可选触发编译联调。校验失败时错误回灌给 b1/b2 修正后重跑，直到通过。

## 输入

| 来源 | 路径 | 必需 |
|---|---|---|
| 生成工程 | `<工程目录>`（默认 firmware，b1/b2 产物） | ✅ |
| c1-gcc | `c1-gcc/scripts/gcc_build.py` + arm-none-eabi-gcc + STM32CubeF1 | 仅 `--compile` |

## 校验规则

| 规则 | 检查内容 | severity |
|---|---|---|
| layer_include | `app/` 不得 include HAL/`bsp_*`/scheduler 头，只能引 `*_api.h` 与 board_config.h | error |
| interface_purity | `interface/*.h` 不得 include 芯片/HAL 头 | error |
| bsp_boundary | `bsp/` 不得 include `app_*`/scheduler 头 | error |
| irq_blacklist | `*_IRQHandler` 体内禁调 `HAL_Delay`/`printf`/`app_*` | error |
| magic_number | `.c` 中裸数字（0/1 与宏定义除外），提示走 board_config.h | warning |
| include_cycle | 工程头文件循环依赖 | error |

## 编译联调（可选）

`--compile` 时先判断工具链是否可用（优先读工程级 `c1-gcc.toolchain_path`，其次看 PATH），
不可用则返回 skipped 与配置指引（不报错）。可用则依次执行 c1-gcc 的 `configure` 与 `build`
（preset 默认 `default`，由 b1 生成的 `CMakePresets.json` 提供）。

构建需要 `STM32HAL_DIR` 指向 STM32CubeF1 根目录；缺失时 configure 会明确报错，指引见工程内 `hal/README.md`。

## 执行

```bash
python scripts/validate_build.py --workspace <工作区> [--project-dir firmware] [--compile]
```

有 error 时返回码 1 并列出错误；通过时返回码 0（警告不拦截）。

## 禁止事项

- 不修改被校验的代码（只读校验，修复在 b1/b2 或人工）
- 不在 HAL 缺失时把编译跳过当成失败
- 只写 `state.json` 的 `b3-validate` 字段
