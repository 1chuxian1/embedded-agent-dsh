---
name: a2-circuit
description: >-
  电路核验 skill：读取 a1-schematic 产出的通用网表与手动维护的芯片引脚定义，
  做引脚覆盖门禁、电路不变量校验与引脚角色推断，输出硬件事实报告 circuit_facts.json
  与待确认清单 open_questions.json。当用户提到核验原理图、检查引脚连接、引脚冲突、
  电源/复位检查、生成硬件事实时触发，也兼容 /a2-circuit 显式调用。
argument-hint: "[verify] [--workspace DIR]"
---

# a2-circuit · 电路核验

> 阶段 A2 · 质量门禁

读取 a1 的网表与芯片引脚定义，逐引脚核对并产出硬件事实报告。下游 a3/a4/a5 从这份事实
派生出 `board.yaml`。

## 输入

| 来源 | 路径 | 说明 |
|---|---|---|
| 网表 | `.embedded-agent/schematic/netlist.json` | a1 产出 |
| 芯片引脚定义 | `.embedded-agent/schematic/chip_pins.json` | **手动维护** |
| 推断规则 | `a2-circuit/rules.json` | **外置可改**：电源/地命名、芯片引脚规则、网络关键词、互斥角色对 |

`chip_pins.json` 结构：

```json
{
  "designator": "U1",
  "pins": [
    { "pin": "1", "name": "VDD" },
    { "pin": "2", "name": "PA0" }
  ]
}
```

**生成骨架**：不必手写——先跑 a1 解析出网表，再运行生成器从网表 MCU 符号引脚自动生成骨架，
人工核对 `type` 与功能后使用：

```bash
python scripts/chip_pins_generate.py --workspace <工作区> [--mcu-designator U1] [--force]
python scripts/chip_pins_generate.py --workspace <工作区> --from csv --csv pins.csv
```

CSV 列：`pin,name[,type]`。注意 SVD / SDK 头文件不含物理引脚号与引脚名（只描述外设与寄存器），
因此不作为 chip_pins 来源；生成器不会覆盖已有文件（`--force` 才覆盖）。

## 输出

`.embedded-agent/schematic/circuit_facts.json`：

```json
{
  "schema": "embedded-agent.circuit_facts.v1",
  "mcu": "U1",
  "verified_pin_count": 0,
  "nc_pin_count": 6,
  "pin_count": 48,
  "pins": [
    { "designator": "U1", "pin": "2", "pin_name": "PA0", "pin_type": "BIDIRECTIONAL",
      "net": "LED", "role": "gpio", "status": "derived",
      "derivation": ["芯片定义引脚名 PA0"],
      "refutable_by": "若芯片引脚定义 U1.2（PA0）有误，本判定作废",
      "note": "端口名规则 ^P[A-H][0-9]{1,2}$" }
  ],
  "conflicts": [
    { "severity": "error", "kind": "single_driver_violation", "detail": "网络 BUS 上有 2 个 output 引脚同时驱动（U1.9, U2.3）" }
  ],
  "open_questions": [
    { "designator": "U1", "pin": "11", "net": "XYZ", "current_role": "unknown",
      "question": "引脚 U1.11（Q9）接 XYZ，功能是什么？",
      "needed_evidence": "补充 chip_pins.json 中该引脚的定义名或确认网络命名" }
  ]
}
```

同时落盘 `.embedded-agent/schematic/open_questions.json`，供人工/AI 回答后补充
`chip_pins.json` 再重跑收敛。

## 推断理论

**电气事实优先，名字只作弱线索**（自上而下，先命中先定）：

1. **NC**：网表无连接 → `nc`（verified）
2. **电源轨传播**：所在网络含 power 电气引脚 → 电源域成员（derived，电源/地类别按网络名细分；
   名字无法细分时挂 `open_questions`）
3. **芯片功能定义匹配**：引脚名匹配 reset/clock/debug/boot/wake 规则（derived；网络名与定义名
   双源一致时依据链更强）
4. **网络名语义关键词**（guessed，可能误判）
5. **端口名规则**：PA0 类只表明是 GPIO 引脚（derived，不含功能语义）
6. **无线索** → `unknown`（guessed）并进入 `open_questions`

## 证据分级（status 三档，每条结论可证伪）

| 等级 | 含义 | 推翻条件 |
|---|---|---|
| `verified` | 机器可检验的电气事实（NC、覆盖门禁的确定性结论） | 网表解析遗漏时作废 |
| `derived` | 双源印证或规则推导（电气类型+命名、芯片定义匹配） | 对应源（定义/电气提取）有误时作废 |
| `guessed` | 纯名字语义，人工确认后才能升级 | 命名与实际功能不符时作废 |

每条结论强制携带 `derivation`（依据链）与 `refutable_by`（推翻条件）。

## 冲突分级

电路不变量（基于电气类型，机器可检验）：

| 检查 | severity | 说明 |
|---|---|---|
| 单驱动不变量 | `error` | 同一网络 ≥2 个 output 类引脚同时驱动 |
| 三态共网 | `info` | ≥2 个三态引脚，确认总线复用 |
| 电源特征缺失 | `warning` | MCU 电源类引脚所在网络无 power 电气特征 |

名字级弱检查：电源引脚接地网络、复位悬空 = `warning`；互斥角色对共网 = `info`
（只提示复用意图）；芯片引脚定义缺失记入 `warnings`。

## 执行

```bash
python scripts/circuit_build.py --workspace <工作区>
```

## 禁止事项

- 只读网表，不修改 a1 的产物
- 不修改 `chip_pins.json`（用户维护）
- 不臆造引脚角色：推断不出就标 `unknown` 并挂 `open_questions`，等待补充证据后重跑收敛
- 不把 `guessed` 当事实用：下游消费 `guessed` 结论时必须提示人工确认
- 只写 `state.json` 的 `a2-circuit` 字段
