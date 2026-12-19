"""b1-scaffold 主入口：A 阶段产物 + 需求 -> 四层架构工程骨架。

用法:
    python scaffold_build.py [--workspace DIR] [--project-dir firmware] [--force]

输入: .embedded-agent/schematic/circuit_facts.json（必需）
      .embedded-agent/schematic/power.section.json / clock.section.json（可选）
      .embedded-agent/schematic/netlist.json（取 MCU 型号 Value，可选）
      .embedded-agent/requirements.md（需求描述，可选）
输出: 四层架构工程（默认 firmware/，可配）：目录骨架、board_config.h、
      gpio 驱动对、空调度、ARCHITECTURE.md、CMakeLists.txt
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import b1_runtime as rt  # noqa: E402

SKILL_NAME = "b1-scaffold"
DEFAULT_DIR = ".embedded-agent/schematic"
DEFAULT_PROJECT_DIR = "firmware"

PERIPHERAL_RE = re.compile(r"(UART|USART|SPI|I2C|CAN)(\d+)", re.IGNORECASE)
DEFAULT_BAUDRATE = 115200


def _sanitize(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "_", name or "").upper().strip("_")


def _macro_token(net: str, pin_name: str, pin_no: str) -> tuple[str, bool]:
    """把网络名转成合法宏片段；返回 (片段, 是否发生了回退)。

    网络名可能含中文等无法进入 C 标识符的字符，回退顺序：网络名 → 引脚名 → 引脚号。
    """
    token = _sanitize(net)
    if re.fullmatch(r"[A-Z_][A-Z0-9_]*", token) and not token.isdigit():
        return token, False
    token = _sanitize(pin_name)
    if re.fullmatch(r"[A-Z_][A-Z0-9_]*", token) and not token.isdigit():
        return token, True
    return f"PIN{_sanitize(pin_no)}", True


def _device_define(mcu_model: str) -> tuple[str, str]:
    """从芯片型号派生 CMake 的器件定义；返回 (定义, 待确认说明)。"""
    model = (mcu_model or "").upper()
    if model.startswith("STM32F103"):
        return "STM32F103xB", ""
    return "STM32F103xB", f"TODO: 按实际型号修正芯片定义（当前芯片: {mcu_model or '未知'}，暂按 STM32F103xB 占位）"


def _peripheral_instance(net: str) -> str:
    match = PERIPHERAL_RE.search(net or "")
    return f"{match.group(1).upper()}{match.group(2)}" if match else ""


def _mcu_model(workspace: Path, facts: dict, project_cfg: dict, local_cfg: dict) -> str:
    model = project_cfg.get("mcu_model") or local_cfg.get("mcu_model") or ""
    if model:
        return str(model)
    netlist = rt.load_json_file(workspace / rt.STATE_DIR_NAME / "schematic" / "netlist.json")
    mcu = facts.get("mcu", "")
    for comp in netlist.get("components", []):
        if comp.get("designator") == mcu and comp.get("value"):
            return str(comp["value"])
    return "UNKNOWN_MCU"


def _collect_gpio_pins(facts: dict) -> list[dict]:
    return [
        pin for pin in facts.get("pins", [])
        if (pin.get("role") or "").lower() == "gpio" and pin.get("net")
    ]


def _collect_uart_pins(facts: dict) -> list[dict]:
    return [
        pin for pin in facts.get("pins", [])
        if (pin.get("role") or "").lower() in ("uart_tx", "uart_rx") and pin.get("net")
    ]


def _build_board_config(facts: dict, power: dict, clock: dict, mcu_model: str) -> str:
    lines = [
        "/**",
        f" * board_config.h —— 全工程唯一硬件常量出口（由 b1-scaffold 从 A 阶段产物生成）",
        f" * 芯片: {mcu_model}",
        " */",
        "#ifndef BOARD_CONFIG_H",
        "#define BOARD_CONFIG_H",
        "",
        "/* ---- GPIO 引脚（来源: circuit_facts.json pins 段） ---- */",
    ]

    gpio_written = False
    groups: dict[str, list[dict]] = {}
    for pin in _collect_gpio_pins(facts):
        token, fallback = _macro_token(pin["net"], pin.get("pin_name", ""), pin["pin"])
        entry = dict(pin)
        entry["_fallback"] = fallback
        groups.setdefault(token, []).append(entry)

    for net, members in groups.items():
        suffix = " /* 待确认 */" if any(m.get("status") == "guessed" for m in members) else ""
        origin = ", ".join(f"{m['designator']}.{m['pin']}" for m in members)
        names = "/".join(sorted({m.get("pin_name", "") for m in members if m.get("pin_name")}))
        fallback_note = "（网络名无法用作标识符，按引脚名生成）" if any(m.get("_fallback") for m in members) else ""
        lines.append(f"/* {origin} {names} -> {members[0]['net']} {fallback_note}*/")
        lines.append(f"#define PIN_{net}_GPIO     GPIOA /* TODO: 按实际端口修正 */{suffix}")
        lines.append(f"#define PIN_{net}_PIN      GPIO_PIN_0 /* TODO: 按实际引脚修正 */{suffix}")
        gpio_written = True
    if not gpio_written:
        lines.append("/* 无 gpio 角色引脚 */")

    lines.append("")
    lines.append("/* ---- 串口参数（来源: pins 段 uart 角色，实例名从网络名提取） ---- */")
    uart_written = False
    seen: set[str] = set()
    for pin in _collect_uart_pins(facts):
        instance = _peripheral_instance(pin["net"])
        if not instance or instance in seen:
            continue
        seen.add(instance)
        lines.append(f"/* {pin['designator']}.{pin['pin']} -> {pin['net']} */")
        lines.append(f"#define {instance}_BAUDRATE   {DEFAULT_BAUDRATE} /* TODO: 按实际波特率修正 */")
        uart_written = True
    if not uart_written:
        lines.append("/* 无 uart 角色引脚 */")

    lines.append("")
    lines.append("/* ---- 时钟（来源: clock.section.json，频率为默认值） ---- */")
    clock_section = clock.get("clock", {})
    if clock_section.get("hse"):
        lines.append(f"/* {clock_section['hse'].get('pin', '')} -> {clock_section['hse'].get('net', '')} */")
        lines.append("#define HSE_FREQ_HZ   8000000 /* TODO: 按实际晶振修正 */")
    else:
        lines.append("/* 未识别到 HSE 晶振 */")
    if clock_section.get("lse"):
        lines.append(f"/* {clock_section['lse'].get('pin', '')} -> {clock_section['lse'].get('net', '')} */")
        lines.append("#define LSE_FREQ_HZ   32768 /* TODO: 按实际晶振修正 */")
    else:
        lines.append("/* 未识别到 LSE 晶振 */")

    lines.append("")
    lines.append("/* ---- 复位（来源: power.section.json） ---- */")
    reset = power.get("power", {}).get("reset")
    if reset:
        lines.append(f"/* {reset.get('pin', '')} -> {reset.get('net', '')} */")
        lines.append("#define NRST_ACTIVE_LOW   1")
    else:
        lines.append("/* 未识别到复位网络 */")

    lines.extend(["", "#endif /* BOARD_CONFIG_H */", ""])
    return "\n".join(lines)


def _build_architecture_md(mcu_model: str, task_count: int, requirements_found: bool) -> str:
    if task_count <= 5:
        tier = "超循环 + 时间片"
        tier_note = ""
    else:
        tier = "超循环 + 时间片（本次仍生成该骨架）"
        tier_note = (
            f"RTOS 迁移需人工：任务数 {task_count} 超过 5，按 scheduling.md 决策表应评估 RTOS；"
            "骨架先保持超循环，待任务划分确定后再迁移。"
        )
    lines = [
        "# 架构决策记录（ARCHITECTURE.md）",
        "",
        f"- 芯片: {mcu_model}",
        f"- 生成时间: {rt.now_iso()}",
        f"- 调度档位: {tier}",
        f"- 任务数量: {task_count}（来源: {'requirements.md' if requirements_found else '缺省，未提供需求描述'}）",
    ]
    if tier_note:
        lines.append(f"- 说明: {tier_note}")
    lines += [
        "",
        "## 分层映射",
        "",
        "| 目录 | 层 | 职责 |",
        "|---|---|---|",
        "| bsp/ | 硬件驱动层 | HAL 调用、引脚/外设基础读写，禁业务 |",
        "| interface/ | 设备抽象层 | 统一接口，纯头文件，禁引 HAL |",
        "| app/ | 业务逻辑层 | 产品功能，只调抽象接口 |",
        "| scheduler/ | 应用调度层 | 任务表、时间片、异常兜底 |",
        "",
        "## 约束",
        "",
        "- 硬件常量唯一出口: board_config.h（改板子重跑 b1-scaffold）",
        "- include 方向只允许自上而下: app -> interface, bsp -> HAL + board_config.h, scheduler -> app",
        "- 中断服务函数只出现在 bsp/，函数体内只投递事件",
        "",
        "决策依据见 b0-standard/references/scheduling.md；任务变更后重新评估档位。",
    ]
    return "\n".join(lines) + "\n"


def _count_tasks(workspace: Path) -> tuple[int, bool]:
    req = workspace / rt.STATE_DIR_NAME / "requirements.md"
    if not req.is_file():
        return 0, False
    try:
        text = req.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0, False
    return max(1, len(re.findall(r"^[-*]\s+\S", text, re.MULTILINE))), True


def _write_file(path: Path, content: str, force: bool, report: dict, project_dir: Path) -> None:
    rel = str(path.relative_to(project_dir))
    if path.exists() and not force:
        report["skipped"].append(rel)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    report["generated"].append(rel)


def _skeleton_files(mcu_model: str) -> dict[str, str]:
    files: dict[str, str] = {}

    files["board_config.h"] = ""  # 占位：由 _build_board_config 单独生成

    files["interface/gpio_api.h"] = (
        "/** 设备抽象层: GPIO 统一接口。本层只放头文件，禁止 include HAL 头。 */\n"
        "#ifndef GPIO_API_H\n"
        "#define GPIO_API_H\n\n"
        "#include <stdint.h>\n\n"
        "int gpio_api_init_output(uint32_t port, uint16_t pin, int initial_level);\n"
        "int gpio_api_write(uint32_t port, uint16_t pin, int level);\n"
        "int gpio_api_read(uint32_t port, uint16_t pin);\n\n"
        "#endif /* GPIO_API_H */\n"
    )

    files["bsp/bsp_gpio.h"] = (
        "/** 硬件驱动层: GPIO 基础读写。只做硬件控制，不含业务逻辑。 */\n"
        "#ifndef BSP_GPIO_H\n"
        "#define BSP_GPIO_H\n\n"
        "#include <stdint.h>\n\n"
        "int bsp_gpio_init_output(uint32_t port, uint16_t pin, int initial_level);\n"
        "int bsp_gpio_write(uint32_t port, uint16_t pin, int level);\n"
        "int bsp_gpio_read(uint32_t port, uint16_t pin);\n\n"
        "#endif /* BSP_GPIO_H */\n"
    )

    files["bsp/bsp_gpio.c"] = (
        '#include "stm32f1xx_hal.h"\n'
        '#include "board_config.h"\n'
        '#include "bsp_gpio.h"\n\n'
        "int bsp_gpio_init_output(uint32_t port, uint16_t pin, int initial_level)\n"
        "{\n"
        "    /* TODO: 使能端口时钟，配置为推挽输出并写入初始电平 */\n"
        "    (void)port; (void)pin; (void)initial_level;\n"
        "    return -1;\n"
        "}\n\n"
        "int bsp_gpio_write(uint32_t port, uint16_t pin, int level)\n"
        "{\n"
        "    /* TODO: 调用 HAL_GPIO_WritePin 写电平 */\n"
        "    (void)port; (void)pin; (void)level;\n"
        "    return -1;\n"
        "}\n\n"
        "int bsp_gpio_read(uint32_t port, uint16_t pin)\n"
        "{\n"
        "    /* TODO: 调用 HAL_GPIO_ReadPin 读电平 */\n"
        "    (void)port; (void)pin;\n"
        "    return -1;\n"
        "}\n"
    )

    files["bsp/bsp_board.h"] = (
        "/** 硬件驱动层: 板级初始化（时钟、HAL、基础外设时钟使能）与 1ms 时基。 */\n"
        "#ifndef BSP_BOARD_H\n"
        "#define BSP_BOARD_H\n\n"
        "typedef void (*board_tick_cb)(void);\n\n"
        "void bsp_board_init(void);\n"
        "void bsp_board_set_tick_callback(board_tick_cb cb);\n\n"
        "#endif /* BSP_BOARD_H */\n"
    )

    files["bsp/bsp_board.c"] = (
        '#include "stm32f1xx_hal.h"\n'
        '#include "board_config.h"\n'
        '#include "bsp_board.h"\n\n'
        "static board_tick_cb g_tick_callback = 0;\n\n"
        "void bsp_board_set_tick_callback(board_tick_cb cb)\n"
        "{\n"
        "    g_tick_callback = cb;\n"
        "}\n\n"
        "void SysTick_Handler(void)\n"
        "{\n"
        "    /* 1ms 时基中断：只递增 HAL tick 并通知调度层，不做业务处理 */\n"
        "    HAL_IncTick();\n"
        "    if (g_tick_callback) {\n"
        "        g_tick_callback();\n"
        "    }\n"
        "}\n\n"
        "void bsp_board_init(void)\n"
        "{\n"
        "    /* TODO: HAL_Init、SystemClock_Config（参数来自 board_config.h 的时钟宏） */\n"
        "}\n"
    )

    files["app/app_example.h"] = (
        "/** 业务逻辑层: 示例模块。只调抽象接口，禁止触硬件。 */\n"
        "#ifndef APP_EXAMPLE_H\n"
        "#define APP_EXAMPLE_H\n\n"
        "void app_example_task(void);\n\n"
        "#endif /* APP_EXAMPLE_H */\n"
    )

    files["app/app_example.c"] = (
        '#include "app_example.h"\n'
        '#include "gpio_api.h"\n\n'
        "void app_example_task(void)\n"
        "{\n"
        "    /* TODO: 业务逻辑。硬件常量经 board_config.h 宏传入抽象接口，不写裸数字 */\n"
        "}\n"
    )

    files["scheduler/tasks.h"] = (
        "/** 应用调度层: 任务表。每个任务声明周期毫秒数与入口函数。 */\n"
        "#ifndef TASKS_H\n"
        "#define TASKS_H\n\n"
        "#include <stdint.h>\n\n"
        "/* 任务数上限：调度器的计数器数组按此容量分配，TASK_COUNT 不得超过它。 */\n"
        "#define TASK_MAX 8\n\n"
        "typedef struct {\n"
        "    uint32_t period_ms;\n"
        "    void (*run)(void);\n"
        "} task_t;\n\n"
        "extern const task_t TASK_TABLE[];\n"
        "extern const uint32_t TASK_COUNT;\n\n"
        "#endif /* TASKS_H */\n"
    )

    files["scheduler/scheduler.h"] = (
        "/** 应用调度层: 超循环+时间片调度器。 */\n"
        "#ifndef SCHEDULER_H\n"
        "#define SCHEDULER_H\n\n"
        "#include <stdint.h>\n\n"
        "void scheduler_tick(void);\n"
        "void scheduler_run(void);\n\n"
        "#endif /* SCHEDULER_H */\n"
    )

    files["scheduler/scheduler.c"] = (
        '#include "scheduler.h"\n'
        '#include "tasks.h"\n\n'
        "static volatile uint32_t g_tick_ms = 0;\n"
        "/* 计数器与任务表分离：任务表是 const，运行期计数据放本文件 */\n"
        "static uint32_t g_counters[TASK_MAX];\n\n"
        "void scheduler_tick(void)\n"
        "{\n"
        "    /* 由 1ms 时基中断调用，只做计数 */\n"
        "    g_tick_ms++;\n"
        "}\n\n"
        "void scheduler_run(void)\n"
        "{\n"
        "    uint32_t last_tick = g_tick_ms;\n"
        "    while (1) {\n"
        "        uint32_t now = g_tick_ms;\n"
        "        uint32_t elapsed = now - last_tick;\n"
        "        if (elapsed == 0) {\n"
        "            /* TODO: 低功耗挂起（WFI），按目标芯片特性实现 */\n"
        "            continue;\n"
        "        }\n"
        "        last_tick = now;\n"
        "        for (uint32_t i = 0; i < TASK_COUNT && i < TASK_MAX; i++) {\n"
        "            g_counters[i] += elapsed;\n"
        "            if (g_counters[i] >= TASK_TABLE[i].period_ms) {\n"
        "                g_counters[i] = 0;\n"
        "                TASK_TABLE[i].run();\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "}\n"
    )

    files["scheduler/tasks.c"] = (
        '#include "tasks.h"\n'
        '#include "app_example.h"\n\n'
        "/* 任务表: 周期与入口集中一处。新增任务在此追加，并更新 ARCHITECTURE.md。 */\n"
        "#define TASK_EXAMPLE_PERIOD_MS 100\n"
        "const task_t TASK_TABLE[] = {\n"
        "    { TASK_EXAMPLE_PERIOD_MS, app_example_task },\n"
        "};\n"
        "const uint32_t TASK_COUNT = sizeof(TASK_TABLE) / sizeof(TASK_TABLE[0]);\n"
    )

    files["scheduler/main.c"] = (
        '#include "bsp_board.h"\n'
        '#include "scheduler.h"\n\n'
        "/* 装配根：唯一的系统组装点，调用板级初始化并注册时基回调。 */\n"
        "int main(void)\n"
        "{\n"
        "    bsp_board_init();\n"
        "    bsp_board_set_tick_callback(scheduler_tick);\n"
        "    scheduler_run();\n"
        "    return 0;\n"
        "}\n"
    )

    files["hal/stm32f1xx_hal_conf.h"] = (
        "/** HAL 配置: 只启用骨架用到的模块，按需增删模块开关。\n"
        " *  时钟频率引用 board_config.h，保持硬件常量单一出口。\n"
        " *  注意: stm32f1xx_hal.h 的第一条 include 就是本文件，因此这里必须先引入\n"
        " *  CMSIS 设备头与已启用模块的头文件，否则 uint32_t 等类型定义缺失。\n"
        " */\n"
        "#ifndef STM32F1xx_HAL_CONF_H\n"
        "#define STM32F1xx_HAL_CONF_H\n\n"
        '#include "board_config.h"\n'
        '#include "stm32f1xx.h"\n\n'
        "/* ---- 模块开关 ---- */\n"
        "#define HAL_MODULE_ENABLED\n"
        "#define HAL_CORTEX_MODULE_ENABLED\n"
        "#define HAL_RCC_MODULE_ENABLED\n"
        "#define HAL_FLASH_MODULE_ENABLED\n"
        "#define HAL_GPIO_MODULE_ENABLED\n\n"
        "/* ---- 时钟与系统参数 ---- */\n"
        "#ifndef HSE_VALUE\n"
        "#ifdef HSE_FREQ_HZ\n"
        "#define HSE_VALUE    HSE_FREQ_HZ\n"
        "#else\n"
        "#define HSE_VALUE    8000000U /* TODO: board_config.h 未提供 HSE_FREQ_HZ，按默认值占位 */\n"
        "#endif\n"
        "#endif\n"
        "#define HSE_STARTUP_TIMEOUT 100U\n"
        "#define HSI_VALUE    8000000U\n"
        "#define HSI_STARTUP_TIMEOUT 80U\n"
        "#ifndef LSE_VALUE\n"
        "#ifdef LSE_FREQ_HZ\n"
        "#define LSE_VALUE    LSE_FREQ_HZ\n"
        "#else\n"
        "#define LSE_VALUE    32768U\n"
        "#endif\n"
        "#endif\n"
        "#define LSE_STARTUP_TIMEOUT 5000U\n"
        "#define LSI_VALUE    40000U\n"
        "#define VDD_VALUE    3300U\n"
        "#define TICK_INT_PRIORITY 15U\n"
        "#define USE_RTOS     0U\n"
        "#define PREFETCH_ENABLE 1U\n"
        "#define USE_FULL_ASSERT 0U\n\n"
        "/* ---- 已启用模块的头文件 ---- */\n"
        "#ifdef HAL_CORTEX_MODULE_ENABLED\n"
        '#include "stm32f1xx_hal_cortex.h"\n'
        "#endif\n"
        "#ifdef HAL_RCC_MODULE_ENABLED\n"
        '#include "stm32f1xx_hal_rcc.h"\n'
        '#include "stm32f1xx_hal_rcc_ex.h"\n'
        "#endif\n"
        "#ifdef HAL_FLASH_MODULE_ENABLED\n"
        '#include "stm32f1xx_hal_flash.h"\n'
        '#include "stm32f1xx_hal_flash_ex.h"\n'
        "#endif\n"
        "#ifdef HAL_GPIO_MODULE_ENABLED\n"
        '#include "stm32f1xx_hal_gpio.h"\n'
        "#endif\n\n"
        "/* ---- 断言 ---- */\n"
        "#ifdef USE_FULL_ASSERT\n"
        "void assert_failed(uint8_t *file, uint32_t line);\n"
        "#define assert_param(expr) ((expr) ? (void)0U : assert_failed((uint8_t *)__FILE__, __LINE__))\n"
        "#else\n"
        "#define assert_param(expr) ((void)0U)\n"
        "#endif\n\n"
        "#endif /* STM32F1xx_HAL_CONF_H */\n"
    )

    files["hal/README.md"] = (
        "# HAL 库来源说明\n\n"
        "本仓库不分发 ST HAL 库（版权归 ST）。编译前需要用户自备：\n\n"
        "1. STM32CubeF1（或 CubeMX 生成的工程）中的 HAL 驱动源码与 CMSIS 头文件；\n"
        "2. 对应型号的启动文件与链接脚本（STM32CubeF1 的 `Source/Templates/gcc` 下已自带）。\n\n"
        "编译时只需告诉构建系统一个路径：\n\n"
        "```bash\n"
        "export STM32HAL_DIR=<STM32CubeF1 根目录>\n"
        "cmake --preset default && cmake --build --preset default\n"
        "```\n\n"
        "启动文件与链接脚本会按 `STM32_DEVICE` 自动推导（如 `STM32F103xB` →\n"
        "`startup_stm32f103xb.s` + `STM32F103XB_FLASH.ld`）；换型号只改 `STM32_DEVICE`。\n"
        "欲指向自定义文件，覆盖 `-DSTARTUP_FILE=` / `-DLDSCRIPT=` 即可。\n\n"
        "`arm-none-eabi-gcc` 与 `ninja` 需在 PATH 中；装了 STM32CubeIDE 的话，\n"
        "工具链在 IDE 安装目录的 `plugins/com.st.stm32cube.ide.mcu.externaltools.*` 下。\n"
    )

    # 构建预设: 让 cmake --preset 与 c1-gcc 的 --preset 流程直接可用
    files["CMakePresets.json"] = (
        "{\n"
        '  "version": 3,\n'
        '  "configurePresets": [\n'
        "    {\n"
        '      "name": "default",\n'
        '      "displayName": "firmware (Ninja, arm-none-eabi-gcc)",\n'
        '      "generator": "Ninja",\n'
        '      "binaryDir": "${sourceDir}/build",\n'
        '      "cacheVariables": {\n'
        '        "CMAKE_C_COMPILER": "arm-none-eabi-gcc",\n'
        '        "CMAKE_ASM_COMPILER": "arm-none-eabi-gcc",\n'
        '        "STM32HAL_DIR": "$env{STM32HAL_DIR}"\n'
        "      }\n"
        "    }\n"
        "  ],\n"
        '  "buildPresets": [\n'
        '    { "name": "default", "configurePreset": "default" }\n'
        "  ]\n"
        "}\n"
    )

    device_define, device_note = _device_define(mcu_model)
    note_line = f"# {device_note}\n" if device_note else ""
    files["CMakeLists.txt"] = (
        "cmake_minimum_required(VERSION 3.20)\n"
        "# 裸机目标: 不套用宿主 CRT；编译器探测用静态库，避免按宿主平台链接测试程序\n"
        "set(CMAKE_SYSTEM_NAME Generic)\n"
        "set(CMAKE_SYSTEM_PROCESSOR arm)\n"
        "set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)\n"
        "project(firmware C ASM)\n\n"
        "# STM32CubeF1 根目录: 传 -DSTM32HAL_DIR=<路径>，或设置同名环境变量\n"
        "set(STM32HAL_DIR \"$ENV{STM32HAL_DIR}\" CACHE PATH \"STM32CubeF1 根目录\")\n"
        "if(NOT STM32HAL_DIR)\n"
        "    message(FATAL_ERROR \"未指定 STM32HAL_DIR: 传 -DSTM32HAL_DIR=<STM32CubeF1 根目录> 或设置同名环境变量（见 hal/README.md）\")\n"
        "endif()\n\n"
        "# 设备宏决定启动文件与链接脚本名；型号不同则改这里\n"
        f"set(STM32_DEVICE \"{device_define}\" CACHE STRING \"设备宏\")\n"
        "string(TOLOWER \"${STM32_DEVICE}\" _dev_lower)\n"
        "string(TOUPPER \"${STM32_DEVICE}\" _dev_upper)\n"
        "set(_cmsis_gcc \"${STM32HAL_DIR}/Drivers/CMSIS/Device/ST/STM32F1xx/Source/Templates/gcc\")\n"
        "set(STARTUP_FILE \"${_cmsis_gcc}/startup_${_dev_lower}.s\" CACHE FILEPATH \"启动文件\")\n"
        "set(LDSCRIPT \"${_cmsis_gcc}/linker/${_dev_upper}_FLASH.ld\" CACHE FILEPATH \"链接脚本\")\n"
        "# CMSIS 系统初始化（Reset_Handler 会调用其中的 SystemInit）\n"
        "set(SYSTEM_FILE \"${STM32HAL_DIR}/Drivers/CMSIS/Device/ST/STM32F1xx/Source/Templates/system_stm32f1xx.c\" CACHE FILEPATH \"CMSIS system 文件\")\n"
        "if(NOT EXISTS \"${STARTUP_FILE}\")\n"
        "    message(FATAL_ERROR \"启动文件不存在: ${STARTUP_FILE}（核对 STM32HAL_DIR 与 STM32_DEVICE）\")\n"
        "endif()\n"
        "if(NOT EXISTS \"${LDSCRIPT}\")\n"
        "    message(FATAL_ERROR \"链接脚本不存在: ${LDSCRIPT}（核对 STM32HAL_DIR 与 STM32_DEVICE）\")\n"
        "endif()\n"
        "if(NOT EXISTS \"${SYSTEM_FILE}\")\n"
        "    message(FATAL_ERROR \"SystemInit 源文件不存在: ${SYSTEM_FILE}\")\n"
        "endif()\n\n"
        "set(CPU_FLAGS -mcpu=cortex-m3 -mthumb -ffunction-sections -fdata-sections)\n\n"
        "file(GLOB HAL_SRC \"${STM32HAL_DIR}/Drivers/STM32F1xx_HAL_Driver/Src/*.c\")\n"
        "list(FILTER HAL_SRC EXCLUDE REGEX \"_template|_ll_\")\n\n"
        "add_executable(firmware\n"
        "    bsp/bsp_gpio.c\n"
        "    bsp/bsp_board.c\n"
        "    app/app_example.c\n"
        "    scheduler/scheduler.c\n"
        "    scheduler/tasks.c\n"
        "    scheduler/main.c\n"
        "    ${HAL_SRC}\n"
        "    ${SYSTEM_FILE}\n"
        "    ${STARTUP_FILE}\n"
        ")\n\n"
        "target_include_directories(firmware PRIVATE\n"
        "    ${CMAKE_CURRENT_SOURCE_DIR}\n"
        "    bsp interface app scheduler\n"
        "    ${STM32HAL_DIR}/Drivers/STM32F1xx_HAL_Driver/Inc\n"
        "    ${STM32HAL_DIR}/Drivers/CMSIS/Device/ST/STM32F1xx/Include\n"
        "    ${STM32HAL_DIR}/Drivers/CMSIS/Include\n"
        "    hal\n"
        ")\n\n"
        f"{note_line}"
        "target_compile_definitions(firmware PRIVATE ${STM32_DEVICE} USE_HAL_DRIVER)\n"
        "target_compile_options(firmware PRIVATE ${CPU_FLAGS})\n"
        "set_target_properties(firmware PROPERTIES SUFFIX \".elf\")\n"
        "target_link_options(firmware PRIVATE -mcpu=cortex-m3 -mthumb --specs=nano.specs\n"
        "    -T${LDSCRIPT} -Wl,--gc-sections)\n"
    )

    return files


def _fail(record: dict, workspace: Path, message: str) -> int:
    record["error"] = message
    record["build_status"] = "failed"
    rt.update_state_entry(SKILL_NAME, record, str(workspace))
    print(json.dumps(rt.make_result(False, "scaffold", message)))
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="b1-scaffold：A 阶段产物 -> 四层架构工程骨架")
    parser.add_argument("--workspace", default="", help="工作区根目录")
    parser.add_argument("--project-dir", default="", help="工程目录（默认 firmware）")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的文件")
    args = parser.parse_args(argv)

    ws = rt.workspace_root(args.workspace)
    project_cfg = rt.load_project_config(str(ws))
    local_cfg = rt.load_local_config()
    schematic_dir = ws / (project_cfg.get("dir") or local_cfg.get("dir") or DEFAULT_DIR)
    project_dir = Path(args.project_dir or project_cfg.get("project_dir") or local_cfg.get("project_dir") or DEFAULT_PROJECT_DIR)
    if not project_dir.is_absolute():
        project_dir = ws / project_dir

    record = {
        "project_dir": str(project_dir),
        "build_status": "failed",
        "generated_count": 0,
        "skipped_count": 0,
        "error": None,
    }

    facts_path = schematic_dir / "circuit_facts.json"
    if not facts_path.is_file():
        return _fail(record, ws, f"缺少硬件事实: {facts_path}，请先运行 a2-circuit")
    facts = rt.load_json_file(facts_path)
    power = rt.load_json_file(schematic_dir / "power.section.json")
    clock = rt.load_json_file(schematic_dir / "clock.section.json")
    mcu_model = _mcu_model(ws, facts, project_cfg, local_cfg)
    task_count, requirements_found = _count_tasks(ws)

    report: dict = {"generated": [], "skipped": []}

    try:
        skeleton = _skeleton_files(mcu_model)
        for rel_path, content in skeleton.items():
            if rel_path == "board_config.h":
                content = _build_board_config(facts, power, clock, mcu_model)
            _write_file(project_dir / rel_path, content, args.force, report, project_dir)

        _write_file(
            project_dir / "ARCHITECTURE.md",
            _build_architecture_md(mcu_model, task_count, requirements_found),
            args.force,
            report,
            project_dir,
        )
    except Exception as exc:  # noqa: BLE001
        # 回滚本轮新建的文件，避免留下半成品骨架
        for rel in report["generated"]:
            try:
                (project_dir / rel).unlink(missing_ok=True)
            except OSError:
                pass
        record.update({"build_status": "failed", "error": f"{type(exc).__name__}: {exc}"})
        rt.update_state_entry(SKILL_NAME, record, str(ws))
        print(json.dumps(rt.make_result(False, "scaffold", record["error"])))
        return 1

    record.update(
        {
            "build_status": "ok",
            "generated_count": len(report["generated"]),
            "skipped_count": len(report["skipped"]),
            "mcu_model": mcu_model,
            "scheduling_tier": "superloop" if task_count <= 5 else "rtos-review",
            "error": None,
        }
    )
    rt.update_state_entry(SKILL_NAME, record, str(ws))
    print(
        json.dumps(
            rt.make_result(
                True,
                "scaffold",
                f"骨架生成完成: {len(report['generated'])} 新建 / {len(report['skipped'])} 跳过（芯片 {mcu_model}，任务 {task_count}）",
                {
                    "project_dir": str(project_dir),
                    "generated": report["generated"],
                    "skipped": report["skipped"],
                },
            ),
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
