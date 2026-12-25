# embedded-agent 嵌入式开发插件

把 embedded-agent 技能集随插件包交付给 DeepSeek Harness。

## 提供的能力

插件注册一个随包技能提供方，安装后以下 23 个技能出现在技能目录中：

| 阶段 | 技能 |
|---|---|
| A 原理图与硬件事实 | `a1-schematic` `a2-circuit` `a3-pinmap` `a4-power` `a5-clock` |
| B 代码生成与校验 | `b0-standard` `b1-scaffold` `b2-driver` `b3-validate` |
| C 构建与烧录调试 | `c1-gcc` `c1-keil` `c1-eide` `c1-aw313` `c2-jlink` `c2-openocd` `c2-probe-rs` `c2-jieli-isd` |
| D 外设与主机工具 | `d1-can` `d1-net` `d1-serial` `d2-ssh` `d2-terminal` |
| W 流程编排 | `w1-workflow` |

技能连同其 `scripts/`、`references/`、`schemas/` 资源一起随包发布，技能正文通过 `resourceBase` 指向自身目录。

## 使用

- 自然语言提出需求，例如「读一下 hardware/demo_board.kicad_sch」「用 w1-workflow 跑 preflight」。
- 或显式调用 `/w1-workflow`、`/a1-schematic`。

## 不包含

- 不预置任何模型 provider 或 API key，由用户在 DSH 设置中自行配置。
- 不随包携带本机 `config.json`；需要环境级配置的技能自行把 `config.example.json` 复制为 `config.json`。

## 限制

- 技能脚本依赖本机 Python 3 与对应工具链，由 DSH 的终端/命令执行环境提供。
- 技能正文与脚本以 embedded-agent 业务仓库为准；本插件只做打包与下发。

## 关于作者

**作者公众号：石头AI工程笔记**

专注嵌入式 AI 开发与工程化实践：把 AI 写代码、查芯片手册、编译、烧录、调试串成可复用、可验证的工作流，并持续分享实操记录。

微信扫一扫，或搜一搜公众号「石头AI工程笔记」，一起交流嵌入式 AI 开发与本项目实践：

![石头AI工程笔记公众号二维码](./assets/wechat-oa-qr.png)
