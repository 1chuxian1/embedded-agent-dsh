---
name: a4-power
description: >-
  电源与复位 skill：读取 a2-circuit 的硬件事实报告，汇总电源轨、复位源，写入
  board.yaml 的 power 段。当用户提到电源轨、供电域、复位源、上电时序、board.yaml 电源段时触发，
  也兼容 /a4-power 显式调用。
argument-hint: "[power] [--workspace DIR]"
---

# a4-power · 电源与复位

> 阶段 A4 · 契约派生

从 a2 的硬件事实报告提取电源轨与复位源，写入 `board.yaml` 的 `power` 段。

## 输入 / 输出

| 输入 | 路径 |
|---|---|
| 硬件事实 | `.embedded-agent/schematic/circuit_facts.json` |

| 输出 | 路径 |
|---|---|
| 电源段 | `.embedded-agent/schematic/power.section.json` |
| 板级契约 | `.embedded-agent/board.yaml` |

## power 段结构

```yaml
power:
  rails:
    - net: VCC
      source: inferred
      pins: ["U1.1", "U1.3"]
  reset:
    net: RESET
    pin: U1.7
  sequencing: []
```

- `rails`：由角色为 `power` 的引脚按网络聚合
- `reset`：首个角色为 `reset` 的引脚
- `sequencing`：上电时序预留，暂无自动推断

## 执行

```bash
python scripts/power_build.py --workspace <工作区>
```

## 禁止事项

- 只读 `circuit_facts.json`
- 只写 `state.json` 的 `a4-power` 字段
- 不臆造电压值与上电时序
