# dsh-plugin-embedded-agent

embedded-agent 技能集（23 个 skill）的 DSH 插件包。安装后在 DSH 里通过随包 skill provider 加载全部技能。

## 目录

```
plugin/
├── package.json            # dsh.bundle.patch 指向 cordis.patch.yml
├── cordis.patch.yml        # 插入 embedded-agent 插件行
├── index.js                # Host 插件：注册 skill provider，扫描 ./skills
├── skills/                 # 由 scripts/sync-skills.mjs 从 ../../embedded-agent 同步，不手改
├── locale/{zh,en}.json     # 插件页标题、描述、详情指针
├── icon.svg
├── docs/DETAIL.md
├── scripts/sync-skills.mjs
└── tests/provider.test.mjs
```

## 开发

```bash
# 同步技能（默认源：../../embedded-agent，可传路径覆盖）
node scripts/sync-skills.mjs

# 单测
node --test
```

同步规则：拷贝 `SKILL.md` 和运行资源（`scripts/`、`references/`、`schemas/` 等），排除 `config.json`、`tests/`、`README*.md`、`__pycache__`。

## 安装到 DSH

### 方式一：插件页「添加插件」（本地目录）

1. 打开 DeepSeek Harness 桌面端，左侧栏点 **插件**。
2. 点 **添加插件**（或展开箭头选择 **安装第三方插件**）。
3. 输入框粘贴本目录的绝对路径（不带引号）：

   ```
   D:\stone\appdata\WorkBuddyData\embeddedskill\dsh-agent\plugin
   ```

4. 确认预览显示包名 `dsh-plugin-embedded-agent`、版本 `0.1.0`，点 **安装**。
5. 安装完成后点 **立即启用**；若提示需要重启则重启桌面端。
6. 新建一个会话，输入 `/` 应能看到 23 个技能；插件页出现「embedded-agent 嵌入式开发」卡片。

本地目录安装是 `link:` 依赖：改了本目录文件（含重新 `sync` 后的 `skills/`）后，重启桌面端或重新启用即可生效。

> **已知坑（本地目录安装）**：若 `~/.dsh` 是指向另一磁盘的 junction/符号链接，且插件目录与 `.dsh` 在同一磁盘，pnpm 会在 profile 的 `node_modules` 里写**相对**符号链接，DSH 用 `C:\Users\<你>\.dsh` 路径解析时找不到包，插件页报
> `dsh: cannot resolve profile bundle "dsh-plugin-embedded-agent"`。
> 绕过方式：用 tarball 安装（`npm pack` 后用插件页添加 `.tgz`），pnpm 解压为真实目录，不受影响。
>
> ```bash
> npm pack --pack-destination ../dist
> # 插件页「添加插件」输入：D:\...\dsh-agent\dist\dsh-plugin-embedded-agent-0.1.0.tgz
> ```

### 方式二：CLI

```bash
dsh plugin --profile desktop add "D:/stone/appdata/WorkBuddyData/embeddedskill/dsh-agent/plugin"
```

### 方式三：发布 npm 后按包名安装（最终分发形态）

发布到 npm 后，用户在插件页「添加插件」里直接输入包名即可：

```
dsh-plugin-embedded-agent
```

或命令行：

```bash
dsh plugin --profile desktop add dsh-plugin-embedded-agent
```

发布步骤（本目录已带 `files` 白名单）：

```bash
cd dsh-agent/plugin
npm publish --access public
```

后续升级用版本号（`npm version patch` 后重新 publish）；本地目录方式升级则是重新 `sync` 后重启。

### 方式四：Git 仓库安装

仓库推到 GitHub 后，插件页填写 Git 地址或执行：

```bash
dsh plugin --profile desktop add "github:<owner>/<repo>#<commit>"
```

插件包若在仓库子目录（如 `plugin/`），spec 需带 `path:` 指向该子目录，且安装时固定到完整 commit。

## 环境级配置

插件包不携带本机 `config.json`。首次运行 `w1-workflow` preflight 返回 `config_required` 属正常闸门，按提示把工具路径写入**已安装副本**的 `skills/<skill>/config.json`（如 c1-gcc 的 `cmake_exe` / `toolchain_path` / `env`、c2-jlink 的 `exe`），再重跑 preflight。

重装或升级插件会覆盖 profile 的 `node_modules` 副本，这些本机配置需重新填写或拷贝。

## 验证记录

- 2026-12-19：隔离 `DSH_HOME` 下 `dsh plugin --profile web add <本目录>` 安装成功；`--dump-config` 组合结果包含 `embedded-agent` 行；`dsh --profile web --no-open --port 0` 启动无报错；`node --test` 7 项通过。
- 2026-12-19：桌面端 tarball 安装成功（`application: applied`，`enabled: true`）；会话内 `/a1-schematic` 跑通 demo-project 原理图（3 元件 / 8 网络 / 12 引脚）；补齐 c1-gcc / c2-jlink 环境级配置后 `w1-workflow` preflight 返回 `status: ok`。
