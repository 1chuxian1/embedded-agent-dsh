---
name: a1-schematic
description: >-
  原理图读取 skill：把 Altium（.SchDoc/.PrjPcb）、KiCad（.kicad_sch）或 PDF 原理图
  解析成 EDA 无关的通用网表，输出元件、网络与引脚级连接，供后续电路核验与板级描述使用。
  当用户提到读原理图、解析 SchDoc、提取网表、引脚连接、元件清单、BOM、原理图 PDF 时触发，
  也兼容 /a1-schematic 显式调用。
argument-hint: "[build] [--schematic PATH] [--eda-tool altium|kicad|pdf]"
---

# a1-schematic · 原理图读取

> 阶段 A1 · 数据输入

把原理图源文件或 PDF 解析成 **EDA 无关的通用网表**，写入
`.embedded-agent/schematic/netlist.json`，并把路径与统计写入
`.embedded-agent/state.json` 的 `a1-schematic` 字段。下游 a2-circuit 消费该网表。

## 支持的输入

| 格式 | 扩展名 | 读取方式 | 依赖 |
|---|---|---|---|
| Altium | `.SchDoc` / `.PrjPcb` | `readers/altium.py` | `altium-monkey`（可选，AGPL） |
| KiCad | `.kicad_sch` / `.sch` | `readers/kicad.py` | 无（纯标准库） |
| PDF | `.pdf` | `readers/pdf.py` | `pdfplumber`（可选） |

三种读取器都输出同一份网表结构，下游无需感知来源。

## 配置

工程级配置写在 `.embedded-agent/config.json` 的 `a1-schematic` 段：

```json
{
  "a1-schematic": {
    "schematic_path": "hardware/board.SchDoc",
    "eda_tool": "altium",
    "output_dir": ".embedded-agent/schematic"
  }
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `schematic_path` | 是 | 原理图路径（相对 config.json 或工作区） |
| `eda_tool` | 否 | `altium` / `kicad` / `pdf`；缺省按扩展名推断 |
| `output_dir` | 否 | 产物目录，默认 `.embedded-agent/schematic` |

参数优先级：CLI > 工程级配置 > skill `config.json` > 按扩展名推断。

## 网表结构

```json
{
  "schema": "embedded-agent.netlist.v1",
  "eda_tool": "altium",
  "parse_status": "success",
  "statistics": { "component_count": 57, "net_count": 84, "pin_count": 312 },
  "components": [
    { "designator": "U1", "value": "STM32F103C8T6",
      "pins": [ { "pin": "5", "pin_name": "PA0", "pin_type": "IO", "net": null } ] }
  ],
  "nets": [
    { "name": "VCC", "auto_named": false,
      "terminals": [ { "designator": "U1", "pin": "1", "pin_name": "VCC", "pin_type": "POWER" } ] }
  ]
}
```

**关键契约**：未连接任何网络的引脚必须保留，且 `net` 为 `null`。这是 a2 引脚覆盖门禁的基础。

## 执行

```bash
# 用工程配置
python scripts/schematic_build.py --workspace <工作区>

# 临时指定文件与读取器（不回写配置）
python scripts/schematic_build.py --schematic hw/board.kicad_sch --eda-tool kicad --workspace .
```

## 禁止事项

- 不修改 `config.json`（只读）
- 不读写 `state.json` 中其他 skill 的字段，只写 `a1-schematic`
- 解析失败时不得留下半成品网表
- 不臆造连接：PDF 只提取可确认的位号与网络标号，缺信息写 `warnings`
