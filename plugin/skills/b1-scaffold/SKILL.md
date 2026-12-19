---
name: b1-scaffold
description: >-
  工程骨架生成 skill：读取 A 阶段硬件事实与需求描述，生成四层架构（bsp/interface/app/scheduler）
  可编译工程骨架，含 board_config.h（硬件常量唯一出口）、空调度任务表、ARCHITECTURE.md
  档位决策与 CMakeLists。当用户提到生成工程、搭框架、初始化固件工程、生成代码骨架时触发，
  也兼容 /b1-scaffold 显式调用。
argument-hint: "[--project-dir firmware] [--force]"
---

# b1-scaffold · 工程骨架生成

> 阶段 B1 · 代码生成

从 A 阶段产物生成 STM32 HAL 四层架构工程骨架。生成前阅读 b0-standard 规范；
驱动桩由 b2-driver 按角色补充；生成后由 b3-validate 校验并触发编译。

## 输入

| 来源 | 路径 | 必需 |
|---|---|---|
| 硬件事实 | `.embedded-agent/schematic/circuit_facts.json` | ✅ |
| 网表 | `.embedded-agent/schematic/netlist.json` | 取 MCU 型号 Value |
| 电源段 | `.embedded-agent/schematic/power.section.json` | 可选 |
| 时钟段 | `.embedded-agent/schematic/clock.section.json` | 可选 |
| 需求描述 | `.embedded-agent/requirements.md` | 可选，影响调度档位与任务计数 |

## 输出

默认 `firmware/`（可配 `project_dir`）：

| 文件 | 说明 |
|---|---|
| `board_config.h` | 引脚/波特率/时钟/复位宏，A 阶段事实编译成宏，全工程唯一硬件常量出口 |
| `bsp/` `interface/` `app/` `scheduler/` | 四层目录；含 gpio 驱动对、板级初始化、示例业务模块、超循环调度器与任务表 |
| `ARCHITECTURE.md` | 档位决策（任务 ≤5 → 超循环）、分层映射、约束 |
| `hal/` | HAL 配置（模块开关、时钟宏引用 board_config.h、assert 宏），HAL 源不随仓库分发 |
| `CMakeLists.txt` + `CMakePresets.json` | 裸机构建脚本：设备宏派生启动文件/链接脚本，`--preset default` 可直接构建 |

## 生成规则

- 遵循 b0-standard：命名见 `naming.md`，宏出口见 `board-config.md`，档位见 `scheduling.md`
- A 阶段 `guessed` 引脚生成的宏带 `/* 待确认 */` 注释，人工核实后去除
- 幂等：已存在的文件不覆盖（`--force` 才覆盖），用户手改过的文件不会被冲掉

## 执行

```bash
python scripts/scaffold_build.py --workspace <工作区> [--project-dir firmware] [--force]
```

## 禁止事项

- 不生成业务逻辑实现（示例模块只有 TODO 占位）
- 不在生成代码里写裸引脚号/波特率，全部走 board_config.h 宏
- 不分发/不内嵌 ST HAL 库源码
- 只写 `state.json` 的 `b1-scaffold` 字段
