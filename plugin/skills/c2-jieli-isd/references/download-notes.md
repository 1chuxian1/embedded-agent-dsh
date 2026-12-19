# download.bat / isd_download 链路笔记

## 1. 脚本从哪来

`download.bat` 不是手写文件，而是每次 `make` 的 `pre_build` 阶段由 `clang -E -P` 预处理 `apps/app/post_build/bd47/flash/download_bat.c` 生成，再由 `tools/utils/fixbat.exe` 转成 GBK。因此：

- 修改烧录参数应改 `flash/download_bat.c` 模板，不要直接改生成后的 `download.bat`
- 每次编译都会重写它，`c1-aw313` 的 `build` 也会刷新（只是不执行）
- 本 skill 会从中解析 `-key <文件>` 与 `isd_download.exe` 完整命令行，用于校验和结果回显；密钥文件名在一切输出中遮蔽为 `<key文件名>.key`，真实值不落日志、不落文档

## 2. 逐段说明

| 段落 | 作用 |
|---|---|
| `set ELF_NAME=%1%` / `cd /d %~dp0` | 接收 make 传入的 ELF 名（固定 `sdk`），切到 post_build 目录 |
| `%OBJDUMP% -d ... > sdk.lst` | 生成反汇编列表，便于排查 |
| `%OBJCOPY% -O binary -j <段> ...` | 分别导出 `.app_code` / `.data` / `.lowpower_overlay` / `.update_overlay` |
| `copy /b sdk.bin+data.bin+... app.bin` | 拼成烧录用 `app.bin` |
| `isd_download.exe -tonorflash -dev bd47 -boot 0x3f31000 -div8 -wait 300 -uboot uboot.boot -app app.bin -res cfg_tool.bin -flash-params flash_params.bin -key <key文件名>.key` | 通过 USB 升级工具把镜像写进目标板，并生成 `jl_isd.fw` |
| `ufw_maker.exe -fw_to_ufw jl_isd.fw` | 把烧录镜像转成升级包 `jl_isd.ufw` |
| `copy jl_isd.ufw update.ufw` / `del jl_isd.ufw` | 留存 `update.ufw`，删除中间包 `.ufw`（`jl_isd.fw` 保留） |
| `ping /n 2 127.1` 等 | 批处理收尾 |

`-wait 300` 是模板原值，表示工具会等待目标板接入（约 5 分钟窗口）。**本 skill 执行时统一改写成 `-wait 30`**（配置 `wait_sec`，CLI `--wait`）：板子已进编程模式就立刻开烧，没进也只需等 30 秒就失败。各 `-xxx` 参数的精确语义以杰理官方文档为准，不要凭名字推断。

> **关于 key 文件名**：模板里 `-key` 后跟的密钥文件名属厂商私有信息，本仓库统一写作 `<key文件名>`，不记录真实名称。需要看实际值时直接读 `apps/app/post_build/<board>/flash/download_bat.c` 模板，不要在这里补回具体文件名。

## 3. 产物生命周期

| 文件 | 生成者 | 是否长期留存 |
|---|---|---|
| `sdk.lst` / `sdk.bin` / `data.bin` / `*_overlay.bin` / `app.bin` | `llvm-objdump` / `llvm-objcopy` / `copy` | 是（下次 flash 覆盖） |
| `jl_isd.fw` | `isd_download.exe` | 是（脚本 `del` 的是 `jl_isd.ufw`） |
| `jl_isd.ufw` / `update.ufw` | `ufw_maker.exe` / `copy` | `update.ufw` 是最终留存产物 |

因此判断烧录是否跑通，用 `update.ufw` 的时间戳最可靠。`post_build` 目录下的 `*.fw` 带型号与时间戳命名，是人工归档的历史固件，不是本脚本生成的。

## 4. 与 c1-aw313 的分界

`c1-aw313 build` 用 `RUN_POST_SCRIPT=true.exe` 跳过整段 post-build，make 成功后自己回放两段：

1. objcopy 段 → `sdk.lst` / `sdk.bin` / `data.bin` / `*_overlay.bin` / `app.bin`
2. 固件段 → `isd_download -wait 0`（设备离线仅打包）+ `ufw_maker` → `jl_isd.fw` / `update.ufw`

所以正常情况下 **编译结束时镜像与固件都齐了**，`app_bin_stale=false`，烧录只需 `isd_download` 一行。

### 烧录模式（prep_mode）

| 模式 | 触发条件 | 实际执行 |
|---|---|---|
| `burn_only` | `app.bin` 不比 `sdk.elf` 旧，且 `jl_isd.fw` / `update.ufw` 已存在 | **只执行 `isd_download` 一行**（固件已由 c1-aw313 打包） |
| `full` | `app.bin` 缺失或陈旧，或加 `--full-prep` | 完整跑 `download.bat`（含 objcopy 段） |

`burn_only` 下镜像不会被重新生成，因此不存在「烧进去的是旧固件」的隐患；反过来 `app_bin_stale=true` 时不会走 `burn_only`，会退回完整脚本重新生成后再烧。

## 5. 排错

| 症状 | 原因 / 处理 |
|---|---|
| 卡住约 30 秒后失败 | 默认 `-wait 30`（模板原值 300）等不到目标板；检查 USB 升级工具连接与目标板是否进入编程模式 |
| `download.bat` 返回 0 但 `update.ufw` 没更新 | 不要把返回码当成功；检查日志里 `error` / `failed`，多半是 `isd_download.exe` 静默失败 |
| 提示缺少 key 文件 | 模板启用的 `-key` 文件不在 post_build 目录；补齐密钥或改模板 |
| `'isd_download.exe' 不是内部或外部命令` | 子进程继承了 `NoDefaultCurrentDirectoryInExePath=1`（Git Bash / MSYS 会设置），`cmd.exe` 不再搜索当前目录。`isd_download.exe` / `ufw_maker.exe` 在 `download.bat` 里是裸文件名，必须靠当前目录解析；脚本已用 `tool_env()` 剔除该变量，不需要手工 `env -u` |
| `isd_download.exe` / `ufw_maker.exe` 不存在 | 这两个 exe 随 SDK 放在 post_build 目录，检查 SDK 是否完整（与上一条的区别：报「找不到文件」而不是「不是内部或外部命令」） |
| 中文注释乱码 | 生成时由 `fixbat.exe` 转 GBK，属预期现象，不影响执行 |
| 烧进去的还是旧固件 | `app.bin` 陈旧时 `status` 的 `app_bin_stale=true`，flash 会退回完整 `download.bat` 重新生成；先跑 `c1-aw313 build` 更稳 |

## 6. 边界

烧写、量产、无线测试盒依赖外部硬件与杰理文档，SDK 的 `CLAUDE.md` 已声明无法在仓库内验证。本 skill 的 `ok` 只代表「工具链执行完成且产物刷新」，物理写入结果需人工确认。
