/**
 * @file    dart_port_stm32f4_example.c
 * @brief   STM32F4 移植模板 + 应用层帧分发
 *
 * 本文件分两段：
 *   1) #if defined(DART_PORT_STM32F4) 的硬件实现：USART1 DMA 发送、TIM 计时、
 *      CAN 输出 2006/6020/M8010 电流、GPIO 安全输出、Flash 参数区；
 *      ——换 F407/H743 或换外设时只改这一段，函数名/语义保持不变。
 *   2) 与芯片无关的应用层（帧分发 + 1ms 调度），因此在 PC 上也能编译，
 *      dart_smoke_test.c 直接复用它做端到端联调。
 *
 * 需要按实际工程替换的地方都用 “TODO(工程)” 标出。
 */
#include "dart_port.h"
#include "dart_protocol.h"
#include "dart_params.h"
#include "dart_state.h"

#include <string.h>

#define DART_FW_MAJOR   0u
#define DART_FW_MINOR   1u
#define DART_FW_PATCH   0u
#define DART_BOARD_NAME "STM32F401-DART"

/* ======================================================================== */
/*                        一、硬件相关实现（按板子替换）                     */
/* ======================================================================== */
#if defined(DART_PORT_STM32F4)

#include "main.h"       /* CubeMX 生成：引脚宏 LOAD_MOS_Pin / GATE_Pin ... */
#include "usart.h"      /* huart1: 上位机串口 */
#include "can.h"        /* hcan1: 2006/6020/M8010 */
#include "adc.h"        /* hadc1: 电池电压 */

/* ---------------- 串口发送（单缓冲 DMA，忙时丢帧由上位机重试） ------------ */
static uint8_t g_tx_buf[DART_MAX_FRAME];
static volatile bool g_tx_busy = false;

static bool stm32_write(void *ctx, const uint8_t *data, uint16_t len)
{
    (void)ctx;
    if (g_tx_busy || len == 0u || len > (uint16_t)sizeof(g_tx_buf)) {
        return false;   /* TODO(工程)：改成环形缓冲 + 半满中断，可彻底消除丢帧 */
    }
    memcpy(g_tx_buf, data, len);
    g_tx_busy = true;
    if (HAL_UART_Transmit_DMA(&huart1, g_tx_buf, len) != HAL_OK) {
        g_tx_busy = false;
        return false;
    }
    return true;
}

void HAL_UART_TxCpltCallback(UART_HandleTypeDef *huart)
{
    if (huart->Instance == USART1) {
        g_tx_busy = false;
    }
}

static uint32_t stm32_now_ms(void *ctx)
{
    (void)ctx;
    return HAL_GetTick();
}

/* ------------------------------ 安全输出 -------------------------------- */
static bool g_load_on = false;

static void stm32_set_load_mos(void *ctx, bool on)
{
    (void)ctx;
    g_load_on = on;
    HAL_GPIO_WritePin(LOAD_MOS_GPIO_Port, LOAD_MOS_Pin, on ? GPIO_PIN_SET : GPIO_PIN_RESET);
}

static void stm32_set_gate(void *ctx, bool open)
{
    (void)ctx;
    /* TODO(工程)：闸门若由电机/气缸驱动，这里替换为对应的 CAN/GPIO 动作 */
    HAL_GPIO_WritePin(GATE_GPIO_Port, GATE_Pin, open ? GPIO_PIN_SET : GPIO_PIN_RESET);
}

static void stm32_set_magnet(void *ctx, bool on, float amp)
{
    (void)ctx;
    /* TODO(工程)：用 TIM PWM 占空比按 amp 调节磁吸电流；此处只做通断 */
    (void)amp;
    HAL_GPIO_WritePin(MAGNET_GPIO_Port, MAGNET_Pin, on ? GPIO_PIN_SET : GPIO_PIN_RESET);
}

static void stm32_set_feed_arm(void *ctx, int8_t dir)
{
    (void)ctx;
    /* 双电控阀：dir>0 伸出，dir<0 收回，0 中位保持 */
    HAL_GPIO_WritePin(ARM_OUT_GPIO_Port, ARM_OUT_Pin, (dir > 0) ? GPIO_PIN_SET : GPIO_PIN_RESET);
    HAL_GPIO_WritePin(ARM_IN_GPIO_Port, ARM_IN_Pin, (dir < 0) ? GPIO_PIN_SET : GPIO_PIN_RESET);
}

static void stm32_set_fan(void *ctx, bool on)
{
    (void)ctx;
    HAL_GPIO_WritePin(FAN_GPIO_Port, FAN_Pin, on ? GPIO_PIN_SET : GPIO_PIN_RESET);
}

/* ------------------------------ CAN 电流输出 ---------------------------- */
/* 0x1FF/0x200 电流帧满量程：C620 为 ±20A，GM6020 为 ±3A，按实际电调改 */
#define CAN_CUR_FULL_SCALE_A   20.0f
#define CAN_CUR_RAW_MAX        16384.0f

static int16_t amp_to_raw(float amp)
{
    float raw = amp / CAN_CUR_FULL_SCALE_A * CAN_CUR_RAW_MAX;
    if (raw > CAN_CUR_RAW_MAX) {
        raw = CAN_CUR_RAW_MAX;
    }
    if (raw < -CAN_CUR_RAW_MAX) {
        raw = -CAN_CUR_RAW_MAX;
    }
    return (int16_t)raw;
}

static volatile int16_t g_can_cur[4];   /* 0x1FF 四路缓存 */

static void can_flush_1ff(void)
{
    CAN_TxHeaderTypeDef hdr;
    uint8_t data[8];
    uint32_t mailbox;
    uint8_t i;

    hdr.StdId = 0x1FFu;
    hdr.ExtId = 0u;
    hdr.IDE = CAN_ID_STD;
    hdr.RTR = CAN_RTR_DATA;
    hdr.DLC = 8u;
    hdr.TransmitGlobalTime = DISABLE;
    for (i = 0u; i < 4u; i++) {
        data[2u * i]      = (uint8_t)(g_can_cur[i] >> 8);
        data[2u * i + 1u] = (uint8_t)(g_can_cur[i] & 0xFF);
    }
    (void)HAL_CAN_AddTxMessage(&hcan1, &hdr, data, &mailbox);
}

static void stm32_motor_set_current(void *ctx, uint8_t id, float amp)
{
    (void)ctx;
    switch (id) {
    case DART_MOTOR_M8010:
        /* TODO(工程)：M8010 走达妙 DM 协议（0x00 使能 / 0x20 MIT 或 0x10 力位混控），
         * 这里演示的是“把 A 换算成协议里的 torque 标度”的写法，按电机手册替换。 */
        /* dm_set_torque(m8010_id, amp * DM_AMP_TO_TORQUE); */
        break;
    case DART_MOTOR_YAW:
        g_can_cur[0] = amp_to_raw(amp);     /* 2006 接 C610，槽位 0 */
        can_flush_1ff();
        break;
    case DART_MOTOR_FEED:
        g_can_cur[1] = amp_to_raw(amp);     /* 6020，槽位 1 */
        can_flush_1ff();
        break;
    default:
        break;
    }
}

/* ---------------------------- CAN 反馈缓存 ------------------------------ */
static volatile int32_t  g_pos_mdeg[DART_MOTOR_COUNT] = {
    DART_POS_INVALID, DART_POS_INVALID, DART_POS_INVALID
};
static volatile int16_t  g_cur_ca[DART_MOTOR_COUNT];
static volatile int8_t   g_temp_c[DART_MOTOR_COUNT];
static volatile uint32_t g_pos_tick[DART_MOTOR_COUNT];

/* 在 HAL_CAN_RxFifo0MsgPendingCallback 里调用 */
void dart_port_stm32_on_can_rx(const CAN_RxHeaderTypeDef *hdr, const uint8_t *data)
{
    uint8_t slot;
    if (hdr == NULL || hdr->DLC < 7u) {
        return;
    }
    if (hdr->StdId >= 0x201u && hdr->StdId <= 0x20Bu) {
        /* 2006/6020 标准反馈：angle u16 | speed i16 | current i16 | temp u8 */
        uint16_t angle = (uint16_t)((data[0] << 8) | data[1]);
        int16_t  cur   = (int16_t)((data[4] << 8) | data[5]);
        int8_t   temp  = (int8_t)data[6];
        slot = (uint8_t)(hdr->StdId - 0x201u);
        if (slot == 0u) {
            g_pos_mdeg[DART_MOTOR_YAW] = (int32_t)angle * 360000 / 8192;  /* 0..8191 机械角 */
            g_cur_ca[DART_MOTOR_YAW]   = (int16_t)(cur * 100 / 16384);
            g_temp_c[DART_MOTOR_YAW]   = temp;
            g_pos_tick[DART_MOTOR_YAW] = HAL_GetTick();
        } else if (slot == 1u) {
            g_pos_mdeg[DART_MOTOR_FEED] = (int32_t)angle * 360000 / 8192;
            g_cur_ca[DART_MOTOR_FEED]   = (int16_t)(cur * 100 / 16384);
            g_temp_c[DART_MOTOR_FEED]   = temp;
            g_pos_tick[DART_MOTOR_FEED] = HAL_GetTick();
        }
    }
    /* TODO(工程)：M8010 反馈帧在这里解析，写到 g_pos_mdeg[DART_MOTOR_M8010] */
}

static int32_t stm32_motor_get_pos(void *ctx, uint8_t id)
{
    uint16_t timeout = (uint16_t)(dart_param_get(DART_P_SERVO_BUS_TIMEOUT) + 0.5f);
    (void)ctx;
    if (id >= (uint8_t)DART_MOTOR_COUNT) {
        return DART_POS_INVALID;
    }
    if ((uint32_t)(HAL_GetTick() - g_pos_tick[id]) > (uint32_t)timeout) {
        return DART_POS_INVALID;    /* 超时无反馈 */
    }
    return g_pos_mdeg[id];
}

/* ------------------------------ 数字输入 -------------------------------- */
static uint16_t stm32_read_limits(void *ctx)
{
    uint16_t io = 0u;
    (void)ctx;
#define SET_BIT_IF(bit, port, pin) \
    do { if (HAL_GPIO_ReadPin((port), (pin)) == GPIO_PIN_SET) { io |= DART_IO_BIT(bit); } } while (0)

    SET_BIT_IF(DART_IO_GATE_OPEN_LS,  GATE_OPEN_LS_GPIO_Port,  GATE_OPEN_LS_Pin);
    SET_BIT_IF(DART_IO_GATE_CLOSE_LS, GATE_CLOSE_LS_GPIO_Port, GATE_CLOSE_LS_Pin);
    SET_BIT_IF(DART_IO_BOW_FULL,      BOW_FULL_GPIO_Port,      BOW_FULL_Pin);
    SET_BIT_IF(DART_IO_RELEASE_READY, RELEASE_READY_GPIO_Port, RELEASE_READY_Pin);
    SET_BIT_IF(DART_IO_FEED_INDEX,    FEED_INDEX_GPIO_Port,    FEED_INDEX_Pin);
    SET_BIT_IF(DART_IO_ARM_OUT,       ARM_OUT_LS_GPIO_Port,    ARM_OUT_LS_Pin);
    SET_BIT_IF(DART_IO_ARM_IN,        ARM_IN_LS_GPIO_Port,     ARM_IN_LS_Pin);
    SET_BIT_IF(DART_IO_TRIGGER_ONLINE, TRIGGER_ONLINE_GPIO_Port, TRIGGER_ONLINE_Pin);
    /* 急停按钮按下为高（低有效硬件请在这里取反） */
    SET_BIT_IF(DART_IO_ESTOP_BTN,     ESTOP_BTN_GPIO_Port,     ESTOP_BTN_Pin);
#undef SET_BIT_IF

    /* 视觉链路：上电即视为在线，若接 H7 视觉板请改成心跳/握手判定 */
    io |= DART_IO_BIT(DART_IO_VISION_LINK);
    if (g_load_on) {
        io |= DART_IO_BIT(DART_IO_LOAD_MOS);
    }
    return io;
}

/* ------------------------------ 触发脉冲 -------------------------------- */
static uint32_t g_trig_off_tick = 0u;
static bool     g_trig_on = false;

static void stm32_trigger_pulse(void *ctx, uint16_t ms)
{
    (void)ctx;
    HAL_GPIO_WritePin(TRIGGER_GPIO_Port, TRIGGER_Pin, GPIO_PIN_SET);
    g_trig_on = true;
    g_trig_off_tick = HAL_GetTick() + ms;
}

/* 每 1ms 调用：处理触发脉冲回沿 */
void dart_port_stm32_poll(void)
{
    if (g_trig_on && (int32_t)(HAL_GetTick() - g_trig_off_tick) >= 0) {
        HAL_GPIO_WritePin(TRIGGER_GPIO_Port, TRIGGER_Pin, GPIO_PIN_RESET);
        g_trig_on = false;
    }
}

static int32_t stm32_read_battery_mv(void *ctx)
{
    uint32_t raw;
    (void)ctx;
    if (HAL_ADC_Start(&hadc1) != HAL_OK) {
        return 0;
    }
    if (HAL_ADC_PollForConversion(&hadc1, 2u) != HAL_OK) {
        (void)HAL_ADC_Stop(&hadc1);
        return 0;
    }
    raw = HAL_ADC_GetValue(&hadc1);
    (void)HAL_ADC_Stop(&hadc1);
    /* TODO(工程)：按实际分压比修正，下面按 1:11 分压、3.3V 参考 */
    return (int32_t)(raw * 3300u / 4095u * 11u);
}

static int16_t stm32_motor_get_temp(void *ctx, uint8_t id)
{
    (void)ctx;
    return (id < (uint8_t)DART_MOTOR_COUNT) ? (int16_t)g_temp_c[id] : 0;
}

static int16_t stm32_motor_get_current(void *ctx, uint8_t id)
{
    (void)ctx;
    return (id < (uint8_t)DART_MOTOR_COUNT) ? g_cur_ca[id] : 0;
}

/* ------------------------------ 参数区 Flash ---------------------------- */
#define PARAM_FLASH_ADDR    0x08060000u     /* TODO(工程)：不能与代码段重叠 */
#define PARAM_FLASH_SECTOR  FLASH_SECTOR_7  /* F401 512KB 的最后一个扇区 */

static bool stm32_param_flash_read(void *ctx, uint32_t off, void *buf, uint32_t len)
{
    (void)ctx;
    memcpy(buf, (const void *)(PARAM_FLASH_ADDR + off), len);
    return true;
}

static bool stm32_param_flash_write(void *ctx, uint32_t off, const void *buf, uint32_t len)
{
    const uint8_t *src = (const uint8_t *)buf;
    uint32_t addr = PARAM_FLASH_ADDR + off;
    uint32_t i;
    FLASH_EraseInitTypeDef er;
    uint32_t sect_err = 0u;
    bool ok = true;

    (void)ctx;
    /* 整扇区重写：先擦除再按字编程（STM32F4 只能 1->0，且以字为单位） */
    HAL_FLASH_Unlock();
    er.TypeErase    = FLASH_TYPEERASE_SECTORS;
    er.Sector       = PARAM_FLASH_SECTOR;
    er.NbSectors    = 1u;
    er.VoltageRange = FLASH_VOLTAGE_RANGE_3;
    if (HAL_FLASHEx_Erase(&er, &sect_err) != HAL_OK) {
        HAL_FLASH_Lock();
        return false;
    }
    for (i = 0u; i < len; i += 4u) {
        uint32_t word = 0xFFFFFFFFu;
        uint32_t n = (len - i >= 4u) ? 4u : (len - i);
        memcpy(&word, &src[i], n);
        if (HAL_FLASH_Program(FLASH_TYPEPROGRAM_WORD, addr + i, word) != HAL_OK) {
            ok = false;
            break;
        }
    }
    HAL_FLASH_Lock();
    return ok;
}

/* ------------------------------ 端口实例 -------------------------------- */
const dart_port_t dart_port_stm32f4 = {
    .ctx              = NULL,
    .write            = stm32_write,
    .now_ms           = stm32_now_ms,
    .set_load_mos     = stm32_set_load_mos,
    .set_gate         = stm32_set_gate,
    .set_magnet       = stm32_set_magnet,
    .set_fan          = stm32_set_fan,
    .set_feed_arm     = stm32_set_feed_arm,
    .motor_set_current = stm32_motor_set_current,
    .motor_get_pos    = stm32_motor_get_pos,
    .read_limits      = stm32_read_limits,
    .read_battery_mv  = stm32_read_battery_mv,
    .motor_get_temp   = stm32_motor_get_temp,
    .motor_get_current = stm32_motor_get_current,
    .read_tension_ckg = NULL,   /* 没有拉力传感器时用 charge_rate 估算 */
    .trigger_pulse    = stm32_trigger_pulse,
    .param_flash_read = stm32_param_flash_read,
    .param_flash_write = stm32_param_flash_write
};

#endif /* DART_PORT_STM32F4 */

/* ======================================================================== */
/*                      二、应用层（与芯片无关，PC 可编译）                  */
/* ======================================================================== */
static dart_parser_t      g_parser;
static dart_tx_t          g_tx;
static dart_ctl_t         g_ctl;
static dart_param_flash_t g_flash;
static bool               g_ready = false;
static uint32_t           g_tele_acc = 0u;
static uint32_t           g_tele_period = 20u;      /* 50Hz */
static uint8_t            g_dump_idx = 0xFFu;       /* GET_ALL_PARAMS 逐条发送游标 */

static void app_send_ack(const dart_frame_t *f, uint8_t code, uint16_t detail)
{
    (void)dart_proto_send_ack(&g_tx, f->cmd, f->seq, code, detail);
}

static void app_refresh_telemetry_period(void)
{
    float rate = dart_param_get(DART_P_TELEMETRY_RATE);
    if (rate < 1.0f) {
        rate = 1.0f;
    }
    g_tele_period = (uint32_t)(1000.0f / rate);
    if (g_tele_period == 0u) {
        g_tele_period = 1u;
    }
}

static void app_on_frame(void *user, const dart_frame_t *f)
{
    const uint8_t *pl = f->payload;

    (void)user;
    dart_ctl_on_frame(&g_ctl);      /* 任意合法帧都算上位机在线 */

    switch (f->cmd) {
    case DART_CMD_HEARTBEAT:
        if (f->len >= 4u) {
            dart_ctl_on_heartbeat(&g_ctl, dart_get_u32(pl));
        } else {
            dart_ctl_on_heartbeat(&g_ctl, 0u);
        }
        break;

    case DART_CMD_PING:
        if (f->len < 4u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        (void)dart_proto_send_pong(&g_tx, dart_get_u32(pl), g_ctl.tick_ms);
        break;

    case DART_CMD_GET_PARAM:
        if (f->len < 2u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        {
            uint16_t pid = dart_get_u16(pl);
            if (dart_param_exists(pid)) {
                (void)dart_proto_send_param_value(&g_tx, pid, dart_param_get(pid));
            } else {
                app_send_ack(f, DART_ACK_BAD_PARAM, pid);
            }
        }
        break;

    case DART_CMD_SET_PARAM:
        if (f->len < 6u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        {
            uint16_t pid = dart_get_u16(pl);
            float val = dart_get_f32(pl + 2);
            if (dart_param_set(pid, val) != 0) {
                app_send_ack(f, DART_ACK_BAD_PARAM, pid);
            } else {
                if (pid == (uint16_t)DART_P_TELEMETRY_RATE) {
                    app_refresh_telemetry_period();
                }
                app_send_ack(f, DART_ACK_OK, pid);
            }
        }
        break;

    case DART_CMD_GET_ALL_PARAMS:
        g_dump_idx = 0u;            /* 由主循环节流发送，避免串口 DMA 拥塞 */
        break;

    case DART_CMD_SAVE_PARAMS:
        if (g_flash.write == NULL) {
            app_send_ack(f, DART_ACK_UNSUPPORTED, 0u);
        } else {
            int rc = dart_params_save(&g_flash);
            app_send_ack(f, (rc == 0) ? DART_ACK_OK : DART_ACK_BAD_PARAM, (uint16_t)rc);
        }
        break;

    case DART_CMD_LOAD_DEFAULT_PARAMS:
        dart_params_reset_default();
        app_refresh_telemetry_period();
        app_send_ack(f, DART_ACK_OK, 0u);
        break;

    case DART_CMD_ACTION:
        if (f->len < 3u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        {
            uint8_t act = pl[0];
            uint16_t arg = dart_get_u16(pl + 1);
            int rc = dart_ctl_action(&g_ctl, act, arg);
            app_send_ack(f, (uint8_t)rc,
                         (rc == DART_ACK_BAD_STATE) ? (uint16_t)g_ctl.state : arg);
        }
        break;

    case DART_CMD_SET_MODE:
        if (f->len < 1u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        app_send_ack(f, (uint8_t)dart_ctl_set_mode(&g_ctl, pl[0]), 0u);
        break;

    case DART_CMD_AIM:
        if (f->len < 6u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        app_send_ack(f, (uint8_t)dart_ctl_aim(&g_ctl, dart_get_i32(pl), dart_get_i16(pl + 4)), 0u);
        break;

    case DART_CMD_SET_TARGET:
        if (f->len < 7u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        app_send_ack(f, (uint8_t)dart_ctl_set_target(&g_ctl, pl[0],
                                                    dart_get_u16(pl + 1), dart_get_i32(pl + 3)), 0u);
        break;

    case DART_CMD_CALIB_POINT:
        /* 标定点由上位机保存并做最小二乘，下位机只回执；CALIB_WRITE 才落参数 */
        if (f->len < 8u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        dart_ctl_calib_begin(&g_ctl);
        app_send_ack(f, DART_ACK_OK, 0u);
        break;

    case DART_CMD_CALIB_WRITE:
        if (f->len < 15u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        {
            float version;
            (void)dart_param_set(DART_P_CALIB_K, dart_get_f32(pl + 2));
            (void)dart_param_set(DART_P_CALIB_B, dart_get_f32(pl + 6));
            (void)dart_param_set(DART_P_CALIB_QUAD, dart_get_f32(pl + 10));
            version = dart_param_get(DART_P_CALIB_VERSION) + 1.0f;
            (void)dart_param_set(DART_P_CALIB_VERSION, version);
            dart_ctl_calib_end(&g_ctl);
            app_send_ack(f, DART_ACK_OK, (uint16_t)(version + 0.5f));
        }
        break;

    case DART_CMD_ESTOP:
        dart_ctl_estop(&g_ctl, (f->len >= 1u) ? pl[0] : 0u);
        app_send_ack(f, DART_ACK_OK, 0u);
        break;

    case DART_CMD_CLEAR_FAULT:
        app_send_ack(f, (uint8_t)dart_ctl_clear_fault(&g_ctl), 0u);
        break;

    case DART_CMD_SET_TENSION:
        if (f->len < 4u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        app_send_ack(f, (uint8_t)dart_ctl_set_tension(&g_ctl, dart_get_f32(pl)), 0u);
        break;

    case DART_CMD_MOTOR_TEST:
        if (f->len < 7u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        app_send_ack(f, (uint8_t)dart_ctl_motor_test(&g_ctl, pl[0], dart_get_f32(pl + 1),
                                                    dart_get_u16(pl + 5)), 0u);
        break;

    case DART_CMD_VISION_TARGET:
        if (f->len < 11u) {
            app_send_ack(f, DART_ACK_BAD_PARAM, 0u);
            break;
        }
        {
            /* u8 有效 + i32 yaw + i16 pitch + i32 距离cm */
            uint8_t valid = pl[0];
            int32_t yaw   = dart_get_i32(pl + 1);
            int16_t pitch = dart_get_i16(pl + 5);
            int32_t dist  = dart_get_i32(pl + 7);
            if (valid != 0u) {
                (void)dart_ctl_set_target(&g_ctl, DART_TARGET_MANUAL,
                                          (uint16_t)((dist > 0 && dist < 65535) ? dist : 0), yaw);
                dart_ctl_set_attitude(&g_ctl, 0, pitch);
            }
            app_send_ack(f, DART_ACK_OK, 0u);
        }
        break;

    default:
        app_send_ack(f, DART_ACK_UNSUPPORTED, 0u);
        break;
    }
}

void dart_app_init_with(const dart_port_t *port)
{
    int rc = 1;

    if (port == NULL) {
        return;
    }

    g_flash.read  = port->param_flash_read;
    g_flash.write = port->param_flash_write;
    g_flash.ctx   = port->ctx;
    g_flash.base_offset = 0u;

    dart_params_reset_default();
    if (g_flash.read != NULL) {
        rc = dart_params_load(&g_flash);        /* -1 = CRC/魔数错，保持默认值 */
    }

    dart_ctl_init(&g_ctl, port);
    dart_ctl_set_param_ok(&g_ctl, (rc != -1));
    if (rc == -1) {
        g_ctl.faults |= DART_FAULT_BIT(DART_FAULT_PARAM_CRC);
    }

    dart_parser_init(&g_parser, app_on_frame, NULL);
    dart_tx_init(&g_tx, port->write, port->ctx);

    app_refresh_telemetry_period();
    g_tele_acc = 0u;
    g_dump_idx = 0xFFu;
    g_ready = true;

    (void)dart_proto_send_version(&g_tx, DART_FW_MAJOR, DART_FW_MINOR, DART_FW_PATCH,
                                  DART_BOARD_NAME);
}

void dart_app_on_rx(const uint8_t *data, uint16_t len)
{
    if (!g_ready || data == NULL) {
        return;
    }
    (void)dart_proto_feed_buf(&g_parser, data, len);
}

void dart_app_loop(void)
{
    dart_event_msg_t ev;
    dart_shot_report_t shot;
    dart_telemetry_t tm;
    uint16_t passed;
    uint16_t failed;

    if (!g_ready) {
        return;
    }

#if defined(DART_PORT_STM32F4)
    dart_port_stm32_poll();     /* 触发脉冲回沿等非阻塞 IO */
#endif

    /* 1ms 步进；若主循环抖动，可改为按 port->now_ms() 差值传入实际 dt */
    dart_ctl_tick(&g_ctl, 1u);

    while (dart_ctl_pop_event(&g_ctl, &ev)) {
        (void)dart_proto_send_event(&g_tx, ev.level, ev.code, ev.text);
    }
    if (dart_ctl_take_shot(&g_ctl, &shot)) {
        (void)dart_proto_send_shot(&g_tx, &shot);
    }
    if (dart_ctl_take_selfcheck(&g_ctl, &passed, &failed)) {
        (void)dart_proto_send_selfcheck(&g_tx, passed, failed);
    }

    /* GET_ALL_PARAMS：每毫秒回一条，72 条约 72ms 发完 */
    if (g_dump_idx < (uint8_t)DART_PARAM_COUNT) {
        (void)dart_proto_send_param_value(&g_tx, dart_param_ids[g_dump_idx],
                                          dart_param[g_dump_idx]);
        g_dump_idx++;
        if (g_dump_idx >= (uint8_t)DART_PARAM_COUNT) {
            (void)dart_proto_send_param_list_end(&g_tx);
            g_dump_idx = 0xFFu;
        }
    }

    if (++g_tele_acc >= g_tele_period) {
        g_tele_acc = 0u;
        dart_ctl_fill_telemetry(&g_ctl, &tm);
        (void)dart_proto_send_telemetry(&g_tx, &tm);
    }
}

#if defined(DART_PORT_STM32F4)
/* CubeMX 工程里在 main() 里调用一次；主循环里每 1ms 调一次 dart_app_loop() */
void dart_app_init(void)
{
    dart_app_init_with(&dart_port_stm32f4);
}
#endif
