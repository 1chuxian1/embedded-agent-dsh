# 命名与目录约定

## 目录结构

```
firmware/
├── ARCHITECTURE.md        # 架构决策记录
├── board_config.h         # 板级配置宏（唯一硬件常量出口）
├── bsp/                   # 硬件驱动层
├── interface/             # 设备抽象层（纯头文件）
├── app/                   # 业务逻辑层
└── scheduler/             # 应用调度层（含 main.c）
```

## 命名规则

| 对象 | 规则 | 示例 |
|---|---|---|
| BSP 文件 | `bsp_<设备>.c/.h` | `bsp_uart.c`、`bsp_gpio.h` |
| 抽象接口 | `<设备>_api.h` | `uart_api.h`、`temp_api.h` |
| 业务模块 | `app_<功能>.c/.h` | `app_collect.c` |
| 接口函数 | `<设备>_api_<动作>` 小写下划线 | `uart_api_send()`、`gpio_api_write()` |
| BSP 内部函数 | `bsp_<设备>_<动作>` | `bsp_uart_init()` |
| 配置宏 | 全大写，`<对象>_<属性>` | `PIN_LED`、`UART1_BAUDRATE` |
| 类型 | 小写 + `_t` 后缀 | `uart_frame_t` |
| 枚举/状态 | 前缀做命名空间 | `STATE_IDLE`、`EVT_RX_DONE` |

## 文件规则

- 每个 `.c` 必须有同名 `.h`；`.h` 只放对外内容，内部声明留在 `.c`
- 头文件带 include guard：`#ifndef <路径>_<文件名>_H`
- `interface/` 目录只放头文件，不放 `.c`；接口实现分散在各自 BSP 文件
- 中断服务函数只出现在 `bsp/` 中，一个外设一个 ISR
