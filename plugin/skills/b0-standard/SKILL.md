---
name: b0-standard
description: >-
  嵌入式软件架构与编码规范（知识型 skill，贯穿整个编码生命周期）。
  定义四层架构（BSP/抽象/业务/调度）的职责边界与允许/禁止清单、五条编码原则、
  禁忌清单、命名约定、board_config.h 规范与调度档位决策。
  在生成工程骨架、生成外设驱动、校验生成代码、手写或修改任何嵌入式 C 代码前加载；
  C/D/E 阶段 skill 编码行为同样遵循本规范。
argument-hint: "[architecture|rules|checklist]（无参数时输出规范索引）"
---

# b0-standard · 架构与编码规范

> 阶段 B0 · 全生命周期编码约束

本 skill 是嵌入式 C 代码组织方式的单一事实来源：B 阶段三个生成 skill 生成前必读，
b3-validate 的校验规则由本文派生，C/D/E 阶段以及 AI 手写、修改业务代码时同样适用。

思想来源：架构理念提炼自李肖遥《过人来总结的嵌入式软件架构设计理念》（微信公众号），
全文自撰重写，未拷贝原文，见 [references/sourcing.md](references/sourcing.md)。

## 规范索引

| 文件 | 内容 | 何时读 |
|---|---|---|
| [architecture.md](references/architecture.md) | 四层架构定义与每层允许/禁止清单 | 设计或生成目录结构前 |
| [golden-rules.md](references/golden-rules.md) | 五条编码原则 → 可执行规则条目 | 生成/审查任何模块时 |
| [pitfalls.md](references/pitfalls.md) | 六个禁忌场景与规避方式 | 生成/审查任何模块时 |
| [naming.md](references/naming.md) | 命名与目录约定 | 新建文件、命名函数/宏时 |
| [board-config.md](references/board-config.md) | board_config.h 规范 | 生成配置头文件、写硬件相关常量时 |
| [scheduling.md](references/scheduling.md) | 调度档位决策表 | 搭建调度层、新增任务时 |
| [review-checklist.md](references/review-checklist.md) | 生成/修改代码后的自检清单 | 每次代码落盘后 |

## 执行

本 skill 无脚本、无产物，只提供规范文本。校验由 b3-validate 执行：
[architecture.md](references/architecture.md) 的分层边界、[golden-rules.md](references/golden-rules.md)
的中断与硬编码条目，对应 b3 的分层越界、中断黑名单、魔法数字等 lint 规则。

## 禁止事项

- 不得在本 skill 内编写代码或脚本（知识型 skill，校验归 b3-validate）
- 不得绕过规范直接写代码：任何嵌入式 C 代码落盘前，分层归属与命名必须能对上本规范
- 不得把 `guessed` 级硬件事实（见 a2-circuit）直接写死进代码，必须先经人工确认
