/**
 * @file    dart_port.h
 * @brief   硬件抽象层：所有与芯片/外设相关的操作都通过本结构体注入
 *
 * 移植到新板子（F401/F407/H743）或换串口外设时，只需重新实现
 * dart_port_t 里的函数指针，协议、参数、状态机代码一行都不用改。
 *
 * 约定：
 *  - 时间单位 ms；角度单位 0.001°(mdeg)；拉力单位 0.01kg(ckg)；
 *    电流单位 A（浮点），电流反馈单位 0.01A。
 *  - motor_get_pos() 无反馈时返回 DART_POS_INVALID（不要返回 0，0 是合法角度）。
 *  - read_limits() 返回的位定义必须与 dart_io_bit_t 一致。
 *  - 任何回调都不得阻塞超过 100us，也不要在回调里调用本模块的 API。
 */
#ifndef DART_PORT_H
#define DART_PORT_H

#include <stdint.h>
#include <stdbool.h>

/* ------------------------------------------------------------------ 电机 */
#define DART_MOTOR_M8010   0u   /* 储能/收弦电机（达妙 M8010） */
#define DART_MOTOR_YAW     1u   /* Yaw 回转（2006） */
#define DART_MOTOR_FEED    2u   /* 转盘（6020） */
#define DART_MOTOR_COUNT   3u

#define DART_POS_INVALID   ((int32_t)0x80000000)

/* --------------------------------------------------------------- IO 位图 */
typedef enum {
    DART_IO_GATE_OPEN_LS  = 0,   /* 闸门开限位 */
    DART_IO_GATE_CLOSE_LS = 1,   /* 闸门关限位 */
    DART_IO_BOW_FULL      = 2,   /* 满弓到位（发射后必须清零，用于判定撒放成功） */
    DART_IO_RELEASE_READY = 3,   /* 撒放器就位 */
    DART_IO_FEED_INDEX    = 4,   /* 转盘到位 */
    DART_IO_ARM_OUT       = 5,   /* 换弹臂伸出到位 */
    DART_IO_ARM_IN        = 6,   /* 换弹臂收回到位 */
    DART_IO_MAGNET_ON     = 7,   /* 磁吸通电反馈 */
    DART_IO_TRIGGER_ONLINE = 8,  /* 镖体触发装置在线 */
    DART_IO_LOW_BATT_LED  = 9,   /* 低电指示 */
    DART_IO_ESTOP_BTN     = 10,  /* 急停按钮按下（高有效） */
    DART_IO_LOAD_MOS      = 11,  /* 负载 MOS 导通 */
    DART_IO_VISION_LINK   = 12   /* 视觉链路在线 */
} dart_io_bit_t;

#define DART_IO_BIT(b)  ((uint16_t)(1u << (uint16_t)(b)))

/* ------------------------------------------------------------- 硬件抽象层 */
typedef struct dart_port {
    void *ctx;                  /* 用户上下文，原样回传给每个回调 */

    /* 物理层发送：串口 DMA 入队 / USB CDC / 虚拟串口均可；失败返回 false */
    bool     (*write)(void *ctx, const uint8_t *data, uint16_t len);
    uint32_t (*now_ms)(void *ctx);

    /* 安全输出 */
    void (*set_load_mos)(void *ctx, bool on);   /* 负载 MOS：false 立即断开储能动力 */
    void (*set_gate)(void *ctx, bool open);     /* 闸门：true 开 */

    /* 执行器（可为 NULL，状态机会跳过） */
    void (*set_magnet)(void *ctx, bool on, float amp);
    void (*set_fan)(void *ctx, bool on);
    void (*set_feed_arm)(void *ctx, int8_t dir);   /* 换弹臂：0 保持 / 1 伸出 / -1 收回 */
    void (*motor_set_current)(void *ctx, uint8_t id, float amp);

    /* 反馈 */
    int32_t  (*motor_get_pos)(void *ctx, uint8_t id);       /* mdeg，无反馈 DART_POS_INVALID */
    uint16_t (*read_limits)(void *ctx);                     /* dart_io_bit_t 位图 */
    int32_t  (*read_battery_mv)(void *ctx);
    int16_t  (*motor_get_temp)(void *ctx, uint8_t id);      /* ℃ */
    int16_t  (*motor_get_current)(void *ctx, uint8_t id);   /* 0.01A */
    int32_t  (*read_tension_ckg)(void *ctx);                /* 可选：NULL 时用 charge_rate 估算 */

    /* 动作 */
    void (*trigger_pulse)(void *ctx, uint16_t ms);          /* 触发镖体指示灯，脉宽 ms */

    /* 参数区 Flash（扇区擦写在 write 内部完成） */
    bool (*param_flash_read)(void *ctx, uint32_t offset, void *buf, uint32_t len);
    bool (*param_flash_write)(void *ctx, uint32_t offset, const void *buf, uint32_t len);
} dart_port_t;

/* ------------------------------------------------------------ 应用层入口 */
/* 实现在 dart_port_stm32f4_example.c，接口本身与芯片无关，便于 PC 上联调 */
void dart_app_init_with(const dart_port_t *port);
void dart_app_loop(void);                               /* 每 1ms 调用一次 */
void dart_app_on_rx(const uint8_t *data, uint16_t len); /* 串口接收回调里调用 */
/* 仅 DART_PORT_STM32F4 构建提供：直接绑定 dart_port_stm32f4 实例 */
void dart_app_init(void);

#endif /* DART_PORT_H */
