---
name: a5-clock
description: >-
  时钟树 skill：读取 a2-circuit 的硬件事实报告，识别 HSE/LSE 与相关时钟引脚，写入
  board.yaml 的 clock 段。当用户提到时钟树、晶振、HSE、LSE、PLL、board.yaml 时钟段时触发，
  也兼容 /a5-clock 显式调用。
argument-hint: "[clock] [--workspace DIR]"
---

# a5-clock · 时钟树

> 阶段 A5 · 契约派生

从 a2 的硬件事实报告识别高速/低速晶振与时钟引脚，写入 `board.yaml` 的 `clock` 段。

## 输入 / 输出

| 输入 | 路径 |
|---|---|
| 硬件事实 | `.embedded-agent/schematic/circuit_facts.json` |

| 输出 | 路径 |
|---|---|
| 时钟段 | `.embedded-agent/schematic/clock.section.json` |
| 板级契约 | `.embedded-agent/board.yaml` |

## clock 段结构

```yaml
clock:
  hse:
    net: HSE_IN
    pin: U1.5
  lse:
    net: LSE_IN
    pin: U1.6
  pll: []
  buses: []
```

- `hse` / `lse`：取自角色为 `clock` 且网络名含 HSE/XTAL/OSC 或 LSE/RTC 的引脚
- `pll` / `buses`：预留，暂无自动推断

## 执行

```bash
python scripts/clock_build.py --workspace <工作区>
```

## 禁止事项

- 只读 `circuit_facts.json`
- 只写 `state.json` 的 `a5-clock` 字段
- 不臆造晶振频率与 PLL 倍频参数
