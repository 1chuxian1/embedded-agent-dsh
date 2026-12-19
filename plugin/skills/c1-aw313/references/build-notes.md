# AW31N / AW313N 构建链路笔记

## 1. 工程结构

SDK 根的标志是三件套同时存在：

- 根 `Makefile`（只做子工程转发）
- `tools/utils/`（`make.exe`、`true.exe`、`fixbat.exe`、`mkdir_win.exe`）
- `apps/app/post_build/bd47/isd_config.ini`（或 `download.bat`）

根 Makefile 的目标：`all`（= `aw31n_transfer` + `aw31n_hid`）、`aw31n_transfer`、`aw31n_hid`、`clean_*`。

> **不要用 `make -j8` 不带 target**：`all` 会让两个子工程并发写同一个 `apps/app/post_build/bd47/`，`sdk.elf` 等产物互相覆盖。默认目标固定为 `aw31n_transfer`。

## 2. make_prompt.bat 做了什么

根与 `tools/` 下各有一份，内容都是：

```bat
set PATH=<...>\tools\utils;%PATH%
cmd
```

它**只准备 PATH 并打开一个交互式 cmd**，不执行任何编译，也不会自行退出。自动化脚本绝不能调用它，否则进程挂住。等价做法是注入同一个目录到 `PATH` 后直接调 `make.exe`；子 Makefile 里 `export PATH:=$(TOOL_DIR);$(PATH)` 依赖 Windows 分号风格，且用 `OS=Windows_NT` 选择工具链分支。

## 3. 一次 make 的完整链路

1. `pre_build`：`clang -E -P` 预处理 `app_ld.c` / `download_bat.c` / `download_sh.c` / `isd_config_ini.c`，生成 `app.ld`、`download.bat`、`download.sh`、`isd_config.ini`；`fixbat.exe` 修 GBK 编码
2. 编译：若干 `.c` → `objs/`，`clang -flto -target q32s`
3. 链接：`q32s-lto-wrapper` → `apps/app/post_build/bd47/sdk.elf`（同时产出 `app.map`）
4. `all` 末尾：`RUN_POST_SCRIPT`，默认 `download.bat sdk`
5. `download.bat`：`llvm-objdump` 出 `sdk.lst`，`llvm-objcopy` 出 `sdk.bin` / `data.bin` / `lowpower_overlay.bin` / `update_overlay.bin`，拼成 `app.bin`；`isd_download.exe -tonorflash -dev bd47 -boot 0x3f31000 -div8 -wait 300 -key <key文件名>.key` 生成临时镜像 `jl_isd.fw`；`ufw_maker.exe -fw_to_ufw jl_isd.fw` 转成 `jl_isd.ufw`，`copy` 成 `update.ufw`，脚本末尾 `del jl_isd.ufw` 删掉中间包（`jl_isd.fw` 保留）

> `-key` 后的密钥文件名属厂商私有信息，本仓库统一写作 `<key文件名>`，不记录真实名称；要看实际值请直接读 `apps/app/post_build/<board>/flash/download_bat.c` 模板。

`-wait 300` 意味着没接 USB 升级工具 / 目标板未进入编程模式时会等待，因此**编译与烧录必须能拆开**。

### 拆分方法

```bash
make -j8 RUN_POST_SCRIPT=true.exe aw31n_transfer
```

GNU make 会把命令行变量经 `MAKEFLAGS` 传给递归子 make，`true.exe` 来自 `tools/utils`，吞掉 `sdk` 参数后返回 0。已实测：`+POST-BUILD` 之后的命令从 `download.bat sdk` 变为 `true.exe sdk`。

### 编译阶段补齐镜像

`download.bat` 里前 7 条命令（`llvm-objdump` 出 `sdk.lst`、4 条 `llvm-objcopy` 分片、`copy /b` 拼 `app.bin`）**只读 `sdk.elf`，不需要硬件**。因此 build 在 make 成功后按原脚本回放这几条：

```text
%OBJDUMP% -d -print-imm-hex -print-dbg sdk.elf > sdk.lst
%OBJCOPY% -O binary -j .app_code sdk.elf sdk.bin
%OBJCOPY% -O binary -j .data / .lowpower_overlay / .update_overlay ...
copy /b sdk.bin+data.bin+lowpower_overlay.bin+update_overlay.bin app.bin
```

命令与段名是从 `download.bat` 里解析出来的（不是硬编码），SDK 改了模板它自动跟随；含未展开变量 `%XXX%` 的行会被跳过，不会执行到错误路径。由 `package_images`（默认 `true`）控制，`--no-package` 可关闭。

### 编译阶段打包固件

杰理没有「只打包」开关，但实测把 `isd_download.exe ... -wait 300` 改成 `-wait 0` 后，设备离线时工具自己打印
`Device offline, only package the file.` 并写出 `jl_isd.fw`，随后 **以 -11 退出**（写完才崩，属于工具自身行为）。
因此固件段以「`jl_isd.fw` mtime 是否刷新」判定成功，再跑 `ufw_maker -fw_to_ufw jl_isd.fw` + `copy` 得到 `update.ufw`，最后 `del jl_isd.ufw`。

> [!IMPORTANT]
> `-wait 0` 不等待设备：若烧录器已连接且板子处于编程模式，打包这一步会直接写入同一份镜像。需要严格离线打包时请断开烧录器。

产物：`jl_isd.fw`（打包镜像，保留）、`update.ufw`（OTA 升级包）；中间包 `jl_isd.ufw` 会被删掉。

## 4. 产物归属

| 产物 | 谁生成 | 归属 |
|---|---|---|
| `sdk.elf`、`app.map` | 链接 | `c1-aw313` |
| `app.ld`、`download.bat`、`isd_config.ini` | `pre_build` | `c1-aw313`（`download.bat` 由 `c2-jieli-isd` 执行） |
| `sdk.lst`、`sdk.bin`、`app.bin`、`data.bin`、`*_overlay.bin` | `download.bat` | `c2-jieli-isd` |
| `jl_isd.fw`（保留）、`update.ufw`（最终留存） | 固件段（`isd_download -wait 0` + `ufw_maker`） | `c1-aw313` |

`c1-aw313` 的 L1 校验因此只看 `sdk.elf` / `app.ld` / `download.bat`，且只对 `sdk.elf` 要求本次刷新。

## 5. 实测基准（2026-11-14）

- 命令：`make -j8 RUN_POST_SCRIPT=true.exe aw31n_transfer`（SDK 根为 cwd，PATH 注入 `tools/utils`）
- 结果：`returncode=0`，耗时 **294.84 s**，日志 150 行，`errors=0`，`warnings=5`
- 变化产物：`sdk.elf`、`app.ld`、`app.map`、`download.bat`；`app.bin` / `sdk.bin` / `update.ufw` 保持旧时间戳，印证第 4 节归属
- 典型警告：`LLVM gold plugin: stack size limit exceeded (288) in system_init`（LTO 链接期，非错误）
- `llvm-objdump -section-headers sdk.elf` 解析出 `.app_code = 86180 B`，与项目 ROADMAP 中「3 键继电器」型号实测一致；flash 口径 = `.app_code + .data + .lowpower_overlay + .update_overlay`

`app.map` 在 LTO 下逐目标 `.text` 多为 0，不能用于逐模块占用统计；L2 只做 ELF section 与文件体积汇总。

## 6. 排错

| 症状 | 原因 / 处理 |
|---|---|
| `clang.exe: No such file` 或走 Linux 路径 | `OS` 环境变量缺失 / 工具链未装到 `C:/JL/pi32/bin` |
| `fixbat.exe`、`mkdir_win.exe` 找不到 | `tools/utils` 未注入 `PATH` |
| post-build 卡 5 分钟 | 未覆盖 `RUN_POST_SCRIPT`，`isd_download.exe -wait 300` 在等目标板 |
| 固件段报 `'isd_download.exe' 不是内部或外部命令` | 编译进程继承了 `NoDefaultCurrentDirectoryInExePath=1`（Git Bash / MSYS 会设置），`cmd.exe` 因此不再搜索当前目录；`download.bat` 里 `OBJDUMP`/`OBJCOPY` 是绝对路径不受影响，而 `isd_download.exe`/`ufw_maker.exe` 是裸文件名。脚本已用 `tool_env()` 在子进程环境里剔除该变量，无需手工 `env -u` |
| `sdk.elf` 被另一个工程覆盖 | 用了 `make -j8` 无 target，改为 `make -j8 aw31n_transfer` |
| 产物时间戳没变但 make 成功 | 增量构建日志只有 `+PRE-BUILD` / `+POST-BUILD`、没有 `+CC` / `+LINK`，属正常；只要 `sdk.elf` 存在即通过 |
| `download.bat` 中文注释乱码 | 生成时已由 `fixbat.exe` 转 GBK，属预期现象 |

## 7. 边界

烧写、量产、无线测试盒依赖杰理 USB 升级工具与目标板，SDK 的 `CLAUDE.md` 已声明无法在仓库内验证。`c1-aw313` 只负责编译与静态分析；物理写入结果由 `c2-jieli-isd` 依据返回码与 `update.ufw` 更新时间判定，最终仍需人工确认。
