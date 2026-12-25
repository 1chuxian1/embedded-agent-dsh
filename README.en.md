<!-- Three-way entry, kept in sync with the profile page 1chuxian1/1chuxian1 -->

## 🧭 First time here? Pick one of three

| Who you are | Where to go |
|:--|:--|
| **Just want to use it** | **[embedded-agent Desktop](https://github.com/1chuxian1/embedded-agent-desktop/releases/latest)** → download `embedded-agent-Desktop-*-x64-Setup.exe`, install and run; all 23 skills are bundled |
| **Already have your own agent stack** | **[embedded-agent](https://github.com/1chuxian1/embedded-agent)** → 23 skills, install with `npx skills add https://github.com/1chuxian1/embedded-agent -g -y` into Claude Code / Codex / TRAE / Cursor |
| **Want to fork, extend or package** | **[embedded-agent-dsh](https://github.com/1chuxian1/embedded-agent-dsh)** (this repo) → DSH plugin bundle (`plugin/`) and brand/persona overlay (`overlay/`); the `FORK.md` deviation ledger is not published yet — request it via Issue |

You are in **embedded-agent-dsh** — the DeepSeek Harness packaging of the three repositories: skills are synced from `embedded-agent`, the desktop shell lives in `embedded-agent-desktop`.

<img src="./assets/four-stage-loop.svg" alt="Four-stage loop: A hardware facts, B code generation, C build and flash, D debug and observe" width="680">

The three repositories are three delivery forms of one thing: **the skills repo is the single source of truth** (`embedded-agent`), this repository packages it for DeepSeek Harness, and Desktop is the plugin plus a desktop shell shipped as an installer.
A runnable minimal example lives in `embedded-agent`: **[examples/demo-project](https://github.com/1chuxian1/embedded-agent/tree/main/examples/demo-project)** — one STM32F103C8 demo board, schematic → ELF in three steps. The verification record at the end of this README comes from running it.

All design notes and product demos are posted on the WeChat Official Account "石头AI工程笔记" (Stone AI Engineering Notes) — search that name in WeChat, or scan the QR code at the bottom.

---

<div align="center">

[简体中文](./README.md) | English

# embedded-agent-dsh — embedded-agent for DeepSeek Harness

**Install 23 embedded AI development and debugging skills into DeepSeek Harness (DSH) with one command.**

[![MIT License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](./plugin/LICENSE)
[![Status](https://img.shields.io/badge/status-alpha-orange?style=flat-square)]()
[![npm](https://img.shields.io/npm/v/dsh-plugin-embedded-agent?style=flat-square&label=npm)](https://www.npmjs.com/package/dsh-plugin-embedded-agent)
[![DSH](https://img.shields.io/badge/dsh-%3E%3D0.3.0--rc.2-4b6bfb?style=flat-square)]()

</div>

---

> [!NOTE]
> **Source statement**: This repository is the DeepSeek Harness delivery form of [embedded-agent](https://github.com/1chuxian1/embedded-agent). The skills come from `embedded-agent` (a derivative of [zhinkgit/embeddedskills](https://github.com/zhinkgit/embeddedskills) under MIT, original author [luhao200](https://github.com/zhinkgit)). This repository only packages and distributes them as a DSH plugin (and a desktop app later); it does not change the skill logic.
> This is an independent community project with **no affiliation, partnership, authorization or endorsement** from DeepSeek or DeepSeek Harness.

## What this project is

`embedded-agent` is a set of embedded AI development and debugging skills: read schematics → verify circuits → generate layered firmware → build → flash → debug and observe. This repository packages it as a DeepSeek Harness plugin (npm bundle, `dsh-plugin-embedded-agent`); after installation the 23 skills appear in the DSH session skill catalog.

The single source of truth for skills remains the `embedded-agent` repository; `plugin/skills/` here is a synced copy.

## Skills provided by the plugin

| Stage | Skills |
|---|---|
| A Hardware facts | `a1-schematic` `a2-circuit` `a3-pinmap` `a4-power` `a5-clock` |
| B Code generation | `b0-standard` `b1-scaffold` `b2-driver` `b3-validate` |
| C Build, flash, debug | `c1-gcc` `c1-keil` `c1-eide` `c1-aw313` `c2-jlink` `c2-openocd` `c2-probe-rs` `c2-jieli-isd` |
| D Peripheral and host tools | `d1-can` `d1-net` `d1-serial` `d2-ssh` `d2-terminal` |
| W Orchestration | `w1-workflow` |

- Each skill ships with its `scripts/`, `references/` and `schemas/` resources; `resourceBase` points to its own directory.
- No model provider or API key is bundled; configure the model in DSH settings.
- Machine-local `config.json` files are not shipped; copy `config.example.json` and fill in local tool paths when needed.

## Installation

All installation methods are supported:

| Method | For whom | Entry | Notes |
|---|---|---|---|
| **1. npm package name (recommended)** | Regular users | Plugins → Add plugin → package name / `dsh plugin add` | Requires the npm publish; upgrade by remove and reinstall |
| **2. Tarball** | Offline / local testing | Plugins → Add plugin → absolute `.tgz` path / `dsh plugin add <tgz>` | Download from GitHub Releases or build with `npm pack` |
| **3. Git repository** | Pin to a specific commit | `dsh plugin add "github:...#commit&path:/plugin"` | Package lives in the `plugin/` subdirectory |
| **4. Local directory** | Local development | Plugins → Add plugin → absolute path to `plugin/` | Installed as a `link:` dependency; restart or re-enable after edits |

### 1. npm package name (recommended)

Open DSH, choose **Plugins** in the sidebar, click **Add plugin**, and enter:

```
dsh-plugin-embedded-agent
```

Confirm the preview shows `dsh-plugin-embedded-agent`, click **Install**, then **Enable now** (restart DSH if asked). CLI equivalent:

```bash
dsh plugin --profile desktop add dsh-plugin-embedded-agent
```

### 2. Tarball

Download `dsh-plugin-embedded-agent-<version>.tgz` from [GitHub Releases](https://github.com/1chuxian1/embedded-agent-dsh/releases), or build it from `plugin/`:

```bash
cd plugin
npm pack --pack-destination ../dist
```

Then enter the absolute `.tgz` path in the Add plugin dialog, or run:

```bash
dsh plugin --profile desktop add "D:/path/to/dsh-plugin-embedded-agent-0.1.0.tgz"
```

### 3. Git repository (pinned commit)

The plugin package is in the `plugin/` subdirectory. Use pnpm's `path:` syntax with a full commit hash:

```bash
dsh plugin --profile desktop add "github:1chuxian1/embedded-agent-dsh#<commit>&path:/plugin"
```

Or paste the spec (without the CLI prefix) into the Add plugin dialog:

```
github:1chuxian1/embedded-agent-dsh#<commit>&path:/plugin
```

### 4. Local directory (development)

Enter the absolute path of `plugin/` in the Add plugin dialog, for example:

```
D:\stone\appdata\WorkBuddyData\embeddedskill\dsh-agent\plugin
```

or run:

```bash
dsh plugin --profile desktop add "D:/path/to/embedded-agent-dsh/plugin"
```

> [!WARNING]
> If `~/.dsh` is a junction/symlink to another drive and the plugin directory is on the same drive as `.dsh`, pnpm writes a **relative** symlink that DSH cannot resolve through `C:\Users\<you>\.dsh\...`, failing with
> `dsh: cannot resolve profile bundle "dsh-plugin-embedded-agent"`.
> Use a tarball instead in that case; npm and Git installations are not affected.

### Verify the installation

1. The Plugins page shows the "embedded-agent 嵌入式开发" card, enabled.
2. In a new session, type `/` and you should see the 23 skills (`/a1-schematic` … `/w1-workflow`).
3. Ask "list the skills available to you"; the answer should contain all 23 names.

## Usage

Talk to the agent naturally or invoke `/skill-name`. Two modes:

**Step by step:**

```
/a1-schematic parse hardware/demo_board.kicad_sch with EDA tool kicad
/a2-circuit → /a3-pinmap → /a4-power → /a5-clock
/b1-scaffold → /b2-driver → /b3-validate
/c1-gcc configure → /w1-workflow build → /w1-workflow build-flash
```

**Orchestrated with `w1-workflow` (recommended):**

| Prompt | Chain |
|---|---|
| `/w1-workflow` run `verify-hardware` | a1 → a2 → a3 → a4 → a5, produces `board.yaml` |
| `/w1-workflow` run `generate-firmware --compile` | b1 → b2 → b3 plus c1-gcc configure + build |
| `/w1-workflow` run `build-flash` | preflight → incremental build → ELF size analysis → stops at the `needs_confirm` gate |
| `/w1-workflow` run `build-flash --confirm` (hardware connected) | flashes through the selected flash backend |

Prerequisites: `.embedded-agent/config.json` holds project-level settings (schematic path, `c1-gcc` project/preset/limits, `preferred_build`/`preferred_flash`, `c2-jlink.device`), and `chip_pins.json` exists and has been reviewed. Missing settings are reported by preflight as `config_required` with questions to answer.

### Environment-level configuration

Tool paths (`cmake_exe` / `toolchain_path` / `env` for `c1-gcc`, `exe` for `c2-jlink`, etc.) are not shipped with the plugin. On first use, write them into the installed copy's `skills/<skill>/config.json` following `config.example.json`, or answer the `w1-workflow` `config_required` questions.

> Reinstalling or upgrading the plugin replaces the profile's `node_modules` copy, so machine-local configuration must be filled in or copied again.

## Updating skills from embedded-agent

`plugin/skills/` is a synced copy of `embedded-agent`. After the business repository updates:

```bash
# 1. Update embedded-agent locally (merge or git pull)
# 2. Re-sync skills (default source: ../../embedded-agent; pass a path to override)
node plugin/scripts/sync-skills.mjs
# 3. Run plugin tests
cd plugin && node --test
# 4. Bump the version and publish when ready
```

The sync script copies `SKILL.md` and runtime resources, excludes `config.json`, `tests/`, `README*.md`, `__pycache__`, and validates that the frontmatter `name` matches the directory name.

## Releasing a new version

Versions follow SemVer; keep `plugin/package.json` `version`, Git tag and npm version in sync:

```bash
cd plugin
npm version patch --no-git-tag-version   # or edit package.json manually
node scripts/sync-skills.mjs && node --test
npm publish --access public              # requires npm login
cd ..
git add -A && git commit -m "release: v0.1.1" && git tag v0.1.1 && git push --follow-tags
npm pack ./plugin --pack-destination ./dist
# Upload dist/dsh-plugin-embedded-agent-0.1.1.tgz to the GitHub Release for v0.1.1
```

- npm users: remove and reinstall the plugin (or `dsh plugin remove` + `add`).
- tarball / local-directory users: install the new package.
- Reinstalling resets `skills/<skill>/config.json` in the installed copy; refill machine-local settings afterward.

## Repository layout

```
embedded-agent-dsh/
├── plugin/                 # DSH plugin bundle
│   ├── package.json        # dsh.bundle.patch → cordis.patch.yml
│   ├── cordis.patch.yml    # inserts the embedded-agent row
│   ├── index.js            # host plugin: registers the bundled skill provider
│   ├── skills/             # 23 skills synced from embedded-agent (do not edit)
│   ├── locale/{zh,en}.json # plugin page title / description / detail pointer
│   ├── icon.svg
│   ├── docs/DETAIL.md      # plugin detail page (with WeChat account)
│   ├── scripts/sync-skills.mjs
│   └── tests/provider.test.mjs
├── overlay/                # desktop presentation overlay (DSH bundle): brand slots and deployment persona
├── .gitignore
└── README.md / README.en.md
```

## Development

Requires Node.js `^22.19` or `>=24`; DSH `>=0.3.0-rc.2 <0.4.0-0`.

```bash
cd plugin
node scripts/sync-skills.mjs   # sync skills
node --test                    # 7 unit tests
```

## Verification record (DSH Desktop 0.3.0-rc.2)

- Installed from a tarball through the Plugins page; the plugin row reported `application: applied` and `enabled: true`.
- `/` listed 23 skills in a session; `/a1-schematic` parsed the demo schematic: 3 components / 8 nets / 12 pins.
- Full chain verified: a1→a5 hardware facts; b1 (18 files) / b2 (uart, 3 files) / b3 (0 errors / 0 warnings, including configure+build); `w1 build` succeeded; `w1 build-flash` stopped at `needs_confirm` (Flash 1.32% / RAM 7.93%).
- Fast path verified: `verify-hardware` → `generate-firmware --compile` → `build-flash`.

## Follow the WeChat Official Account

Follow the WeChat Official Account "石头AI工程笔记" (Stone AI Engineering Notes) to discuss embedded AI development and this project:

![WeChat Official Account QR code](./assets/wechat-oa-qr.png)

---

> Found an issue? Open a [GitHub Issue](https://github.com/1chuxian1/embedded-agent-dsh/issues). PRs are welcome.
