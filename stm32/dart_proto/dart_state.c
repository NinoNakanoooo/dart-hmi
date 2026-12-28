/**
 * @file    dart_state.c
 * @brief   主状态机实现（纯 C99，无平台依赖）
 *
 * 时序要点：
 *  - BOOT 先等 precharge_ms 再做负载 MOS 预充，避免冲击电流；
 *  - ARMING 用拉力闭环收弦，连续满足 safety_lock_delay 才允许进 READY_LOCKED；
 *  - GATE_OPEN 必须在 gate_open_time 内看到开限位，2 倍时间仍无信号判故障；
 *  - FIRING 撒放成功判据是 BOW_FULL 由 1 变 0（务必把满弓信号接到 read_limits）；
 *  - 任意故障都立即断负载 MOS 并把电机电流清零，FAULT 期间每拍持续保持关断。
 */
#include "dart_state.h"

#include <string.h>

/* 参数快捷读取（ID 见 dart_params.h） */
#define P_F(id)    (dart_param_get((uint16_t)(id)))
#define P_MS(id)   ((uint32_t)(P_F(id) + 0.5f))
#define P_SEC_MS(id) ((uint32_t)(P_F(id) * 1000.0f + 0.5f))   /* 单位是 s 的参数 */
#define P_CKG(id)  ((uint16_t)(P_F(id) * 100.0f + 0.5f))
#define P_U8(id)   ((uint8_t)(P_F(id) + 0.5f))
#define P_I32(id)  ((int32_t)(P_F(id) + 0.5f))
#define FBIT(f)    DART_FAULT_BIT(f)

/* 转盘没有速度环时的占位使能电流；真实工程应改为按 feed_speed 的速度环 */
#define DART_FEED_CURRENT_A   2.0f
/* 蓄力到位容差 0.05kg，避免拉力抖动导致一直不满弓 */
#define DART_ARM_TOL_CKG      5u

static const char *const k_state_names[DART_STATE_COUNT] = {
    "BOOT", "SELF_CHECK", "IDLE", "ARMING", "READY_LOCKED", "GATE_OPEN",
    "FIRING", "GATE_CLOSE", "COOLDOWN", "FEEDING", "FAULT", "ESTOP",
    "CALIB", "MANUAL"
};

static void dart_enter(dart_ctl_t *c, uint8_t next);
static void outputs_safe(dart_ctl_t *c);
static void set_fault(dart_ctl_t *c, uint16_t bit, const char *tag);
static void push_event(dart_ctl_t *c, uint8_t level, uint16_t code, const char *tag);
static uint16_t planned_tension_ckg(uint16_t dist_cm, uint8_t target_type);
static void apply_tension_current(dart_ctl_t *c, float amp, uint16_t dt_ms);
static void complete_shot(dart_ctl_t *c);
static void feed_retry_or_fault(dart_ctl_t *c);
static void step_state(dart_ctl_t *c, uint16_t dt_ms);

/* --------------------------------------------------------------- 小工具 */
static int32_t i32_abs(int32_t v)
{
    return (v < 0) ? -v : v;
}

static float clampf(float v, float lo, float hi)
{
    if (v < lo) {
        return lo;
    }
    if (v > hi) {
        return hi;
    }
    return v;
}

const char *dart_state_name(uint8_t state)
{
    if (state < (uint8_t)DART_STATE_COUNT) {
        return k_state_names[state];
    }
    return "?";
}

static void copy_tag(char *dst, const char *src)
{
    uint8_t i = 0u;
    if (src == NULL) {
        dst[0] = '\0';
        return;
    }
    while (src[i] != '\0' && i < (uint8_t)(DART_EVT_TEXT_MAX - 1u)) {
        dst[i] = src[i];
        i++;
    }
    dst[i] = '\0';
}

/* ------------------------------------------------------------- 事件队列 */
static void push_event(dart_ctl_t *c, uint8_t level, uint16_t code, const char *tag)
{
    uint8_t next = (uint8_t)((c->evt_head + 1u) % DART_EVT_QUEUE_LEN);
    dart_event_msg_t *e;

    if (next == c->evt_tail) {          /* 队列满：丢最旧的一条 */
        c->evt_tail = (uint8_t)((c->evt_tail + 1u) % DART_EVT_QUEUE_LEN);
    }
    e = &c->evt_q[c->evt_head];
    e->level = level;
    e->code  = code;
    copy_tag(e->text, tag);
    c->evt_head = next;
}

bool dart_ctl_pop_event(dart_ctl_t *c, dart_event_msg_t *out)
{
    if (c == NULL || out == NULL || c->evt_head == c->evt_tail) {
        return false;
    }
    *out = c->evt_q[c->evt_tail];
    c->evt_tail = (uint8_t)((c->evt_tail + 1u) % DART_EVT_QUEUE_LEN);
    return true;
}

/* ----------------------------------------------------------- 输出安全态 */
static void outputs_safe(dart_ctl_t *c)
{
    const dart_port_t *p = c->port;
    uint8_t i;

    if (p == NULL) {
        return;
    }
    if (p->set_load_mos != NULL) {
        p->set_load_mos(p->ctx, false);     /* 先断动力，再处理其它 */
    }
    c->load_on = false;
    if (p->set_gate != NULL) {
        p->set_gate(p->ctx, false);
    }
    c->gate_open = false;
    if (p->set_magnet != NULL) {
        p->set_magnet(p->ctx, false, 0.0f);
    }
    c->magnet_on = false;
    if (p->set_feed_arm != NULL) {
        p->set_feed_arm(p->ctx, 0);
    }
    if (p->motor_set_current != NULL) {
        for (i = 0u; i < (uint8_t)DART_MOTOR_COUNT; i++) {
            p->motor_set_current(p->ctx, i, 0.0f);
        }
    }
    c->charging = false;
    c->tension_integ = 0.0f;
    c->mt_id = 0xFFu;
}

/* --------------------------------------------------------------- 状态切换 */
static void dart_enter(dart_ctl_t *c, uint8_t next)
{
    uint8_t prev = c->state;
    const dart_port_t *p = c->port;

    c->state_ms = 0u;
    c->sub_ms   = 0u;
    if (prev != next) {
        c->prev_state = prev;
        c->state      = next;
        push_event(c, 1u, DART_EVT_STATE_CHANGED, k_state_names[next]);
    }
    if (p == NULL) {
        return;
    }

    switch (next) {
    case DART_STATE_BOOT:
        outputs_safe(c);
        break;

    case DART_STATE_SELF_CHECK:
        c->sc_passed = 0u;
        c->sc_failed = 0u;
        c->sc_ready  = false;
        c->tension_target_ckg = 0u;
        c->tension_integ = 0.0f;
        if (p->set_gate != NULL) {
            p->set_gate(p->ctx, false);
        }
        c->gate_open = false;
        break;

    case DART_STATE_IDLE:
        c->tension_target_ckg = 0u;
        c->tension_integ = 0.0f;
        if (p->motor_set_current != NULL) {
            p->motor_set_current(p->ctx, DART_MOTOR_M8010, 0.0f);
            p->motor_set_current(p->ctx, DART_MOTOR_FEED, 0.0f);
        }
        if (p->set_magnet != NULL) {
            p->set_magnet(p->ctx, false, 0.0f);
        }
        c->magnet_on = false;
        if (p->set_feed_arm != NULL) {
            p->set_feed_arm(p->ctx, 0);
        }
        if (p->set_gate != NULL) {
            p->set_gate(p->ctx, false);
        }
        c->gate_open = false;
        c->charging  = false;
        break;

    case DART_STATE_ARMING:
        c->tension_integ = 0.0f;
        c->tension_err_prev = 0.0f;
        if (p->set_gate != NULL) {
            p->set_gate(p->ctx, false);     /* 蓄力必须闭闸 */
        }
        c->gate_open = false;
        break;

    case DART_STATE_READY_LOCKED:
        c->tension_err_prev = 0.0f;
        break;

    case DART_STATE_GATE_OPEN:
        c->gate_open_ms = c->tick_ms;
        c->gate_open = true;
        /* 机械锁已咬住弓弦，储能电机卸力，避免开闸期间继续拉弦/过温 */
        if (p->set_load_mos != NULL) {
            p->set_load_mos(p->ctx, true);
        }
        if (p->motor_set_current != NULL) {
            p->motor_set_current(p->ctx, DART_MOTOR_M8010, 0.0f);
        }
        c->tension_integ = 0.0f;
        c->charging = false;
        if (p->set_gate != NULL) {
            p->set_gate(p->ctx, true);
        }
        break;

    case DART_STATE_FIRING:
        c->trigger_done = false;
        break;

    case DART_STATE_GATE_CLOSE:
        c->gate_open = false;
        if (p->set_gate != NULL) {
            p->set_gate(p->ctx, false);
        }
        break;

    case DART_STATE_COOLDOWN:
        if (p->motor_set_current != NULL) {
            p->motor_set_current(p->ctx, DART_MOTOR_M8010, 0.0f);
        }
        c->charging = false;
        c->tension_target_ckg = 0u;
        break;

    case DART_STATE_FEEDING:
        c->magnet_on = true;
        if (p->set_magnet != NULL) {
            p->set_magnet(p->ctx, true, P_F(DART_P_MAGNET_CURRENT));
        }
        break;

    case DART_STATE_FAULT:
        outputs_safe(c);
        c->tension_target_ckg = 0u;
        c->mission_active = false;
        c->feed_retry = 0u;
        break;

    case DART_STATE_ESTOP:
        outputs_safe(c);
        c->tension_target_ckg = 0u;
        c->mission_active = false;
        break;

    case DART_STATE_CALIB:
        outputs_safe(c);
        if (p->set_load_mos != NULL) {
            p->set_load_mos(p->ctx, true);  /* 允许转 Yaw，但无拉力 */
        }
        c->load_on = true;
        break;

    case DART_STATE_MANUAL:
        if (p->set_load_mos != NULL) {
            p->set_load_mos(p->ctx, true);
        }
        c->load_on = true;
        break;

    default:
        break;
    }
}

/* --------------------------------------------------------------- 故障处理 */
static void set_fault(dart_ctl_t *c, uint16_t bit, const char *tag)
{
    bool already = ((c->faults & bit) != 0u);

    c->faults |= bit;
    if (!(already && c->state == DART_STATE_FAULT)) {
        /* 已在 FAULT 且同一故障位重复触发时不再刷事件，避免事件队列/CAN 洪泛 */
        push_event(c, 3u, DART_EVT_FAULT_SET, tag);
    }
    if (c->state != DART_STATE_ESTOP) {
        dart_enter(c, DART_STATE_FAULT);    /* 入口即断负载 */
    } else {
        outputs_safe(c);
    }
}

/* --------------------------------------------------------------- 采样 */
static bool motor_pos_valid(const dart_ctl_t *c, uint8_t id)
{
    if (c->port->motor_get_pos == NULL) {
        return true;        /* 没有反馈通道时不算失败项 */
    }
    return c->port->motor_get_pos(c->port->ctx, id) != DART_POS_INVALID;
}

static void sample_fast(dart_ctl_t *c)
{
    const dart_port_t *p = c->port;
    int32_t pos;

    if (p->read_limits != NULL) {
        c->io_bits = p->read_limits(p->ctx);
    } else {
        c->io_bits = 0u;
    }

    if (p->motor_get_pos != NULL) {
        pos = p->motor_get_pos(p->ctx, DART_MOTOR_YAW);
        if (pos != DART_POS_INVALID) {
            c->yaw_mdeg = pos;
        }
    }

    if (p->read_tension_ckg != NULL) {
        int32_t t = p->read_tension_ckg(p->ctx);
        if (t < 0) {
            t = 0;
        }
        if (t > 65535) {
            t = 65535;
        }
        c->tension_ckg = (uint16_t)t;
    } else {
        c->tension_ckg = (uint16_t)c->tension_model_ckg;
    }
}

static void sample_slow(dart_ctl_t *c)
{
    const dart_port_t *p = c->port;
    uint8_t i;

    if (p->read_battery_mv != NULL) {
        c->battery_mv = p->read_battery_mv(p->ctx);
    }
    for (i = 0u; i < (uint8_t)DART_MOTOR_COUNT; i++) {
        if (p->motor_get_current != NULL) {
            c->cur_ca[i] = p->motor_get_current(p->ctx, i);
        }
        if (p->motor_get_temp != NULL) {
            c->temp_c[i] = (int8_t)p->motor_get_temp(p->ctx, i);
        }
    }
}

/* --------------------------------------------------------------- 安全检查 */
/* 返回 false 表示本拍已被安全逻辑接管（进 FAULT / ESTOP） */
static bool check_heartbeat(dart_ctl_t *c)
{
    if (!c->hb_seen) {
        return true;
    }
    if ((uint32_t)(c->tick_ms - c->hb_last_ms) <= P_MS(DART_P_HEARTBEAT_TIMEOUT)) {
        return true;
    }

    /* 上位机掉线：立即硬件断电。参数 604 默认 1000ms */
    c->hb_seen = false;
    c->faults |= FBIT(DART_FAULT_COMM_LOSS);
    push_event(c, 3u, DART_EVT_COMM_LOST, "HB_LOST");
    if (c->state != DART_STATE_FAULT && c->state != DART_STATE_ESTOP) {
        dart_enter(c, DART_STATE_FAULT);
    }
    outputs_safe(c);
    return false;
}

static bool check_safety(dart_ctl_t *c)
{
    uint8_t i;

    /* 急停按钮优先级最高 */
    if ((c->io_bits & DART_IO_BIT(DART_IO_ESTOP_BTN)) != 0u) {
        if (c->state != DART_STATE_ESTOP) {
            c->faults |= FBIT(DART_FAULT_ESTOP_TRIGGERED);
            push_event(c, 3u, DART_EVT_FAULT_SET, "ESTOP_BTN");
            dart_enter(c, DART_STATE_ESTOP);
        }
        return false;
    }
    if (c->state == DART_STATE_ESTOP) {
        return true;    /* 等 RECOVER */
    }

    if (c->battery_mv > 0 && c->battery_mv < P_I32(DART_P_CRITICAL_VOLTAGE_MV)) {
        set_fault(c, FBIT(DART_FAULT_LOW_VOLTAGE), "LOW_VOLTAGE");
        return false;
    }
    for (i = 0u; i < (uint8_t)DART_MOTOR_COUNT; i++) {
        if (i32_abs((int32_t)c->cur_ca[i]) > (int32_t)(P_F(DART_P_OVERCURRENT_A) * 100.0f)) {
            set_fault(c, FBIT(DART_FAULT_OVERCURRENT), "OVERCURRENT");
            return false;
        }
        if (c->temp_c[i] > (int8_t)P_F(DART_P_MAX_TEMP_C)) {
            set_fault(c, FBIT(DART_FAULT_OVERTEMP), "OVERTEMP");
            return false;
        }
    }
    if ((c->io_bits & DART_IO_BIT(DART_IO_GATE_OPEN_LS)) != 0u
        && (c->io_bits & DART_IO_BIT(DART_IO_GATE_CLOSE_LS)) != 0u) {
        set_fault(c, FBIT(DART_FAULT_LIMIT_CONFLICT), "LIMIT_CONFLICT");
        return false;
    }
    return true;
}

/* --------------------------------------------------------------- 控制辅助 */
/* 按距离解算拉力：tension = k*d + b + quad*d^2，钳位到 [tension_min, tension_max] */
static uint16_t planned_tension_ckg(uint16_t dist_cm, uint8_t target_type)
{
    float d;
    float t;
    float lo = P_F(DART_P_TENSION_MIN);
    float hi = P_F(DART_P_TENSION_MAX);

    if (dist_cm == 0u) {
        if (target_type == DART_TARGET_SENTRY_POST) {
            dist_cm = DART_DIST_SENTRY_CM;
        } else if (target_type == DART_TARGET_BASE) {
            dist_cm = DART_DIST_BASE_CM;
        } else {
            return (uint16_t)(hi * 100.0f + 0.5f);
        }
    }
    d = (float)dist_cm / 100.0f;
    t = P_F(DART_P_CALIB_K) * d + P_F(DART_P_CALIB_B) + P_F(DART_P_CALIB_QUAD) * d * d;
    t = clampf(t, lo, hi);
    return (uint16_t)(t * 100.0f + 0.5f);
}

/* 给储能电机施加电流；无拉力传感器时用 charge_rate 估算拉力 */
static void apply_tension_current(dart_ctl_t *c, float amp, uint16_t dt_ms)
{
    float lim = P_F(DART_P_M8010_MAX_CURRENT);

    amp = clampf(amp, 0.0f, lim);
    c->charging = (amp > 0.3f);
    if (c->port->motor_set_current != NULL) {
        c->port->motor_set_current(c->port->ctx, DART_MOTOR_M8010, amp);
    }
    if (c->port->read_tension_ckg == NULL && c->charging) {
        c->tension_model_ckg += P_F(DART_P_CHARGE_RATE) * 100.0f * ((float)dt_ms * 0.001f);
        if (c->tension_model_ckg > 10000.0f) {
            c->tension_model_ckg = 10000.0f;    /* 100kg 上限，纯保护 */
        }
        c->tension_ckg = (uint16_t)c->tension_model_ckg;
    }
}

static void complete_shot(dart_ctl_t *c)
{
    if (c->darts_left > 0u) {
        c->darts_left--;
    }
    c->shots++;
    c->shot_id++;
    c->last_shot_ms = c->tick_ms;
    c->cycle_ms = (uint16_t)(c->tick_ms - c->gate_open_ms);

    c->shot.shot_id     = c->shot_id;
    c->shot.distance_cm = c->target_dist_cm;
    c->shot.tension_kg  = (float)c->tension_ckg / 100.0f;
    c->shot.yaw_mdeg    = c->yaw_mdeg;
    c->shot.off_x_mm    = 0;    /* 落点需视觉补充，无视觉时上位机按 0 处理 */
    c->shot.off_y_mm    = 0;
    c->shot.hit         = 0u;
    c->shot.darts_left  = c->darts_left;
    c->shot_pending     = true;

    push_event(c, 1u, DART_EVT_SHOT, "SHOT");
}

static void feed_retry_or_fault(dart_ctl_t *c)
{
    if (c->feed_retry < P_U8(DART_P_FEED_RETRY)) {
        c->feed_retry++;
        push_event(c, 2u, DART_EVT_STATE_CHANGED, "FEED_RETRY");
        dart_enter(c, DART_STATE_FEEDING);      /* 重新走一遍供弹时序 */
    } else {
        set_fault(c, FBIT(DART_FAULT_FEED_JAM), "FEED_JAM");
    }
}

/* --------------------------------------------------------------- 状态推进 */
static void step_selfcheck(dart_ctl_t *c)
{
    uint16_t passed = 0u;
    uint16_t failed = 0u;
    uint16_t io = c->io_bits;

#define DART_SC_CHECK(idx, cond)                       \
    do {                                               \
        if (cond) {                                    \
            passed |= (uint16_t)(1u << (uint16_t)(idx)); \
        } else {                                       \
            failed |= (uint16_t)(1u << (uint16_t)(idx)); \
        }                                              \
    } while (0)

    DART_SC_CHECK(0,  c->hb_seen);                              /* 通信链路 */
    DART_SC_CHECK(1,  c->battery_mv > P_I32(DART_P_LOW_VOLTAGE_MV));
    DART_SC_CHECK(2,  motor_pos_valid(c, DART_MOTOR_M8010));    /* 储能电机 */
    DART_SC_CHECK(3,  motor_pos_valid(c, DART_MOTOR_YAW));      /* Yaw 电机 */
    DART_SC_CHECK(4,  motor_pos_valid(c, DART_MOTOR_FEED));     /* 转盘电机 */
    DART_SC_CHECK(5,  (io & (DART_IO_BIT(DART_IO_GATE_OPEN_LS)
                             | DART_IO_BIT(DART_IO_GATE_CLOSE_LS)))
                        != (DART_IO_BIT(DART_IO_GATE_OPEN_LS)
                            | DART_IO_BIT(DART_IO_GATE_CLOSE_LS)));
    DART_SC_CHECK(6,  (io & DART_IO_BIT(DART_IO_TRIGGER_ONLINE)) != 0u);
    DART_SC_CHECK(7,  c->param_ok);                             /* 参数区 CRC */
    DART_SC_CHECK(8,  (io & DART_IO_BIT(DART_IO_VISION_LINK)) != 0u);
    DART_SC_CHECK(9,  (io & DART_IO_BIT(DART_IO_ESTOP_BTN)) == 0u);
    DART_SC_CHECK(10, c->darts_left > 0u);
    DART_SC_CHECK(11, P_F(DART_P_CALIB_VERSION) > 0.0f);
#undef DART_SC_CHECK

    c->sc_passed = passed;
    c->sc_failed = failed;

    /* 全部通过且已有心跳时提前结束，否则等满 selfcheck_timeout */
    if ((failed == 0u && c->hb_seen && c->state_ms >= 300u)
        || c->state_ms >= P_MS(DART_P_SELFCHECK_TIMEOUT)) {
        c->sc_ready = true;
        push_event(c, 1u, DART_EVT_SELFCHECK, (failed == 0u) ? "SC_OK" : "SC_FAIL");
        if (failed != 0u) {
            c->faults |= FBIT(DART_FAULT_SELFCHECK_FAIL);
            dart_enter(c, DART_STATE_FAULT);
        } else {
            dart_enter(c, DART_STATE_IDLE);
        }
    }
}

static void step_arming(dart_ctl_t *c, uint16_t dt_ms)
{
    uint16_t target = c->tension_target_ckg;
    float dt_s = (float)dt_ms * 0.001f;
    float err;
    float derr;
    float amp;
    uint16_t io = c->io_bits;

    if (target == 0u) {
        target = P_CKG(DART_P_TENSION_MIN);
        c->tension_target_ckg = target;
    }

    err = ((float)target - (float)c->tension_ckg) / 100.0f;
    derr = (err - c->tension_err_prev) / dt_s;
    c->tension_err_prev = err;

    c->tension_integ += P_F(DART_P_M8010_KI) * err * dt_s;
    c->tension_integ = clampf(c->tension_integ, 0.0f, P_F(DART_P_M8010_MAX_CURRENT));

    amp = P_F(DART_P_M8010_KP) * err
        + c->tension_integ
        + clampf(P_F(DART_P_M8010_KD) * derr,
                 -P_F(DART_P_M8010_MAX_CURRENT), P_F(DART_P_M8010_MAX_CURRENT));
    apply_tension_current(c, amp, dt_ms);

    if (c->tension_ckg + DART_ARM_TOL_CKG >= target
        || (io & DART_IO_BIT(DART_IO_BOW_FULL)) != 0u) {
        if (c->sub_ms >= P_MS(DART_P_SAFETY_LOCK_DELAY)) {
            dart_enter(c, DART_STATE_READY_LOCKED);
            return;
        }
    } else {
        c->sub_ms = 0u;     /* 满弓不连续则重新计时 */
    }

    if (c->state_ms >= P_SEC_MS(DART_P_ARM_TIMEOUT)) {
        set_fault(c, FBIT(DART_FAULT_ARM_TIMEOUT), "ARM_TIMEOUT");
    }
}

static void step_ready_locked(dart_ctl_t *c, uint16_t dt_ms)
{
    float target = (float)c->tension_target_ckg;
    float err = (target - (float)c->tension_ckg) / 100.0f;
    float amp;

    c->tension_integ += P_F(DART_P_M8010_KI) * err * ((float)dt_ms * 0.001f);
    c->tension_integ = clampf(c->tension_integ, 0.0f, P_F(DART_P_M8010_MAX_CURRENT));
    amp = P_F(DART_P_M8010_KP) * err + c->tension_integ;
    apply_tension_current(c, amp, dt_ms);

    /* 掉力超过保持比：回到 ARMING 补力，避免“空放” */
    if ((float)c->tension_ckg < target * P_F(DART_P_TENSION_HOLD_RATIO)) {
        push_event(c, 2u, DART_EVT_STATE_CHANGED, "RE_ARM");
        dart_enter(c, DART_STATE_ARMING);
        return;
    }
    if (c->mission_active && (c->tick_ms - c->mission_start_ms) > P_MS(DART_P_MISSION_TIMEOUT)) {
        set_fault(c, FBIT(DART_FAULT_ARM_TIMEOUT), "MISSION_TIMEOUT");
    }
}

static void step_gate_open(dart_ctl_t *c)
{
    uint16_t io = c->io_bits;
    bool open_ls = ((io & DART_IO_BIT(DART_IO_GATE_OPEN_LS)) != 0u);
    uint32_t need = P_MS(DART_P_GATE_OPEN_TIME);

    if (!c->gate_open) {
        c->gate_open = true;
        if (c->port->set_gate != NULL) {
            c->port->set_gate(c->port->ctx, true);
        }
    }

    if (open_ls && c->mode == DART_MODE_AUTO
        && c->state_ms >= need + P_MS(DART_P_PREFIRE_DELAY)) {
        c->mission_active = false;
        dart_enter(c, DART_STATE_FIRING);
        return;
    }
    if (!open_ls && c->state_ms > need * 2u + 500u) {
        set_fault(c, FBIT(DART_FAULT_LIMIT_CONFLICT), "GATE_OPEN_LS");
    }
}

static void step_firing(dart_ctl_t *c)
{
    uint16_t io = c->io_bits;
    uint32_t rel_delay = P_MS(DART_P_RELEASE_DELAY);

    if (!c->trigger_done && c->sub_ms >= rel_delay) {
        if (c->port->trigger_pulse != NULL) {
            c->port->trigger_pulse(c->port->ctx, (uint16_t)P_MS(DART_P_TRIGGER_PULSE_MS));
        }
        c->trigger_done = true;
        c->sub_ms = 0u;     /* 撒放超时从触发时刻起算 */
        return;
    }
    if (!c->trigger_done) {
        return;
    }

    if ((io & DART_IO_BIT(DART_IO_BOW_FULL)) == 0u) {
        complete_shot(c);
        dart_enter(c, DART_STATE_GATE_CLOSE);
        return;
    }
    if (c->sub_ms >= P_MS(DART_P_RELEASE_TIMEOUT)) {
        set_fault(c, FBIT(DART_FAULT_RELEASE_FAIL), "RELEASE_FAIL");
    }
}

static void step_gate_close(dart_ctl_t *c)
{
    uint16_t io = c->io_bits;
    uint32_t need = P_MS(DART_P_GATE_CLOSE_TIME);

    if (c->gate_open) {
        c->gate_open = false;
        if (c->port->set_gate != NULL) {
            c->port->set_gate(c->port->ctx, false);
        }
    }
    if (c->state_ms >= need && (io & DART_IO_BIT(DART_IO_GATE_CLOSE_LS)) != 0u) {
        dart_enter(c, DART_STATE_COOLDOWN);
        return;
    }
    if (c->state_ms > need * 2u + 500u) {
        set_fault(c, FBIT(DART_FAULT_LIMIT_CONFLICT), "GATE_CLOSE_LS");
    }
}

static void step_cooldown(dart_ctl_t *c)
{
    uint32_t need = P_MS(DART_P_COOLDOWN_TIME);
    uint32_t force = P_MS(DART_P_COOLDOWN_AFTER_FIRE);

    if (force > need) {
        need = force;
    }
    if (c->state_ms < need) {
        return;
    }
    if (P_F(DART_P_AUTO_REARM) >= 0.5f && c->darts_left > 0u) {
        dart_enter(c, DART_STATE_FEEDING);
    } else {
        dart_enter(c, DART_STATE_IDLE);
    }
}

static void step_feeding(dart_ctl_t *c)
{
    uint16_t io = c->io_bits;
    float speed = P_F(DART_P_FEED_SPEED);
    uint32_t t0;
    uint32_t t1;
    uint32_t t2;
    uint32_t t3;

    if (speed < 5.0f) {
        speed = 5.0f;       /* 防除零，参数下限本来就是 5 */
    }
    t0 = P_MS(DART_P_MAGNET_HOLD_MS);                                   /* 磁吸吸牢 */
    t1 = t0 + P_MS(DART_P_ARM_EXTEND_MS);                               /* 机械臂伸出 */
    t2 = t1 + (uint32_t)(P_F(DART_P_FEED_ANGLE) / speed * 1000.0f);     /* 转盘步进 */
    t3 = t2 + P_MS(DART_P_ARM_RETRACT_MS);                              /* 机械臂收回 */

    if (!c->magnet_on) {
        c->magnet_on = true;
        if (c->port->set_magnet != NULL) {
            c->port->set_magnet(c->port->ctx, true, P_F(DART_P_MAGNET_CURRENT));
        }
    }

    if (c->port->set_feed_arm != NULL) {
        if (c->sub_ms >= t0 && c->sub_ms < t1) {
            c->port->set_feed_arm(c->port->ctx, 1);
        } else if (c->sub_ms >= t2 && c->sub_ms < t3) {
            c->port->set_feed_arm(c->port->ctx, -1);
        } else {
            c->port->set_feed_arm(c->port->ctx, 0);
        }
    }
    if (c->port->motor_set_current != NULL) {
        float amp = (c->sub_ms >= t1 && c->sub_ms < t2) ? DART_FEED_CURRENT_A : 0.0f;
        c->port->motor_set_current(c->port->ctx, DART_MOTOR_FEED, amp);
    }

    if (c->sub_ms >= t3) {
        if ((io & DART_IO_BIT(DART_IO_FEED_INDEX)) == 0u) {
            feed_retry_or_fault(c);
            return;
        }
        c->magnet_on = false;
        if (c->port->set_magnet != NULL) {
            c->port->set_magnet(c->port->ctx, false, 0.0f);
        }
        if (c->port->set_feed_arm != NULL) {
            c->port->set_feed_arm(c->port->ctx, 0);
        }
        c->feed_retry = 0u;
        c->cycle_ms = (uint16_t)(c->tick_ms - c->last_shot_ms);
        if (P_F(DART_P_AUTO_REARM) >= 0.5f) {
            c->tension_target_ckg = planned_tension_ckg(c->target_dist_cm, c->target_type);
            dart_enter(c, DART_STATE_ARMING);
        } else {
            dart_enter(c, DART_STATE_IDLE);
        }
        return;
    }

    if (c->state_ms >= P_MS(DART_P_FEED_TIMEOUT)) {
        feed_retry_or_fault(c);
    }
}

static void step_manual(dart_ctl_t *c, uint16_t dt_ms)
{
    float dt_s = (float)dt_ms * 0.001f;
    float err;
    float amp;

    if (c->tension_target_ckg == 0u) {
        apply_tension_current(c, 0.0f, dt_ms);
        return;
    }
    err = ((float)c->tension_target_ckg - (float)c->tension_ckg) / 100.0f;
    c->tension_integ += P_F(DART_P_M8010_KI) * err * dt_s;
    c->tension_integ = clampf(c->tension_integ, 0.0f, P_F(DART_P_M8010_MAX_CURRENT));
    amp = P_F(DART_P_M8010_KP) * err + c->tension_integ;
    apply_tension_current(c, amp, dt_ms);

    if (c->tension_ckg >= c->tension_target_ckg) {
        c->tension_integ = 0.0f;
    }
}

static void step_state(dart_ctl_t *c, uint16_t dt_ms)
{
    switch (c->state) {
    case DART_STATE_BOOT:
        if (c->state_ms >= P_MS(DART_P_PRECHARGE_MS)) {
            if (c->port->set_load_mos != NULL) {
                c->port->set_load_mos(c->port->ctx, true);
            }
            c->load_on = true;
            dart_enter(c, DART_STATE_SELF_CHECK);
        }
        break;

    case DART_STATE_SELF_CHECK:
        step_selfcheck(c);
        break;

    case DART_STATE_ARMING:
        step_arming(c, dt_ms);
        break;

    case DART_STATE_READY_LOCKED:
        step_ready_locked(c, dt_ms);
        break;

    case DART_STATE_GATE_OPEN:
        step_gate_open(c);
        break;

    case DART_STATE_FIRING:
        step_firing(c);
        break;

    case DART_STATE_GATE_CLOSE:
        step_gate_close(c);
        break;

    case DART_STATE_COOLDOWN:
        step_cooldown(c);
        break;

    case DART_STATE_FEEDING:
        step_feeding(c);
        break;

    case DART_STATE_IDLE:
        c->charging = false;    /* 零电流已在进入 IDLE 时下发，无需每拍重发 */
        break;

    case DART_STATE_MANUAL:
        step_manual(c, dt_ms);
        break;

    case DART_STATE_CALIB:
        break;

    default:    /* FAULT / ESTOP 在 tick 里已经短路 */
        break;
    }
}

/* --------------------------------------------------------------- Yaw 控制 */
static void yaw_control(dart_ctl_t *c, uint16_t dt_ms)
{
    float dt_s = (float)dt_ms * 0.001f;
    float lim = P_F(DART_P_YAW_MAX_CURRENT);
    int32_t deadband = (int32_t)(P_F(DART_P_YAW_DEADBAND) * 1000.0f);
    int32_t err_mdeg = c->yaw_target_mdeg - c->yaw_mdeg;
    float e;
    float amp;

    if (c->port->motor_set_current == NULL || c->mt_id == DART_MOTOR_YAW) {
        return;
    }
    if (err_mdeg > -deadband && err_mdeg < deadband) {
        err_mdeg = 0;       /* 死区内不微调，避免电机啸叫 */
    }
    e = (float)err_mdeg / 1000.0f;

    c->yaw_integ += P_F(DART_P_YAW_KI) * e * dt_s;
    c->yaw_integ = clampf(c->yaw_integ, -lim, lim);

    amp = P_F(DART_P_YAW_KP) * e + c->yaw_integ
        + clampf(P_F(DART_P_YAW_KD) * (e - c->yaw_err_prev) / dt_s, -lim, lim);
    c->yaw_err_prev = e;

    /* 软件限位保护：已经越过限位还往外打就直接给 0 */
    if ((amp > 0.0f && (float)c->yaw_mdeg >= P_F(DART_P_YAW_LIMIT_MAX) * 1000.0f)
        || (amp < 0.0f && (float)c->yaw_mdeg <= P_F(DART_P_YAW_LIMIT_MIN) * 1000.0f)) {
        amp = 0.0f;
        c->yaw_integ = 0.0f;
    }
    amp = clampf(amp, -lim, lim);
    c->port->motor_set_current(c->port->ctx, DART_MOTOR_YAW, amp);
}

/* --------------------------------------------------------------- 主循环入口 */
void dart_ctl_init(dart_ctl_t *c, const dart_port_t *port)
{
    if (c == NULL) {
        return;
    }
    memset(c, 0, sizeof(*c));
    c->port = port;
    c->state = DART_STATE_BOOT;
    c->prev_state = DART_STATE_BOOT;
    c->mode = DART_MODE_MANUAL;
    c->mt_id = 0xFFu;
    c->param_ok = true;
    c->target_type = DART_TARGET_SENTRY_POST;
    c->target_dist_cm = DART_DIST_SENTRY_CM;
    c->darts_left = P_U8(DART_P_TRAY_SLOTS);
    if (c->darts_left == 0u) {
        c->darts_left = 1u;
    }
    if (port != NULL) {
        if (port->set_load_mos != NULL) {
            port->set_load_mos(port->ctx, false);
        }
        if (port->set_gate != NULL) {
            port->set_gate(port->ctx, false);
        }
        if (port->set_magnet != NULL) {
            port->set_magnet(port->ctx, false, 0.0f);
        }
        if (port->set_feed_arm != NULL) {
            port->set_feed_arm(port->ctx, 0);
        }
    }
    push_event(c, 1u, DART_EVT_STATE_CHANGED, "BOOT");
}

void dart_ctl_tick(dart_ctl_t *c, uint16_t dt_ms)
{
    if (c == NULL || c->port == NULL || dt_ms == 0u) {
        return;
    }

    c->tick_ms  += dt_ms;
    c->state_ms += dt_ms;
    c->sub_ms   += dt_ms;

    sample_fast(c);
    c->sample_acc = (uint8_t)(c->sample_acc + (uint8_t)dt_ms);
    if (c->sample_acc >= 10u) {
        c->sample_acc = 0u;
        sample_slow(c);
    }

    /* 手动电机测试到期释放 */
    if (c->mt_id != 0xFFu && (int32_t)(c->tick_ms - c->mt_until) >= 0) {
        if (c->port->motor_set_current != NULL) {
            c->port->motor_set_current(c->port->ctx, c->mt_id, 0.0f);
        }
        c->mt_id = 0xFFu;
    }

    if (!check_heartbeat(c)) {
        return;
    }
    if (!check_safety(c)) {
        return;
    }
    if (c->state == DART_STATE_FAULT || c->state == DART_STATE_ESTOP) {
        /* 故障期间每拍拉低 MOS（纯 GPIO），电机零电流 100ms 刷新一次：
         * 1kHz 下反复发 CAN 零电流会把总线打满，也没必要 */
        if (c->port->set_load_mos != NULL) {
            c->port->set_load_mos(c->port->ctx, false);
        }
        c->load_on = false;
        if ((c->tick_ms % 100u) == 0u) {
            outputs_safe(c);
        }
        return;
    }

    step_state(c, dt_ms);
    if (c->state != DART_STATE_FAULT && c->state != DART_STATE_ESTOP) {
        yaw_control(c, dt_ms);
    }

    /* 无拉力传感器时按自然泄力扣减估算值 */
    if (c->port->read_tension_ckg == NULL && !c->charging && c->tension_model_ckg > 0.0f) {
        c->tension_model_ckg -= 30.0f * ((float)dt_ms * 0.001f);
        if (c->tension_model_ckg < 0.0f) {
            c->tension_model_ckg = 0.0f;
        }
        c->tension_ckg = (uint16_t)c->tension_model_ckg;
    }

    /* 遥测里要能看到输出侧状态 */
    if (c->load_on) {
        c->io_bits |= DART_IO_BIT(DART_IO_LOAD_MOS);
    } else {
        c->io_bits = (uint16_t)(c->io_bits & ~DART_IO_BIT(DART_IO_LOAD_MOS));
    }
    if (c->magnet_on) {
        c->io_bits |= DART_IO_BIT(DART_IO_MAGNET_ON);
    }
    if (c->battery_mv > 0 && c->battery_mv < P_I32(DART_P_LOW_VOLTAGE_MV)) {
        c->io_bits |= DART_IO_BIT(DART_IO_LOW_BATT_LED);
    }
}

/* --------------------------------------------------------------- 动作指令 */
static bool shot_allowed_now(const dart_ctl_t *c)
{
    if (c->shots == 0u) {
        return true;
    }
    return (uint32_t)(c->tick_ms - c->last_shot_ms) >= P_MS(DART_P_SHOT_INTERVAL);
}

int dart_ctl_action(dart_ctl_t *c, uint8_t action, uint16_t arg)
{
    if (c == NULL) {
        return DART_ACK_BAD_PARAM;
    }
    if (c->state == DART_STATE_ESTOP
        && action != DART_ACT_RECOVER && action != DART_ACT_SELF_CHECK) {
        return DART_ACK_ESTOP;
    }

    switch (action) {
    case DART_ACT_SELF_CHECK:
        if (c->state == DART_STATE_IDLE || c->state == DART_STATE_MANUAL
            || c->state == DART_STATE_COOLDOWN || c->state == DART_STATE_FAULT) {
            c->faults = 0u;             /* 自检即重新评估，清掉旧故障位 */
            c->feed_retry = 0u;
            dart_enter(c, DART_STATE_SELF_CHECK);
            return DART_ACK_OK;
        }
        return DART_ACK_BAD_STATE;

    case DART_ACT_ARM_LOCKED:
    case DART_ACT_CHARGE:
        if (c->state == DART_STATE_READY_LOCKED) {
            return DART_ACK_OK;         /* 已蓄满，幂等 */
        }
        if (c->state != DART_STATE_IDLE && c->state != DART_STATE_MANUAL
            && c->state != DART_STATE_COOLDOWN) {
            return DART_ACK_BAD_STATE;
        }
        if (c->darts_left == 0u || !shot_allowed_now(c)) {
            return DART_ACK_BAD_STATE;
        }
        if (arg != 0u) {
            c->tension_target_ckg = (uint16_t)((arg > P_CKG(DART_P_TENSION_MAX))
                                               ? P_CKG(DART_P_TENSION_MAX)
                                               : ((arg < P_CKG(DART_P_TENSION_MIN))
                                                  ? P_CKG(DART_P_TENSION_MIN) : arg));
        } else {
            c->tension_target_ckg = planned_tension_ckg(c->target_dist_cm, c->target_type);
        }
        c->mission_start_ms = c->tick_ms;
        c->mission_active = true;
        dart_enter(c, DART_STATE_ARMING);
        return DART_ACK_OK;

    case DART_ACT_GATE_OPEN:
        if (c->state != DART_STATE_READY_LOCKED && c->state != DART_STATE_MANUAL) {
            return DART_ACK_BAD_STATE;
        }
        dart_enter(c, DART_STATE_GATE_OPEN);
        return DART_ACK_OK;

    case DART_ACT_FIRE:
        if (c->state != DART_STATE_GATE_OPEN) {
            return DART_ACK_BAD_STATE;
        }
        if ((c->io_bits & DART_IO_BIT(DART_IO_GATE_OPEN_LS)) == 0u) {
            return DART_ACK_BAD_STATE;  /* 闸门未到位绝不放行 */
        }
        if (!shot_allowed_now(c)) {
            return DART_ACK_BAD_STATE;  /* 未满足最小发射间隔 */
        }
        c->mission_active = false;
        dart_enter(c, DART_STATE_FIRING);
        return DART_ACK_OK;

    case DART_ACT_GATE_CLOSE:
        if (c->state != DART_STATE_GATE_OPEN && c->state != DART_STATE_FIRING) {
            return DART_ACK_BAD_STATE;
        }
        dart_enter(c, DART_STATE_GATE_CLOSE);
        return DART_ACK_OK;

    case DART_ACT_COOLDOWN:
        if (c->state != DART_STATE_FIRING && c->state != DART_STATE_GATE_CLOSE) {
            return DART_ACK_BAD_STATE;
        }
        dart_enter(c, DART_STATE_COOLDOWN);
        return DART_ACK_OK;

    case DART_ACT_FEED:
        if (c->state != DART_STATE_IDLE && c->state != DART_STATE_COOLDOWN
            && c->state != DART_STATE_MANUAL) {
            return DART_ACK_BAD_STATE;
        }
        if (c->darts_left == 0u) {
            return DART_ACK_BAD_STATE;
        }
        c->feed_retry = 0u;
        dart_enter(c, DART_STATE_FEEDING);
        return DART_ACK_OK;

    case DART_ACT_RELEASE_TENSION:
        if (c->state == DART_STATE_GATE_OPEN || c->state == DART_STATE_FIRING) {
            return DART_ACK_BAD_STATE;
        }
        c->tension_target_ckg = 0u;
        c->tension_integ = 0.0f;
        c->mission_active = false;
        if (c->state != DART_STATE_IDLE) {
            dart_enter(c, DART_STATE_IDLE);
        }
        return DART_ACK_OK;

    case DART_ACT_HOME:
        if (c->state == DART_STATE_GATE_OPEN || c->state == DART_STATE_FIRING
            || c->state == DART_STATE_FEEDING) {
            return DART_ACK_BAD_STATE;
        }
        c->yaw_target_mdeg = (int32_t)(P_F(DART_P_YAW_ZERO_OFFSET) * 1000.0f);
        return DART_ACK_OK;

    case DART_ACT_ESTOP:
        dart_ctl_estop(c, 0u);
        return DART_ACK_OK;

    case DART_ACT_RECOVER:
        if (c->state != DART_STATE_ESTOP) {
            return DART_ACK_BAD_STATE;
        }
        if ((c->io_bits & DART_IO_BIT(DART_IO_ESTOP_BTN)) != 0u) {
            return DART_ACK_BAD_STATE;  /* 按钮还按着 */
        }
        if (c->state_ms < P_MS(DART_P_ESTOP_HOLD_MS)) {
            return DART_ACK_BAD_STATE;  /* 急停保持时间未到 */
        }
        c->faults &= (uint16_t)~(FBIT(DART_FAULT_ESTOP_TRIGGERED) | FBIT(DART_FAULT_COMM_LOSS));
        push_event(c, 1u, DART_EVT_FAULT_CLEAR, "ESTOP_CLEAR");
        dart_enter(c, DART_STATE_IDLE);
        return DART_ACK_OK;

    case DART_ACT_ABORT:
        if (c->state == DART_STATE_ESTOP) {
            return DART_ACK_ESTOP;
        }
        c->tension_target_ckg = 0u;
        c->tension_integ = 0.0f;
        c->mission_active = false;
        dart_enter(c, DART_STATE_IDLE);
        return DART_ACK_OK;

    default:
        return DART_ACK_UNSUPPORTED;
    }
}

/* --------------------------------------------------------------- 其它指令 */
int dart_ctl_set_mode(dart_ctl_t *c, uint8_t mode)
{
    if (c == NULL || mode > (uint8_t)DART_MODE_DEBUG) {
        return DART_ACK_BAD_PARAM;
    }
    if (c->state == DART_STATE_ESTOP) {
        return DART_ACK_ESTOP;
    }
    if (mode == (uint8_t)DART_MODE_MANUAL || mode == (uint8_t)DART_MODE_DEBUG) {
        if (c->state == DART_STATE_IDLE || c->state == DART_STATE_CALIB) {
            c->mode = mode;
            dart_enter(c, DART_STATE_MANUAL);
            return DART_ACK_OK;
        }
        if (c->state == DART_STATE_MANUAL) {
            c->mode = mode;
            return DART_ACK_OK;
        }
        return DART_ACK_BAD_STATE;
    }
    /* 半自动 / 全自动 */
    if (c->state == DART_STATE_IDLE || c->state == DART_STATE_MANUAL
        || c->state == DART_STATE_CALIB) {
        c->mode = mode;
        if (c->state != DART_STATE_IDLE) {
            dart_enter(c, DART_STATE_IDLE);
        }
        return DART_ACK_OK;
    }
    return DART_ACK_BAD_STATE;
}

int dart_ctl_aim(dart_ctl_t *c, int32_t yaw_mdeg, int16_t offset_mdeg)
{
    int32_t lim_lo = (int32_t)(P_F(DART_P_YAW_LIMIT_MIN) * 1000.0f);
    int32_t lim_hi = (int32_t)(P_F(DART_P_YAW_LIMIT_MAX) * 1000.0f);
    int32_t t;

    if (c == NULL) {
        return DART_ACK_BAD_PARAM;
    }
    if (c->state == DART_STATE_ESTOP) {
        return DART_ACK_ESTOP;
    }
    t = yaw_mdeg + (int32_t)offset_mdeg;
    if (t < lim_lo) {
        t = lim_lo;
    }
    if (t > lim_hi) {
        t = lim_hi;
    }
    c->yaw_target_mdeg = t;
    return DART_ACK_OK;
}

int dart_ctl_set_target(dart_ctl_t *c, uint8_t target_type, uint16_t dist_cm, int32_t yaw_mdeg)
{
    if (c == NULL || target_type > DART_TARGET_MANUAL) {
        return DART_ACK_BAD_PARAM;
    }
    if (c->state == DART_STATE_ESTOP) {
        return DART_ACK_ESTOP;
    }
    if (dist_cm == 0u) {
        if (target_type == DART_TARGET_SENTRY_POST) {
            dist_cm = DART_DIST_SENTRY_CM;
        } else if (target_type == DART_TARGET_BASE) {
            dist_cm = DART_DIST_BASE_CM;
        }
    }
    c->target_type = target_type;
    c->target_dist_cm = dist_cm;
    c->tension_target_ckg = planned_tension_ckg(dist_cm, target_type);
    return dart_ctl_aim(c, yaw_mdeg, 0);
}

int dart_ctl_set_tension(dart_ctl_t *c, float kg)
{
    float v;
    if (c == NULL) {
        return DART_ACK_BAD_PARAM;
    }
    if (c->state == DART_STATE_ESTOP) {
        return DART_ACK_ESTOP;
    }
    if (c->state != DART_STATE_IDLE && c->state != DART_STATE_MANUAL) {
        return DART_ACK_BAD_STATE;
    }
    v = clampf(kg, P_F(DART_P_TENSION_MIN), P_F(DART_P_TENSION_MAX));
    c->tension_target_ckg = (uint16_t)(v * 100.0f + 0.5f);
    c->tension_integ = 0.0f;
    if (c->state != DART_STATE_MANUAL) {
        dart_enter(c, DART_STATE_MANUAL);
    }
    return DART_ACK_OK;
}

int dart_ctl_motor_test(dart_ctl_t *c, uint8_t motor_id, float amp, uint16_t dur_ms)
{
    if (c == NULL || motor_id >= (uint8_t)DART_MOTOR_COUNT || dur_ms == 0u) {
        return DART_ACK_BAD_PARAM;
    }
    if (c->state == DART_STATE_ESTOP) {
        return DART_ACK_ESTOP;
    }
    if (c->mode != DART_MODE_MANUAL && c->mode != DART_MODE_DEBUG) {
        return DART_ACK_BAD_STATE;      /* 只允许手动/调试模式点动 */
    }
    if (c->state != DART_STATE_IDLE && c->state != DART_STATE_MANUAL
        && c->state != DART_STATE_CALIB) {
        return DART_ACK_BAD_STATE;
    }
    if (c->port->motor_set_current == NULL) {
        return DART_ACK_UNSUPPORTED;
    }
    c->port->motor_set_current(c->port->ctx, motor_id, amp);
    c->mt_id = motor_id;
    c->mt_until = c->tick_ms + dur_ms;
    return DART_ACK_OK;
}

void dart_ctl_on_heartbeat(dart_ctl_t *c, uint32_t host_ms)
{
    (void)host_ms;      /* 上位机时间戳只用于 PONG 回显，这里只关心到达时刻 */
    if (c == NULL) {
        return;
    }
    if (!c->hb_seen) {
        push_event(c, 1u, DART_EVT_COMM_OK, "HB_OK");
        /* 心跳恢复但仍在心跳超时故障里，允许 CLEAR_FAULT 恢复到 IDLE */
    }
    c->hb_seen = true;
    c->hb_last_ms = c->tick_ms;
}

void dart_ctl_on_frame(dart_ctl_t *c)
{
    if (c == NULL) {
        return;
    }
    c->hb_seen = true;
    c->hb_last_ms = c->tick_ms;
}

void dart_ctl_estop(dart_ctl_t *c, uint8_t reason)
{
    (void)reason;
    if (c == NULL) {
        return;
    }
    c->faults |= FBIT(DART_FAULT_ESTOP_TRIGGERED);
    outputs_safe(c);
    dart_enter(c, DART_STATE_ESTOP);
    push_event(c, 3u, DART_EVT_FAULT_SET, "ESTOP");
}

int dart_ctl_clear_fault(dart_ctl_t *c)
{
    if (c == NULL) {
        return DART_ACK_BAD_PARAM;
    }
    if (c->state != DART_STATE_FAULT) {
        return DART_ACK_BAD_STATE;
    }
    if ((c->io_bits & DART_IO_BIT(DART_IO_ESTOP_BTN)) != 0u) {
        return DART_ACK_BAD_STATE;      /* 急停还按着，先松开 */
    }
    c->faults = 0u;
    c->feed_retry = 0u;
    c->tension_target_ckg = 0u;
    c->tension_integ = 0.0f;
    c->mission_active = false;
    if (c->port->set_load_mos != NULL) {
        c->port->set_load_mos(c->port->ctx, true);
    }
    c->load_on = true;
    push_event(c, 1u, DART_EVT_FAULT_CLEAR, "CLEAR_FAULT");
    dart_enter(c, DART_STATE_IDLE);
    return DART_ACK_OK;
}

void dart_ctl_calib_begin(dart_ctl_t *c)
{
    if (c == NULL) {
        return;
    }
    if (c->state == DART_STATE_IDLE || c->state == DART_STATE_MANUAL) {
        dart_enter(c, DART_STATE_CALIB);
    }
}

void dart_ctl_calib_end(dart_ctl_t *c)
{
    if (c == NULL) {
        return;
    }
    if (c->state == DART_STATE_CALIB) {
        dart_enter(c, DART_STATE_IDLE);
    }
}

void dart_ctl_set_param_ok(dart_ctl_t *c, bool ok)
{
    if (c != NULL) {
        c->param_ok = ok;
    }
}

void dart_ctl_set_attitude(dart_ctl_t *c, int16_t roll_mdeg, int16_t pitch_mdeg)
{
    if (c == NULL) {
        return;
    }
    c->roll_mdeg = roll_mdeg;
    c->pitch_mdeg = pitch_mdeg;
}

/* --------------------------------------------------------------- 遥测快照 */
void dart_ctl_fill_telemetry(const dart_ctl_t *c, dart_telemetry_t *t)
{
    if (c == NULL || t == NULL) {
        return;
    }
    dart_telemetry_clear(t);
    t->tick_ms            = c->tick_ms;
    t->state              = c->state;
    t->mode               = c->mode;
    t->faults             = c->faults;
    t->yaw_mdeg           = c->yaw_mdeg;
    t->yaw_target_mdeg    = c->yaw_target_mdeg;
    t->roll_mdeg          = c->roll_mdeg;
    t->pitch_mdeg         = c->pitch_mdeg;
    t->tension_ckg        = c->tension_ckg;
    t->tension_target_ckg = c->tension_target_ckg;
    t->m8010_cur_ca       = c->cur_ca[DART_MOTOR_M8010];
    t->yaw_cur_ca         = c->cur_ca[DART_MOTOR_YAW];
    t->feed_cur_ca        = c->cur_ca[DART_MOTOR_FEED];
    t->m8010_temp         = c->temp_c[DART_MOTOR_M8010];
    t->yaw_temp           = c->temp_c[DART_MOTOR_YAW];
    t->feed_temp          = c->temp_c[DART_MOTOR_FEED];
    t->resv0              = 0u;
    t->darts_left         = c->darts_left;
    t->shots              = c->shots;
    t->battery_mv         = (uint16_t)((c->battery_mv < 0) ? 0 : c->battery_mv);
    t->io_bits            = c->io_bits;
    t->shot_id            = c->shot_id;
    t->cycle_ms           = c->cycle_ms;
}

bool dart_ctl_take_shot(dart_ctl_t *c, dart_shot_report_t *out)
{
    if (c == NULL || out == NULL || !c->shot_pending) {
        return false;
    }
    *out = c->shot;
    c->shot_pending = false;
    return true;
}

bool dart_ctl_take_selfcheck(dart_ctl_t *c, uint16_t *passed, uint16_t *failed)
{
    if (c == NULL || !c->sc_ready) {
        return false;
    }
    if (passed != NULL) {
        *passed = c->sc_passed;
    }
    if (failed != NULL) {
        *failed = c->sc_failed;
    }
    c->sc_ready = false;
    return true;
}
