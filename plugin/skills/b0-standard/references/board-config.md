# board_config.h 规范

`board_config.h` 是全工程唯一的硬件常量出口，由 b1-scaffold 从 A 阶段
`board.yaml` / `circuit_facts.json` 自动生成。四层代码都可引用它，
但它本身不属于任何一层。

## 宏命名与来源

| 宏模式 | 来源（A 阶段产物） | 示例 |
|---|---|---|
| `PIN_<NET名>_GPIO` / `PIN_<NET名>_PIN` | pins 段 `role: gpio` 的 net | `PIN_LED_GPIO` / `PIN_LED_PIN` |
| `<外设实例>_BAUDRATE` | pins 段 uart 角色的 net | `UART1_BAUDRATE` |
| `<外设实例>_SPEED_HZ` | spi/i2c 角色的 net | `SPI1_SPEED_HZ` |
| `HSE_FREQ_HZ` / `LSE_FREQ_HZ` | clock 段 | `HSE_FREQ_HZ` |
| `NRST_ACTIVE_LOW` 等复位属性 | power 段 reset | `NRST_ACTIVE_LOW` |

## 规则

1. 代码中禁止出现裸引脚号、频率、波特率、阈值——一律经宏引用（b3 lint 以 warning 提示裸数字）
2. 宏值待人工确认时，生成器写默认值并在行尾注释 `/* TODO: 待确认 */`
3. 每个宏上方一行注释标注来源引脚/网络（如 `/* U1.2 PA0 -> LED */`）
4. 改板子 = 改 board.yaml 重跑 b1-scaffold，不手工编辑本文件（人工修正除外）
5. A 阶段标记 `guessed` 的引脚在注释中带 `/* 待确认 */`，人工核实后去除
