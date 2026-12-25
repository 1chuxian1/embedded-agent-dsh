<!-- 三选一入口，与个人主页 1chuxian1/1chuxian1 保持一致 -->

## 🧭 第一次来？三选一

| 你是谁 | 直接去哪 |
|:--|:--|
| **只想用，不想折腾** | **[embedded-agent Desktop](https://github.com/1chuxian1/embedded-agent-desktop/releases/latest)** → 下载 `embedded-agent-Desktop-*-x64-Setup.exe`，双击安装即用，23 个技能已内置 |
| **已有自己的 Agent 框架** | **[embedded-agent](https://github.com/1chuxian1/embedded-agent)** → 23 个 Skill，`npx skills add https://github.com/1chuxian1/embedded-agent -g -y` 装进 Claude Code / Codex / TRAE / Cursor |
| **想二次开发 / 自己打包** | **[embedded-agent-dsh](https://github.com/1chuxian1/embedded-agent-dsh)**（就是这里）→ DSH 插件包（`plugin/`）与品牌/人格外观层（`overlay/`）；偏离账单 `FORK.md` 暂未公开，可提 Issue 索取 |

你现在在 **embedded-agent-dsh** —— 三个仓库里的「DSH 打包形态」：技能从 `embedded-agent` 同步，桌面壳在 `embedded-agent-desktop`。

<img src="./assets/four-stage-loop.svg" alt="A 硬件理解 → B 代码生成 → C 构建烧录 → D 调试观测，四阶段闭环" width="680">

三个仓库是同一套东西的三种交付形态：**技能是唯一事实源**（`embedded-agent`），本仓库是 DeepSeek Harness 的打包形态，Desktop 是插件 + 桌面壳的成品安装包。
四阶段跑通的最小示例在 `embedded-agent` 的 **[examples/demo-project](https://github.com/1chuxian1/embedded-agent/tree/main/examples/demo-project)**：一块 STM32F103C8 demo 板，从原理图到 ELF 三步复现——本文末尾的验证记录就是跑它得到的。

以上全部设计思路与实际产品演示，都更新在公众号「**石头AI工程笔记**」——微信搜一搜同名公众号，或扫文末二维码。

---

<div align="center">

简体中文 | [English](./README.en.md)

# embedded-agent-dsh — 把 embedded-agent 装进 DeepSeek Harness

**一条命令，把 23 个嵌入式 AI 开发调试技能装进 DeepSeek Harness（DSH）。**

[![MIT License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](./plugin/LICENSE)
[![Status](https://img.shields.io/badge/status-alpha-orange?style=flat-square)]()
[![npm](https://img.shields.io/npm/v/dsh-plugin-embedded-agent?style=flat-square&label=npm)](https://www.npmjs.com/package/dsh-plugin-embedded-agent)
[![DSH](https://img.shields.io/badge/dsh-%3E%3D0.3.0--rc.2-4b6bfb?style=flat-square)]()

</div>

---

> [!NOTE]
> **来源说明**：本仓库是 [embedded-agent](https://github.com/1chuxian1/embedded-agent) 的 DeepSeek Harness 交付形态。技能内容来自 `embedded-agent`（基于 [zhinkgit/embeddedskills](https://github.com/zhinkgit/embeddedskills) MIT 协议二次开发，原作者 [luhao200](https://github.com/zhinkgit)），本仓库只做插件打包、分发与后续桌面应用，不改技能业务逻辑。
> 本项目为独立维护的社区项目，与 DeepSeek / DeepSeek Harness 官方**无隶属、合作、授权或背书关系**。

## 这个项目是什么

`embedded-agent` 是一套嵌入式 AI 开发调试技能集：读原理图 → 电路核验 → 四层架构代码生成 → 构建 → 烧录 → 调试观测。本仓库把它打包成 DeepSeek Harness 插件（npm bundle，`dsh-plugin-embedded-agent`），安装后 23 个技能直接进入 DSH 会话技能目录。

技能资产的**唯一事实源**仍是 `embedded-agent` 仓库；本仓库的 `plugin/skills/` 是同步副本，`embedded-agent` 更新后重新同步即可。

## 插件提供的能力

| 阶段 | 技能 |
|---|---|
| A 原理图与硬件事实 | `a1-schematic` `a2-circuit` `a3-pinmap` `a4-power` `a5-clock` |
| B 代码生成与校验 | `b0-standard` `b1-scaffold` `b2-driver` `b3-validate` |
| C 构建与烧录调试 | `c1-gcc` `c1-keil` `c1-eide` `c1-aw313` `c2-jlink` `c2-openocd` `c2-probe-rs` `c2-jieli-isd` |
| D 外设与主机工具 | `d1-can` `d1-net` `d1-serial` `d2-ssh` `d2-terminal` |
| W 流程编排 | `w1-workflow` |

- 每个技能连同 `scripts/`、`references/`、`schemas/` 资源随包发布，通过 `resourceBase` 定位自身目录。
- 不预置任何模型 provider 或 API key，模型在 DSH 设置里由用户自行配置。
- 不随包携带本机 `config.json`（含本机路径）；技能需要的环境级配置按 `config.example.json` 自行填写。

## 安装

支持以下全部安装方式，任选其一：

| 方式 | 适合谁 | 入口 | 说明 |
|---|---|---|---|
| **① npm 包名（推荐）** | 普通用户 | 插件页「添加插件」输入包名 / `dsh plugin add` | 需已发布到 npm；卸载重装即可升级 |
| **② tarball 包** | 离线、内网、本机联调 | 插件页输入 `.tgz` 绝对路径 / `dsh plugin add <tgz>` | 从 GitHub Release 下载，或 `npm pack` 自行打包 |
| **③ Git 仓库** | 想固定到某次提交 | 插件页输入 Git 地址 / `dsh plugin add "github:...#commit&path:/plugin"` | 需从仓库子目录 `plugin/` 安装 |
| **④ 本地目录** | 本地开发调试 | 插件页输入本目录绝对路径 / `dsh plugin add <目录>` | `link:` 方式，改动需重启或重新启用 |

### 方式一：npm 包名（推荐）

DSH 桌面端左侧栏 → **插件** → **添加插件** → 输入：

```
dsh-plugin-embedded-agent
```

确认预览为 `dsh-plugin-embedded-agent`，点 **安装** → **立即启用**（必要时重启桌面端）。命令行等价写法：

```bash
dsh plugin --profile desktop add dsh-plugin-embedded-agent
```

### 方式二：tarball 包

从 [GitHub Releases](https://github.com/1chuxian1/embedded-agent-dsh/releases) 下载 `dsh-plugin-embedded-agent-<版本>.tgz`，或在仓库的 `plugin/` 目录自行打包：

```bash
cd plugin
npm pack --pack-destination ../dist
```

然后在插件页「添加插件」输入 `.tgz` 的绝对路径，或：

```bash
dsh plugin --profile desktop add "D:/path/to/dsh-plugin-embedded-agent-0.1.0.tgz"
```

### 方式三：Git 仓库（固定 commit）

插件包位于仓库的 `plugin/` 子目录，使用 pnpm 的 `path:` 语法并把 `<commit>` 换成完整提交哈希：

```bash
dsh plugin --profile desktop add "github:1chuxian1/embedded-agent-dsh#<commit>&path:/plugin"
```

或在插件页「添加插件」里填入去掉 `dsh plugin --profile desktop add` 后的那一段：

```
github:1chuxian1/embedded-agent-dsh#<commit>&path:/plugin
```

### 方式四：本地目录（开发调试）

在插件页输入本仓库 `plugin/` 目录的绝对路径，例如：

```
D:\path\to\embedded-agent-dsh\plugin
```

或：

```bash
dsh plugin --profile desktop add "D:/path/to/embedded-agent-dsh/plugin"
```

> [!WARNING]
> 若 `~/.dsh` 是指向另一磁盘的 junction/符号链接，且插件目录与 `.dsh` 同盘，pnpm 会写**相对**符号链接，DSH 从 `C:\Users\<你>\.dsh\...` 解析时找不到包，插件页报
> `dsh: cannot resolve profile bundle "dsh-plugin-embedded-agent"`。
> 这种情况请改用方式二（tarball）；npm 包名与 Git 安装不受影响。

### 安装后确认

1. 插件页出现「embedded-agent 嵌入式开发」卡片，开关为开启状态。
2. 新建会话，输入 `/` 能看到 23 个技能（`/a1-schematic` … `/w1-workflow`）。
3. 发一句「列出你当前可用的技能名称」，回答应包含这 23 个名字。

## 使用

在 DSH 会话里用自然语言或 `/技能名` 调用，两种用法：

**单步模式**（逐个技能执行、便于观察每一步）：

```
/a1-schematic 解析 hardware/demo_board.kicad_sch，EDA 工具 kicad
/a2-circuit   → /a3-pinmap → /a4-power → /a5-clock
/b1-scaffold  → /b2-driver → /b3-validate
/c1-gcc configure → /w1-workflow build → /w1-workflow build-flash
```

**编排模式**（`w1-workflow` 一次串一个阶段，推荐）：

| 一句话 | 实际串联 |
|---|---|
| `/w1-workflow` 跑 `verify-hardware` | a1 → a2 → a3 → a4 → a5，产出 `board.yaml` |
| `/w1-workflow` 跑 `generate-firmware --compile` | b1 → b2 → b3，并触发 c1-gcc configure + build |
| `/w1-workflow` 跑 `build-flash` | 预检 → 增量 build → ELF 尺寸分析 → 停在烧录确认闸门 `needs_confirm` |
| `/w1-workflow` 跑 `build-flash --confirm`（需接线） | 确认后真正调用烧录后端 |

前提：`.embedded-agent/config.json` 已包含工程级配置（原理图路径、`c1-gcc` 的 project/preset/limits、`preferred_build`/`preferred_flash`、`c2-jlink.device`），`chip_pins.json` 已生成并由人工核对。缺配置时预检会返回 `config_required` 与待问清单，按提示回答即可。

### 环境级配置

工具链路径（`c1-gcc` 的 `cmake_exe` / `toolchain_path` / `env`、`c2-jlink` 的 `exe` 等）不随插件发布，首次构建前按 `skills/<skill>/config.example.json` 写入**已安装副本**的 `skills/<skill>/config.json`（或按 `w1-workflow` 的 `config_required` 提示填写）。

> 重装或升级插件会覆盖 profile 的 `node_modules` 副本，已填写的本机配置需要重新填写或拷贝。

## 更新 embedded-agent 技能

`plugin/skills/` 是 `embedded-agent` 的同步副本。业务仓库更新后：

```bash
# 1. 更新业务仓库（本地合并或 git pull）
# 2. 重新同步技能（默认源 ../../embedded-agent，可传路径覆盖）
node plugin/scripts/sync-skills.mjs
# 3. 跑插件单测
cd plugin && node --test
# 4. 需要发版时：递增版本并按下方流程发布
```

同步脚本会拷贝 `SKILL.md` 与运行资源，排除 `config.json`、`tests/`、`README*.md`、`__pycache__`，并校验 frontmatter `name` 与目录名一致。

## 发布新版本

版本号遵循 SemVer，`plugin/package.json` 的 `version` 与 Git tag、npm 版本保持一致：

```bash
cd plugin
npm version patch --no-git-tag-version   # 改版本号（或手动编辑 package.json）
node scripts/sync-skills.mjs && node --test
npm publish --access public              # 需先 npm login
cd ..
git add -A && git commit -m "release: v0.1.1" && git tag v0.1.1 && git push --follow-tags
npm pack ./plugin --pack-destination ./dist
# 在 GitHub Releases 为 v0.1.1 上传 dist/dsh-plugin-embedded-agent-0.1.1.tgz
```

- npm 版用户：插件页卸载后重新安装（或 `dsh plugin remove` + `add`）即可升级。
- tarball / 本地目录用户：重新安装新版本包。
- 升级前提醒：已安装副本里的 `skills/<skill>/config.json` 会随重装重置，需要重新填写。

## 仓库结构

```
embedded-agent-dsh/
├── plugin/                 # DSH 插件包（npm bundle）
│   ├── package.json        # dsh.bundle.patch 指向 cordis.patch.yml
│   ├── cordis.patch.yml    # 插入 embedded-agent 插件行
│   ├── index.js            # Host 插件：注册随包 skill provider
│   ├── skills/             # 从 embedded-agent 同步的 23 个技能（不手改）
│   ├── locale/{zh,en}.json # 插件页标题 / 描述 / 详情指针
│   ├── icon.svg
│   ├── docs/DETAIL.md      # 插件详情页（含公众号）
│   ├── scripts/sync-skills.mjs
│   └── tests/provider.test.mjs
├── overlay/                # 桌面端预置外观层（DSH bundle）：品牌槽位与部署人格
├── .gitignore
└── README.md / README.en.md
```

## 开发

要求 Node.js `^22.19` 或 `>=24`；DSH 需 `>=0.3.0-rc.2 <0.4.0-0`。

```bash
cd plugin
node scripts/sync-skills.mjs   # 同步技能
node --test                    # 7 项单测
```

## 验证记录（DSH Desktop 0.3.0-rc.2）

- tarball 通过插件页安装成功，插件行 `application: applied`、`enabled: true`。
- 会话内 `/` 可见 23 个技能；`/a1-schematic` 解析 demo 原理图：3 元件 / 8 网络 / 12 引脚。
- 全链路实测：a1→a5 硬件事实；b1（18 文件）/ b2（uart 3 文件）/ b3（0 error / 0 warning，含 configure+build）；`w1 build` 成功；`w1 build-flash` 停在 `needs_confirm`（Flash 1.32% / RAM 7.93%）。
- 快捷路径实测：`verify-hardware` → `generate-firmware --compile` → `build-flash` 三句跑通。

## 关注公众号

关注公众号「石头AI工程笔记」，一起交流嵌入式 AI 开发与本项目实践：

![石头AI工程笔记公众号二维码](./assets/wechat-oa-qr.png)

---

> 有问题请提 [GitHub Issues](https://github.com/1chuxian1/embedded-agent-dsh/issues)，欢迎贡献 PR。
