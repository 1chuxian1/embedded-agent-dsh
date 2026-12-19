---
name: b2-driver
description: >-
  外设驱动桩生成 skill：按硬件事实中的外设角色（uart/spi/i2c/can/adc/pwm）生成
  抽象层接口头文件与 BSP 驱动桩（桩函数只有 TODO 与错误码，保证可编译）。
  当用户提到生成驱动、生成外设代码、补驱动桩时触发，也兼容 /b2-driver 显式调用。
argument-hint: "[--project-dir firmware] [--force]"
---

# b2-driver · 外设驱动桩生成

> 阶段 B2 · 代码生成

从硬件事实按角色生成"抽象接口 + BSP 驱动桩"驱动对。命名与分层遵循 b0-standard；
gpio 驱动对由 b1-scaffold 生成，本 skill 不重复；实现填充属于后续 AI 编码，仍受 b0 约束。

## 输入

| 来源 | 路径 | 必需 |
|---|---|---|
| 硬件事实 | `.embedded-agent/schematic/circuit_facts.json` | ✅ |
| 工程骨架 | `<工程目录>/board_config.h`（b1-scaffold 产物） | ✅ |

## 输出

默认 `firmware/`（与 b1 的 `project_dir` 一致）：

| 文件 | 层 | 内容 |
|---|---|---|
| `interface/<设备>_api.h` | 抽象层 | 与硬件无关的接口原型，实例列表来自网络名（如 UART1），禁引 HAL |
| `bsp/bsp_<设备>.h` | 驱动层 | 接口声明汇总 |
| `bsp/bsp_<设备>.c` | 驱动层 | 桩函数：TODO 注释 + 错误码返回，引脚来源注释在文件头 |

角色映射：`uart_tx/uart_rx → uart`（同实例合并一个驱动）、`spi → spi`、
`i2c → i2c`、`can → can`、`adc → adc`、`pwm → pwm`；
`gpio` 归 b1，电源/时钟/复位/调试等角色不生成驱动。

## 生成规则

- 幂等：已存在的文件不覆盖（`--force` 才覆盖）
- 桩必须可编译：无未定义符号，只有 TODO 与错误码
- 驱动参数常量引用 board_config.h 宏，不写裸数字

## 执行

```bash
python scripts/driver_build.py --workspace <工作区> [--project-dir firmware] [--force]
```

## 禁止事项

- 不生成业务逻辑，不在桩里写具体实现
- 不修改 b1-scaffold 的产物（board_config.h、gpio 驱动对、调度器）
- 只写 `state.json` 的 `b2-driver` 字段
