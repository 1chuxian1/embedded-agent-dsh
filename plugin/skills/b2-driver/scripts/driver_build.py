"""b2-driver 主入口：硬件事实 -> BSP 驱动桩 + 抽象层接口。

用法:
    python driver_build.py [--workspace DIR] [--project-dir firmware] [--force]

输入: .embedded-agent/schematic/circuit_facts.json
      <工程目录>/board_config.h（b1-scaffold 产物，必须先存在）
输出: <工程目录>/interface/<设备>_api.h 与 bsp/bsp_<设备>.c/.h，按角色生成驱动对；
      桩函数只有 TODO 与错误码，保证可编译；已存在文件不覆盖（--force 才覆盖）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import b2_runtime as rt  # noqa: E402

SKILL_NAME = "b2-driver"
DEFAULT_DIR = ".embedded-agent/schematic"
DEFAULT_PROJECT_DIR = "firmware"

ROLE_TO_DEVICE = {
    "uart_tx": "uart",
    "uart_rx": "uart",
    "spi": "spi",
    "i2c": "i2c",
    "can": "can",
    "adc": "adc",
    "pwm": "pwm",
}
DEVICE_ORDER = ["uart", "spi", "i2c", "can", "adc", "pwm"]
# 已知不生成驱动的角色（gpio 归 b1-scaffold，其余为电源/时钟等非外设信号）
KNOWN_NON_DRIVER_ROLES = {
    "gpio", "power", "ground", "reset", "clock", "nc", "debug", "boot", "wake", "unknown",
}
INSTANCE_RE = re.compile(r"(UART|USART|SPI|I2C|CAN)(\d+)", re.IGNORECASE)
DEVICE_COMMENT = {
    "uart": "串口收发（实例从网络名提取，如 UART1/USART2）",
    "spi": "SPI 全双工传输",
    "i2c": "I2C 主机读写",
    "can": "CAN 帧收发",
    "adc": "ADC 通道采样",
    "pwm": "PWM 输出控制",
}


def _sanitize(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "_", name or "").upper().strip("_")


def _peripheral_instance(net: str) -> str:
    match = INSTANCE_RE.search(net or "")
    return f"{match.group(1).upper()}{match.group(2)}" if match else ""


def _group_by_device(facts: dict) -> dict[str, list[dict]]:
    """role -> 设备类型分组；gpio 归 b1-scaffold，电源/时钟等角色跳过。"""
    groups: dict[str, list[dict]] = {}
    for pin in facts.get("pins", []):
        role = (pin.get("role") or "").lower()
        device = ROLE_TO_DEVICE.get(role)
        if not device or not pin.get("net"):
            continue
        entry = dict(pin)
        entry["instance"] = _peripheral_instance(pin["net"])
        groups.setdefault(device, []).append(entry)
    return groups


def _device_instances(pins: list[dict]) -> list[str]:
    seen: list[str] = []
    for pin in pins:
        if pin.get("instance") and pin["instance"] not in seen:
            seen.append(pin["instance"])
    return seen or ["1"]


def _interface_header(device: str, pins: list[dict]) -> str:
    guard = _sanitize(device) + "_API_H"
    instances = ", ".join(_device_instances(pins))
    bodies = {
        "uart": (
            "#include <stdint.h>\n\n"
            "/* id 取实例编号（1 对应 UART1/USART1，以此类推）。 */\n"
            "int uart_api_send(uint8_t id, const uint8_t *data, uint16_t len);\n"
            "int uart_api_recv(uint8_t id, uint8_t *buf, uint16_t len, uint32_t timeout_ms);\n"
        ),
        "spi": (
            "#include <stdint.h>\n\n"
            "/* 全双工传输：同时写 tx 并读回 rx（可为 NULL 表示只读/只写）。 */\n"
            "int spi_api_transfer(uint8_t id, const uint8_t *tx, uint8_t *rx, uint16_t len);\n"
        ),
        "i2c": (
            "#include <stdint.h>\n\n"
            "/* addr 为 7 位地址（不含读写位）。 */\n"
            "int i2c_api_write(uint8_t id, uint8_t addr, const uint8_t *data, uint16_t len);\n"
            "int i2c_api_read(uint8_t id, uint8_t addr, uint8_t *buf, uint16_t len);\n"
        ),
        "can": (
            "#include <stdint.h>\n\n"
            "typedef struct {\n"
            "    uint32_t id;\n"
            "    uint8_t data[8];\n"
            "    uint8_t len;\n"
            "} can_frame_t;\n\n"
            "int can_api_send(uint8_t id, const can_frame_t *frame);\n"
            "int can_api_recv(uint8_t id, can_frame_t *frame);\n"
        ),
        "adc": (
            "#include <stdint.h>\n\n"
            "/* 返回 0-4095 原始采样值，错误返回负值。 */\n"
            "int adc_api_read(uint8_t id, uint8_t channel);\n"
        ),
        "pwm": (
            "#include <stdint.h>\n\n"
            "/* duty 取 0-1000（千分比）。 */\n"
            "int pwm_api_start(uint8_t id, uint8_t channel);\n"
            "int pwm_api_set_duty(uint8_t id, uint8_t channel, uint16_t duty);\n"
        ),
    }
    lines = [
        f"/** 设备抽象层: {DEVICE_COMMENT.get(device, device)}。",
        f" *  实例（来源: board.yaml pins 段）: {instances}",
        " *  本层只放头文件，禁止 include HAL 头。",
        " */",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        bodies[device],
        f"#endif /* {guard} */",
        "",
    ]
    return "\n".join(lines)


def _bsp_header(device: str) -> str:
    guard = f"BSP_{_sanitize(device)}_H"
    return (
        f"/** 硬件驱动层: {DEVICE_COMMENT.get(device, device)} 的 HAL 实现。\n"
        " *  只做硬件控制，不含业务逻辑；参数常量来自 board_config.h。\n"
        " */\n"
        f"#ifndef {guard}\n"
        f"#define {guard}\n"
        "\n"
        "#include <stdint.h>\n"
        "\n"
        f"#include \"{device}_api.h\"\n"
        "\n"
        f"#endif /* {guard} */\n"
    )


def _bsp_source(device: str, pins: list[dict]) -> str:
    pin_refs = "\n".join(
        f"/* {p['designator']}.{p['pin']} {p.get('pin_name', '')} -> {p['net']} */"
        for p in pins
    )
    decls = {
        "uart": (
            "int uart_api_send(uint8_t id, const uint8_t *data, uint16_t len)\n"
            "{\n"
            "    /* TODO: 按 id 选择 UART/USART 实例，HAL_UART_Transmit 发送 */\n"
            "    (void)id; (void)data; (void)len;\n"
            "    return -1;\n"
            "}\n\n"
            "int uart_api_recv(uint8_t id, uint8_t *buf, uint16_t len, uint32_t timeout_ms)\n"
            "{\n"
            "    /* TODO: HAL_UART_Receive 或中断+环形缓冲接收 */\n"
            "    (void)id; (void)buf; (void)len; (void)timeout_ms;\n"
            "    return -1;\n"
            "}\n"
        ),
        "spi": (
            "int spi_api_transfer(uint8_t id, const uint8_t *tx, uint8_t *rx, uint16_t len)\n"
            "{\n"
            "    /* TODO: HAL_SPI_TransmitReceive 全双工传输 */\n"
            "    (void)id; (void)tx; (void)rx; (void)len;\n"
            "    return -1;\n"
            "}\n"
        ),
        "i2c": (
            "int i2c_api_write(uint8_t id, uint8_t addr, const uint8_t *data, uint16_t len)\n"
            "{\n"
            "    /* TODO: HAL_I2C_Master_Transmit */\n"
            "    (void)id; (void)addr; (void)data; (void)len;\n"
            "    return -1;\n"
            "}\n\n"
            "int i2c_api_read(uint8_t id, uint8_t addr, uint8_t *buf, uint16_t len)\n"
            "{\n"
            "    /* TODO: HAL_I2C_Master_Receive */\n"
            "    (void)id; (void)addr; (void)buf; (void)len;\n"
            "    return -1;\n"
            "}\n"
        ),
        "can": (
            "int can_api_send(uint8_t id, const can_frame_t *frame)\n"
            "{\n"
            "    /* TODO: HAL_CAN_AddTxMessage */\n"
            "    (void)id; (void)frame;\n"
            "    return -1;\n"
            "}\n\n"
            "int can_api_recv(uint8_t id, can_frame_t *frame)\n"
            "{\n"
            "    /* TODO: CAN 接收 FIFO 读取或中断+队列投递 */\n"
            "    (void)id; (void)frame;\n"
            "    return -1;\n"
            "}\n"
        ),
        "adc": (
            "int adc_api_read(uint8_t id, uint8_t channel)\n"
            "{\n"
            "    /* TODO: HAL_ADC_Start + PollForConversion + GetValue */\n"
            "    (void)id; (void)channel;\n"
            "    return -1;\n"
            "}\n"
        ),
        "pwm": (
            "int pwm_api_start(uint8_t id, uint8_t channel)\n"
            "{\n"
            "    /* TODO: HAL_TIM_PWM_Start，周期/占空比常量来自 board_config.h */\n"
            "    (void)id; (void)channel;\n"
            "    return -1;\n"
            "}\n\n"
            "int pwm_api_set_duty(uint8_t id, uint8_t channel, uint16_t duty)\n"
            "{\n"
            "    /* TODO: __HAL_TIM_SET_COMPARE 更新占空比 */\n"
            "    (void)id; (void)channel; (void)duty;\n"
            "    return -1;\n"
            "}\n"
        ),
    }
    return (
        '#include "stm32f1xx_hal.h"\n'
        '#include "board_config.h"\n'
        f'#include "bsp_{device}.h"\n\n'
        f"/* 引脚来源（A 阶段事实）:\n{pin_refs}\n */\n\n"
        + decls[device]
    )


def _fail(record: dict, ws: Path, message: str) -> int:
    record["error"] = message
    record["build_status"] = "failed"
    rt.update_state_entry(SKILL_NAME, record, str(ws))
    print(json.dumps(rt.make_result(False, "driver", message)))
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="b2-driver：硬件事实 -> 驱动桩与抽象接口")
    parser.add_argument("--workspace", default="", help="工作区根目录")
    parser.add_argument("--project-dir", default="", help="工程目录（默认 firmware）")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的文件")
    args = parser.parse_args(argv)

    ws = rt.workspace_root(args.workspace)
    project_cfg = rt.load_project_config(str(ws))
    local_cfg = rt.load_local_config()
    schematic_dir = ws / (project_cfg.get("dir") or local_cfg.get("dir") or DEFAULT_DIR)
    project_dir = Path(
        args.project_dir
        or project_cfg.get("project_dir")
        or local_cfg.get("project_dir")
        or DEFAULT_PROJECT_DIR
    )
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
    if not (project_dir / "board_config.h").is_file():
        return _fail(record, ws, f"缺少 {project_dir / 'board_config.h'}，请先运行 b1-scaffold")

    facts = rt.load_json_file(facts_path)
    groups = _group_by_device(facts)

    report: dict = {"generated": [], "skipped": []}
    try:
        for device in DEVICE_ORDER:
            pins = groups.get(device)
            if not pins:
                continue
            targets = [
                project_dir / "interface" / f"{device}_api.h",
                project_dir / "bsp" / f"bsp_{device}.h",
                project_dir / "bsp" / f"bsp_{device}.c",
            ]
            contents = [
                _interface_header(device, pins),
                _bsp_header(device),
                _bsp_source(device, pins),
            ]
            for path, content in zip(targets, contents):
                rel = str(path.relative_to(project_dir))
                if path.exists() and not args.force:
                    report["skipped"].append(rel)
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8", newline="\n")
                report["generated"].append(rel)
    except Exception as exc:  # noqa: BLE001
        # 回滚本轮新建的文件，避免留下半成品驱动
        for rel in report["generated"]:
            try:
                (project_dir / rel).unlink(missing_ok=True)
            except OSError:
                pass
        record.update({"build_status": "failed", "error": f"{type(exc).__name__}: {exc}"})
        rt.update_state_entry(SKILL_NAME, record, str(ws))
        print(json.dumps(rt.make_result(False, "driver", record["error"])))
        return 1

    skipped_devices = [
        role for role in sorted({(p.get("role") or "") for p in facts.get("pins", [])})
        if role and role not in ROLE_TO_DEVICE and role not in KNOWN_NON_DRIVER_ROLES
    ]
    record.update(
        {
            "build_status": "ok",
            "generated_count": len(report["generated"]),
            "skipped_count": len(report["skipped"]),
            "devices": [d for d in DEVICE_ORDER if d in groups],
            "unhandled_roles": skipped_devices,
            "error": None,
        }
    )
    rt.update_state_entry(SKILL_NAME, record, str(ws))
    devices = ", ".join(record["devices"]) or "无"
    print(
        json.dumps(
            rt.make_result(
                True,
                "driver",
                f"驱动桩生成完成: {len(report['generated'])} 新建 / {len(report['skipped'])} 跳过（设备: {devices}）",
                {
                    "project_dir": str(project_dir),
                    "generated": report["generated"],
                    "skipped": report["skipped"],
                    "unhandled_roles": skipped_devices,
                },
            ),
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
