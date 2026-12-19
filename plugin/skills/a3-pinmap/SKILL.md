---
name: a3-pinmap
description: >-
  引脚映射 skill：读取 a2-circuit 的硬件事实报告，把每个引脚的位号、引脚号、名称、
  网络、角色和证据等级写入 board.yaml 的 pins 段，并汇总生成完整 board.yaml。
  当用户提到生成引脚表、板级描述、board.yaml、引脚映射时触发，也兼容 /a3-pinmap 显式调用。
argument-hint: "[pinmap] [--workspace DIR]"
---

# a3-pinmap · 引脚映射

> 阶段 A3 · 契约派生

从 a2 的硬件事实报告派生出 `board.yaml` 的 `pins` 段，并把 `pins` / `power` / `clock`
三段汇总成完整 `board.yaml`。

## 输入 / 输出

| 输入 | 路径 |
|---|---|
| 硬件事实 | `.embedded-agent/schematic/circuit_facts.json` |

| 输出 | 路径 |
|---|---|
| 引脚段 | `.embedded-agent/schematic/pins.section.json` |
| 引脚表 Excel | `.embedded-agent/schematic/pin_map.xlsx`（openpyxl 可选，缺失时跳过） |
| 板级契约 | `.embedded-agent/board.yaml` |

## board.yaml 结构

```yaml
schema: embedded-agent.board.v1
board:
  name: <板名>
  mcu: U1
pins:
  - designator: U1
    pin: "2"
    name: PA0
    net: LED
    role: gpio
    status: derived
power: { rails: [], reset: null, sequencing: [] }
clock: { hse: null, lse: null, pll: [], buses: [] }
```

`power` / `clock` 段由 a4 / a5 分别写入；a3 汇总时会读取已存在的段，缺省给空结构。

## 执行

```bash
python scripts/pinmap_build.py --workspace <工作区>
```

## 禁止事项

- 只读 `circuit_facts.json`，不修改
- 只写 `state.json` 的 `a3-pinmap` 字段
- YAML 输出为只写发射器，不解析回读用户手改内容
