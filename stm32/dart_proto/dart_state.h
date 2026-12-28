/**
 * @file    dart_state.h
 * @brief   主状态机（纯 C99，与芯片无关）
 *
 * 状态链：BOOT -> SELF_CHECK -> IDLE -> ARMING -> READY_LOCKED -> GATE_OPEN
 *         -> FIRING -> GATE_CLOSE -> COOLDOWN -> FEEDING -> IDLE / ARMING
 * 异常：任意状态 -> FAULT（故障位） / ESTOP（急停）
 *
 * 时间参数全部取自 dart_param[]，本文件不出现硬编码时序。
 */
#ifndef DART_STATE_H
#define DART_STATE_H

#include <stdint.h>
#include <stdbool.h>

#include "dart_port.h"
#include "dart_protocol.h"
#include "dart_params.h"

/* --------------------------------------------------------------- 主状态 */
typedef enum {
    DART_STATE_BOOT = 0,
    DART_STATE_SELF_CHECK = 1,
    DART_STATE_IDLE = 2,
    DART_STATE_ARMING = 3,
    DART_STATE_READY_LOCKED = 4,
    DART_STATE_GATE_OPEN = 5,
    DART_STATE_FIRING = 6,
    DART_STATE_GATE_CLOSE = 7,
    DART_STATE_COOLDOWN = 8,
    DART_STATE_FEEDING = 9,
    DART_STATE_FAULT = 10,
    DART_STATE_ESTOP = 11,
    DART_STATE_CALIB = 12,
    DART_STATE_MANUAL = 13,
    DART_STATE_COUNT = 14
} dart_state_t;

/* --------------------------------------------------------------- 动作码 */
typedef enum {
    DART_ACT_SELF_CHECK = 0,
    DART_ACT_ARM_LOCKED = 1,
    DART_ACT_GATE_OPEN = 2,
    DART_ACT_FIRE = 3,
    DART_ACT_GATE_CLOSE = 4,
    DART_ACT_COOLDOWN = 5,
    DART_ACT_FEED = 6,
    DART_ACT_CHARGE = 7,
    DART_ACT_RELEASE_TENSION = 8,
    DART_ACT_HOME = 9,
    DART_ACT_ESTOP = 10,
    DART_ACT_RECOVER = 11,
    DART_ACT_ABORT = 12
} dart_action_t;

/* --------------------------------------------------------------- 运行模式 */
typedef enum {
    DART_MODE_MANUAL = 0,
    DART_MODE_SEMI_AUTO = 1,
    DART_MODE_AUTO = 2,
    DART_MODE_DEBUG = 3
} dart_mode_t;

/* --------------------------------------------------------------- 故障位 */
/* 0..13 与 protocol.py Fault 一致；bit14/15 为本地扩展，上位机按未知位显示 */
typedef enum {
    DART_FAULT_OVERCURRENT = 0,
    DART_FAULT_OVERTEMP = 1,
    DART_FAULT_LOW_VOLTAGE = 2,
    DART_FAULT_ARM_TIMEOUT = 3,
    DART_FAULT_FEED_JAM = 4,
    DART_FAULT_RELEASE_FAIL = 5,
    DART_FAULT_ENCODER_ERR = 6,
    DART_FAULT_ESTOP_TRIGGERED = 7,
    DART_FAULT_VISION_LOST = 8,
    DART_FAULT_PARAM_CRC = 9,
    DART_FAULT_CAN_BUS = 10,
    DART_FAULT_LIMIT_CONFLICT = 11,
    DART_FAULT_TRIGGER_OFFLINE = 12,
    DART_FAULT_SELFCHECK_FAIL = 13,
    DART_FAULT_COMM_LOSS = 15    /* 本地扩展：上位机心跳丢失 */
} dart_fault_t;

#define DART_FAULT_BIT(f)   ((uint16_t)(1u << (uint16_t)(f)))

/* --------------------------------------------------------------- 目标 */
#define DART_TARGET_SENTRY_POST  0u
#define DART_TARGET_BASE         1u
#define DART_TARGET_MANUAL       2u
#define DART_DIST_SENTRY_CM      1600u   /* 前哨站 16 m */
#define DART_DIST_BASE_CM        2560u   /* 基地 25.6 m */

/* --------------------------------------------------------------- 事件 */
#define DART_EVT_TEXT_MAX   24u
#define DART_EVT_QUEUE_LEN  4u

#define DART_EVT_STATE_CHANGED  1u
#define DART_EVT_FAULT_SET      2u
#define DART_EVT_FAULT_CLEAR    3u
#define DART_EVT_SHOT           4u
#define DART_EVT_SELFCHECK      5u
#define DART_EVT_COMM_LOST      6u
#define DART_EVT_COMM_OK        7u

typedef struct {
    uint8_t  level;                     /* 0 调试 / 1 信息 / 2 警告 / 3 错误 */
    uint16_t code;
    char     text[DART_EVT_TEXT_MAX];   /* ASCII 短标签，如 "ARMING" */
} dart_event_msg_t;

/* ------------------------------------------------------------- 控制块 */
typedef struct dart_ctl {
    const dart_port_t *port;

    /* 时间基准（由 dt_ms 累加，便于 PC 上跑确定性测试） */
    uint32_t tick_ms;
    uint32_t state_ms;
    uint32_t sub_ms;
    uint32_t last_shot_ms;
    uint32_t mission_start_ms;
    uint32_t hb_last_ms;
    uint32_t gate_open_ms;

    uint8_t  state;
    uint8_t  prev_state;
    uint8_t  mode;
    uint16_t faults;

    /* 链路 / 自检 */
    bool     hb_seen;
    bool     param_ok;
    bool     sc_ready;      /* 有未取走的 SELFCHECK 结果 */
    uint16_t sc_passed;
    uint16_t sc_failed;
    uint8_t  sample_acc;

    /* 拉力（0.01kg） */
    uint16_t tension_ckg;
    uint16_t tension_target_ckg;

    /* Yaw */
    int32_t  yaw_mdeg;
    int32_t  yaw_target_mdeg;
    int16_t  roll_mdeg;
    int16_t  pitch_mdeg;

    /* 电参数 */
    int32_t  battery_mv;
    int16_t  cur_ca[DART_MOTOR_COUNT];
    int8_t   temp_c[DART_MOTOR_COUNT];
    uint16_t io_bits;

    /* 镖 */
    uint8_t  darts_left;
    uint8_t  shots;
    uint16_t shot_id;
    uint16_t cycle_ms;
    uint8_t  feed_retry;

    /* 目标 */
    uint8_t  target_type;
    uint16_t target_dist_cm;

    /* 输出状态（同时并入遥测 io_bits） */
    bool     load_on;
    bool     gate_open;
    bool     magnet_on;
    bool     trigger_done;
    bool     shot_pending;
    dart_shot_report_t shot;

    /* 控制内部量 */
    float    tension_integ;
    float    tension_err_prev;
    float    yaw_integ;
    float    yaw_err_prev;
    float    tension_model_ckg;     /* 无拉力传感器时的估算 */
    bool     charging;              /* 本拍是否在给储能电机施力 */
    bool     mission_active;

    /* 手动电机测试 */
    uint8_t  mt_id;
    uint32_t mt_until;

    /* 事件环形队列 */
    dart_event_msg_t evt_q[DART_EVT_QUEUE_LEN];
    uint8_t  evt_head;
    uint8_t  evt_tail;
} dart_ctl_t;

/* ------------------------------------------------------------------ API */
void dart_ctl_init(dart_ctl_t *c, const dart_port_t *port);
/* 每 1ms 调用一次；dt_ms 可大于 1（低频调度时按实际间隔传） */
void dart_ctl_tick(dart_ctl_t *c, uint16_t dt_ms);

/* 返回 ACK 结果码：0 成功 / 2 参数错 / 3 状态不允许 / 4 急停中 */
int dart_ctl_action(dart_ctl_t *c, uint8_t action, uint16_t arg);

int dart_ctl_set_mode(dart_ctl_t *c, uint8_t mode);
int dart_ctl_aim(dart_ctl_t *c, int32_t yaw_mdeg, int16_t offset_mdeg);
int dart_ctl_set_target(dart_ctl_t *c, uint8_t target_type, uint16_t dist_cm, int32_t yaw_mdeg);
int dart_ctl_set_tension(dart_ctl_t *c, float kg);
int dart_ctl_motor_test(dart_ctl_t *c, uint8_t motor_id, float amp, uint16_t dur_ms);

void dart_ctl_on_heartbeat(dart_ctl_t *c, uint32_t host_ms);
void dart_ctl_on_frame(dart_ctl_t *c);                 /* 收到任意合法帧，刷新在线状态 */
void dart_ctl_estop(dart_ctl_t *c, uint8_t reason);
int  dart_ctl_clear_fault(dart_ctl_t *c);
void dart_ctl_calib_begin(dart_ctl_t *c);
void dart_ctl_calib_end(dart_ctl_t *c);
void dart_ctl_set_param_ok(dart_ctl_t *c, bool ok);
void dart_ctl_set_attitude(dart_ctl_t *c, int16_t roll_mdeg, int16_t pitch_mdeg);

/* 遥测快照 */
void dart_ctl_fill_telemetry(const dart_ctl_t *c, dart_telemetry_t *t);

/* 待上报数据（取走即清标志） */
bool dart_ctl_take_shot(dart_ctl_t *c, dart_shot_report_t *out);
bool dart_ctl_take_selfcheck(dart_ctl_t *c, uint16_t *passed, uint16_t *failed);
bool dart_ctl_pop_event(dart_ctl_t *c, dart_event_msg_t *out);

const char *dart_state_name(uint8_t state);

#endif /* DART_STATE_H */
