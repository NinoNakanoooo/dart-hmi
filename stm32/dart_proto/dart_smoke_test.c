/**
 * @file    dart_smoke_test.c
 * @brief   PC 端冒烟测试（不参与 MCU 编译）
 *
 * 用假 port 跑完整链路：上电自检 -> 蓄力 -> 开闸 -> 发射 -> 冷却 -> 换弹，
 * 并通过“回环解帧”验证帧格式、CRC、遥测 44 字节、ACK 结果码、心跳超时断电、
 * 参数 Flash 存取、GET_ALL_PARAMS 节流、半包/粘包/噪声/坏 CRC 的恢复能力。
 *
 * Windows 编译运行（三选一，任选本机已装的编译器）：
 *   clang:  clang -std=c99 -Wall -Wextra -o dart_smoke.exe dart_protocol.c
 *               dart_params.c dart_state.c dart_port_stm32f4_example.c dart_smoke_test.c
 *   MSVC:   cl /std:c11 /W4 /utf-8 /Fe:dart_smoke.exe dart_protocol.c dart_params.c
 *               dart_state.c dart_port_stm32f4_example.c dart_smoke_test.c
 *           （需在 “x64 Native Tools Command Prompt for VS” 里执行）
 *   gcc:    gcc -std=c99 -Wall -Wextra -o dart_smoke dart_protocol.c dart_params.c
 *               dart_state.c dart_port_stm32f4_example.c dart_smoke_test.c
 *   然后运行：.\dart_smoke.exe
 */
#include <stdio.h>
#include <string.h>

#include "dart_port.h"
#include "dart_protocol.h"
#include "dart_params.h"
#include "dart_state.h"

#define TELE_FRAME_BYTES   (DART_TELEMETRY_SIZE + DART_HEADER_LEN + DART_CRC_LEN)   /* 51 */
#define BOW_FULL_KG        28.5f    /* 假机构：满弓机械阈值 */
#define TEST_TARGET_DIST   1600u    /* 前哨站 16m */

typedef struct {
    /* 机械模型 */
    uint32_t now_ms;
    uint32_t tension_ms;
    bool     gate_open_cmd;
    bool     released;
    float    tension_kg;
    float    m8010_amp;
    float    yaw_amp;
    int32_t  yaw_mdeg;
    uint32_t pos_ms;
    uint32_t feed_started_ms;
    bool     feed_started;
    bool     load_on;
    bool     magnet_on;
    bool     trigger_on;
    uint32_t trigger_off_ms;
    bool     pending_release;
    uint32_t release_at_ms;
    /* Flash 模型 */
    bool     flash_valid;
    uint8_t  flash[512];
} fake_t;

typedef struct {
    uint32_t frames;
    uint32_t bytes;
    uint32_t crc_bad;
    uint32_t tele_frames;
    uint32_t tele_bad_size;
    uint32_t ack_count;
    uint8_t  last_ack_code;
    uint8_t  last_ack_cmd;
    uint32_t param_values;
    uint32_t list_end;
    uint32_t pong;
    uint32_t selfchecks;
    uint16_t sc_passed;
    uint16_t sc_failed;
    uint32_t shot_reports;
    uint8_t  state;
    uint16_t faults;
    uint16_t io;
    uint16_t tension_ckg;
    uint8_t  darts_left;
    uint8_t  shots;
    uint32_t last_tick_ms;
} obs_t;

static fake_t g_fake;
static obs_t  g_obs;
static uint32_t g_fail;
static uint8_t  g_host_seq;

/* --------------------------------------------------------------- 断言输出 */
static void check(int cond, const char *msg)
{
    if (!cond) {
        printf("  [FAIL] %s\n", msg);
        g_fail++;
    }
}

static void print_state(void)
{
    printf("  t=%5ums state=%-12s fault=0x%04X tension=%u.%02ukg darts=%u shots=%u io=0x%04X\n",
           (unsigned)g_obs.last_tick_ms, dart_state_name(g_obs.state),
           (unsigned)g_obs.faults, (unsigned)(g_obs.tension_ckg / 100u),
           (unsigned)(g_obs.tension_ckg % 100u), (unsigned)g_obs.darts_left,
           (unsigned)g_obs.shots, (unsigned)g_obs.io);
}

/* --------------------------------------------------------------- 假执行器 */
static void fake_set_load_mos(void *ctx, bool on)
{
    (void)ctx;
    g_fake.load_on = on;
}

static void fake_set_gate(void *ctx, bool open)
{
    (void)ctx;
    g_fake.gate_open_cmd = open;
}

static void fake_set_magnet(void *ctx, bool on, float amp)
{
    (void)ctx;
    (void)amp;
    g_fake.magnet_on = on;
}

static void fake_set_feed_arm(void *ctx, int8_t dir)
{
    (void)ctx;
    (void)dir;
}

static void fake_set_fan(void *ctx, bool on)
{
    (void)ctx;
    (void)on;
}

static void fake_trigger_pulse(void *ctx, uint16_t ms)
{
    (void)ctx;
    g_fake.trigger_on = true;
    g_fake.trigger_off_ms = g_fake.now_ms + ms;
    /* 真实机构撒放有几十 ms 行程，这里延后 80ms 再断开弓弦，便于观测 FIRING */
    g_fake.pending_release = true;
    g_fake.release_at_ms = g_fake.now_ms + 80u;
}

static void fake_motor_set_current(void *ctx, uint8_t id, float amp)
{
    (void)ctx;
    switch (id) {
    case DART_MOTOR_M8010:
        g_fake.m8010_amp = amp;
        break;
    case DART_MOTOR_YAW:
        g_fake.yaw_amp = amp;
        break;
    case DART_MOTOR_FEED:
        if (amp > 0.5f && !g_fake.feed_started) {
            g_fake.feed_started = true;
            g_fake.feed_started_ms = g_fake.now_ms;
        }
        break;
    default:
        break;
    }
}

/* 简易机构模型：给电流就收弦，撒放后快速泄力 */
static int32_t fake_read_tension(void *ctx)
{
    uint32_t dt = g_fake.now_ms - g_fake.tension_ms;
    float dts = (float)dt * 0.001f;
    float rate = dart_param_get(DART_P_CHARGE_RATE);

    (void)ctx;
    g_fake.tension_ms = g_fake.now_ms;
    if (g_fake.released) {
        g_fake.tension_kg -= 300.0f * dts;
    } else if (g_fake.m8010_amp > 0.3f) {
        g_fake.tension_kg += rate * dts;
    } else if (g_fake.tension_kg < BOW_FULL_KG) {
        g_fake.tension_kg -= 30.0f * dts;   /* 未满弓时回弹；满弓后被锁扣咬住不回落 */
    }
    if (g_fake.tension_kg < 0.0f) {
        g_fake.tension_kg = 0.0f;
    }
    if (g_fake.tension_kg > 60.0f) {
        g_fake.tension_kg = 60.0f;
    }
    return (int32_t)(g_fake.tension_kg * 100.0f);
}

static int32_t fake_motor_get_pos(void *ctx, uint8_t id)
{
    uint32_t dt = g_fake.now_ms - g_fake.pos_ms;
    (void)ctx;
    g_fake.pos_ms = g_fake.now_ms;
    if (id == DART_MOTOR_YAW) {
        g_fake.yaw_mdeg += (int32_t)(g_fake.yaw_amp * 3000.0f * (float)dt * 0.001f);
        if (g_fake.yaw_mdeg > 40000) {
            g_fake.yaw_mdeg = 40000;
        }
        if (g_fake.yaw_mdeg < -40000) {
            g_fake.yaw_mdeg = -40000;
        }
        return g_fake.yaw_mdeg;
    }
    return 0;   /* M8010 / FEED 有编码器反馈 */
}

static uint16_t fake_read_limits(void *ctx)
{
    uint16_t io = 0u;
    (void)ctx;

    if (g_fake.gate_open_cmd) {
        io |= DART_IO_BIT(DART_IO_GATE_OPEN_LS);
    } else {
        io |= DART_IO_BIT(DART_IO_GATE_CLOSE_LS);
    }
    if (!g_fake.released && g_fake.tension_kg >= BOW_FULL_KG) {
        io |= DART_IO_BIT(DART_IO_BOW_FULL);
    }
    if (!g_fake.released && g_fake.tension_kg >= BOW_FULL_KG - 1.0f) {
        io |= DART_IO_BIT(DART_IO_RELEASE_READY);
    }
    if (g_fake.feed_started
        && (uint32_t)(g_fake.now_ms - g_fake.feed_started_ms) > 300u) {
        io |= DART_IO_BIT(DART_IO_FEED_INDEX);
    }
    if (g_fake.feed_started) {
        io |= DART_IO_BIT(DART_IO_ARM_IN);
    }
    io |= DART_IO_BIT(DART_IO_TRIGGER_ONLINE);
    io |= DART_IO_BIT(DART_IO_VISION_LINK);
    /* 急停按钮常开，未按下 */
    return io;
}

static int32_t fake_read_battery(void *ctx)
{
    (void)ctx;
    return 24000;   /* 24.0V，6S 满电 */
}

static int16_t fake_motor_temp(void *ctx, uint8_t id)
{
    (void)ctx;
    return (int16_t)(30 + (int16_t)id * 2);
}

static int16_t fake_motor_current(void *ctx, uint8_t id)
{
    (void)ctx;
    if (id == DART_MOTOR_M8010) {
        return (int16_t)(g_fake.m8010_amp * 100.0f);
    }
    if (id == DART_MOTOR_YAW) {
        return (int16_t)(g_fake.yaw_amp * 100.0f);
    }
    return 0;
}

static bool fake_flash_read(void *ctx, uint32_t off, void *buf, uint32_t len)
{
    (void)ctx;
    if (!g_fake.flash_valid || off + len > (uint32_t)sizeof(g_fake.flash)) {
        return false;
    }
    memcpy(buf, &g_fake.flash[off], len);
    return true;
}

static bool fake_flash_write(void *ctx, uint32_t off, const void *buf, uint32_t len)
{
    (void)ctx;
    if (off + len > (uint32_t)sizeof(g_fake.flash)) {
        return false;
    }
    memcpy(&g_fake.flash[off], buf, len);
    g_fake.flash_valid = true;
    return true;
}

/* --------------------------------------------------------------- 帧观察者 */
static void observe_frame(const uint8_t *d, uint16_t len)
{
    uint8_t plen = d[2];
    const uint8_t *pl = &d[DART_HEADER_LEN];

    if (len != (uint16_t)(plen + DART_HEADER_LEN + DART_CRC_LEN)) {
        g_obs.crc_bad++;
        return;
    }
    if (dart_crc16(&d[2], (uint16_t)(3u + plen)) != dart_get_u16(&d[DART_HEADER_LEN + plen])) {
        printf("  [FAIL] bad crc on cmd 0x%02X\n", d[3]);
        g_obs.crc_bad++;
        return;
    }

    switch (d[3]) {
    case DART_CMD_TELEMETRY:
        if (plen != DART_TELEMETRY_SIZE) {
            g_obs.tele_bad_size++;
            break;
        }
        {
            dart_telemetry_t tm;
            dart_telemetry_unpack(&tm, pl);
            g_obs.tele_frames++;
            g_obs.last_tick_ms = tm.tick_ms;
            if (tm.state != g_obs.state) {
                g_obs.state = tm.state;
                g_obs.tension_ckg = tm.tension_ckg;
                g_obs.darts_left = tm.darts_left;
                g_obs.shots = tm.shots;
                g_obs.faults = tm.faults;
                g_obs.io = tm.io_bits;
                print_state();
            }
            g_obs.state = tm.state;
            g_obs.faults = tm.faults;
            g_obs.io = tm.io_bits;
            g_obs.tension_ckg = tm.tension_ckg;
            g_obs.darts_left = tm.darts_left;
            g_obs.shots = tm.shots;
        }
        break;
    case DART_CMD_ACK:
        if (plen >= 5u) {
            g_obs.ack_count++;
            g_obs.last_ack_cmd = pl[0];
            g_obs.last_ack_code = pl[2];
        }
        break;
    case DART_CMD_PARAM_VALUE:
        g_obs.param_values++;
        break;
    case DART_CMD_PARAM_LIST_END:
        g_obs.list_end++;
        break;
    case DART_CMD_PONG:
        g_obs.pong++;
        break;
    case DART_CMD_SELFCHECK:
        if (plen >= 4u) {
            g_obs.selfchecks++;
            g_obs.sc_passed = dart_get_u16(&pl[0]);
            g_obs.sc_failed = dart_get_u16(&pl[2]);
        }
        break;
    case DART_CMD_SHOT_REPORT:
        if (plen == DART_SHOT_REPORT_SIZE) {
            int tckg = (int)(dart_get_f32(&pl[4]) * 100.0f);
            g_obs.shot_reports++;
            printf("  shot_report: id=%u dist=%ucm tension=%d.%02dkg yaw=%dmdeg hit=%u left=%u\n",
                   (unsigned)dart_get_u16(&pl[0]), (unsigned)dart_get_u16(&pl[2]),
                   tckg / 100, tckg % 100,
                   (int)dart_get_i32(&pl[8]), (unsigned)pl[16], (unsigned)pl[17]);
        }
        break;
    default:
        break;
    }
}

static bool fake_write(void *ctx, const uint8_t *data, uint16_t len)
{
    (void)ctx;
    g_obs.frames++;
    g_obs.bytes += len;
    if (len >= DART_HEADER_LEN + DART_CRC_LEN && data[0] == DART_SOF0 && data[1] == DART_SOF1) {
        observe_frame(data, len);
    } else {
        g_obs.crc_bad++;
    }
    return true;
}

/* --------------------------------------------------------------- 上位机侧 */
static void host_send(uint8_t cmd, const void *payload, uint8_t len)
{
    uint8_t buf[DART_MAX_FRAME];
    uint16_t n = dart_proto_build(buf, (uint16_t)sizeof(buf), cmd, g_host_seq++, payload, len);
    if (n == 0u) {
        printf("  [FAIL] build frame 0x%02X\n", cmd);
        g_fail++;
        return;
    }
    dart_app_on_rx(buf, n);
}

static void host_heartbeat(void)
{
    uint8_t pl[4];
    dart_put_u32(pl, g_fake.now_ms);
    host_send(DART_CMD_HEARTBEAT, pl, (uint8_t)sizeof(pl));
}

static void host_action(uint8_t action, uint16_t arg)
{
    uint8_t pl[3];
    pl[0] = action;
    dart_put_u16(&pl[1], arg);
    host_send(DART_CMD_ACTION, pl, (uint8_t)sizeof(pl));
}

/* 推进 ms 毫秒；hb = 是否每 100ms 发心跳 */
static void run_ms(uint32_t ms, int hb)
{
    uint32_t i;
    for (i = 0u; i < ms; i++) {
        g_fake.now_ms++;
        if (g_fake.trigger_on && (int32_t)(g_fake.now_ms - g_fake.trigger_off_ms) >= 0) {
            g_fake.trigger_on = false;
        }
        if (g_fake.pending_release && (int32_t)(g_fake.now_ms - g_fake.release_at_ms) >= 0) {
            g_fake.pending_release = false;
            g_fake.released = true;     /* 弓弦脱离，满弓信号清零 */
        }
        if (hb && (g_fake.now_ms % 100u) == 0u) {
            host_heartbeat();
        }
        dart_app_loop();
    }
}

static void wait_state(uint8_t state, uint32_t max_ms, int hb)
{
    uint32_t t = 0u;
    while (g_obs.state != state && t < max_ms) {
        run_ms(1u, hb);
        t++;
    }
}

/* --------------------------------------------------------------- 端口实例 */
static const dart_port_t g_port = {
    NULL,               /* ctx */
    fake_write,
    NULL,               /* now_ms：状态机用自己的 tick 计数，这里不需要 */
    fake_set_load_mos,
    fake_set_gate,
    fake_set_magnet,
    fake_set_fan,
    fake_set_feed_arm,
    fake_motor_set_current,
    fake_motor_get_pos,
    fake_read_limits,
    fake_read_battery,
    fake_motor_temp,
    fake_motor_current,
    fake_read_tension,
    fake_trigger_pulse,
    fake_flash_read,
    fake_flash_write
};

/* ------------------------------------------------------------------- main */
int main(void)
{
    uint8_t pl[16];

    memset(&g_fake, 0, sizeof(g_fake));
    memset(&g_obs, 0, sizeof(g_obs));
    g_fake.tension_ms = 0u;
    g_fake.pos_ms = 0u;

    printf("=== dart_proto smoke test ===\n");
    printf("sizeof(dart_telemetry_t) = %u (expect 44)\n", (unsigned)sizeof(dart_telemetry_t));
    printf("DART_PARAM_BLOB_SIZE     = %u\n", (unsigned)DART_PARAM_BLOB_SIZE);
    check(sizeof(dart_telemetry_t) == 44u, "telemetry struct must be 44 bytes");
    check(DART_SHOT_REPORT_SIZE == 18u, "shot report must be 18 bytes");
    check(dart_param_index(100) == 0, "param id 100 -> index 0");
    check(dart_param_index(902) == 71, "param id 902 -> index 71");
    check(dart_param_index(999) == -1, "unknown param id");

    /* CRC16/CCITT-FALSE 标准校验值："123456789" -> 0x29B1 */
    check(dart_crc16((const uint8_t *)"123456789", 9u) == 0x29B1u, "crc16 ccitt-false vector");

    /* 与 protocol.py 逐字节对齐：HEARTBEAT(0x01) seq=0 payload=0x11223344
     * 期望字节由 Python Frame(...).to_bytes() 生成 */
    {
        static const uint8_t expect[11] = {
            0xAAu, 0x55u, 0x04u, 0x01u, 0x00u, 0x44u, 0x33u, 0x22u, 0x11u,
            0xA4u, 0x2Fu
        };
        uint8_t buf[16];
        uint16_t n;
        dart_put_u32(&pl[0], 0x11223344u);
        n = dart_proto_build(buf, (uint16_t)sizeof(buf), DART_CMD_HEARTBEAT, 0u, pl, 4u);
        check(n == (uint16_t)sizeof(expect) && memcmp(buf, expect, n) == 0,
              "frame bytes identical to protocol.py");
    }

    printf("\n[1] power on + self check\n");
    dart_app_init_with(&g_port);
    run_ms(5u, 1);
    wait_state(DART_STATE_SELF_CHECK, 1000u, 1);
    check(g_obs.state == DART_STATE_SELF_CHECK, "enter SELF_CHECK after precharge");
    wait_state(DART_STATE_IDLE, 5000u, 1);
    check(g_obs.state == DART_STATE_IDLE, "enter IDLE after self check");
    check(g_obs.selfchecks == 1u, "one SELFCHECK frame");
    check(g_obs.sc_failed == 0u, "selfcheck all pass");
    check(g_obs.sc_passed == 0x0FFFu, "12 selfcheck items passed");

    printf("\n[2] mode AUTO + target 16m, then arm\n");
    pl[0] = (uint8_t)DART_MODE_AUTO;
    host_send(DART_CMD_SET_MODE, pl, 1u);
    run_ms(30u, 1);
    check(g_obs.last_ack_code == DART_ACK_OK, "SET_MODE ack ok");

    pl[0] = (uint8_t)DART_TARGET_SENTRY_POST;
    dart_put_u16(&pl[1], TEST_TARGET_DIST);
    dart_put_i32(&pl[3], 5000);         /* +5°  */
    host_send(DART_CMD_SET_TARGET, pl, 7u);
    run_ms(30u, 1);
    check(g_obs.last_ack_code == DART_ACK_OK, "SET_TARGET ack ok");

    host_action(DART_ACT_ARM_LOCKED, 0u);
    run_ms(30u, 1);
    check(g_obs.last_ack_code == DART_ACK_OK, "ARM ack ok");
    wait_state(DART_STATE_READY_LOCKED, 6000u, 1);
    check(g_obs.state == DART_STATE_READY_LOCKED, "enter READY_LOCKED");
    check(g_obs.tension_ckg >= 2800u, "tension reached full draw");
    printf("  tension at full draw = %u ckg\n", (unsigned)g_obs.tension_ckg);

    printf("\n[3] gate open -> auto fire -> close -> cooldown -> feed\n");
    host_action(DART_ACT_GATE_OPEN, 0u);
    run_ms(30u, 1);
    check(g_obs.last_ack_code == DART_ACK_OK, "GATE_OPEN ack ok");
    wait_state(DART_STATE_FIRING, 3000u, 1);
    check(g_obs.state == DART_STATE_FIRING, "enter FIRING (auto mode)");
    wait_state(DART_STATE_COOLDOWN, 4000u, 1);
    check(g_obs.shots == 1u, "shot counted after FIRING");
    wait_state(DART_STATE_FEEDING, 3000u, 1);
    check(g_obs.state == DART_STATE_FEEDING, "enter FEEDING");
    wait_state(DART_STATE_ARMING, 5000u, 1);
    check(g_obs.state == DART_STATE_ARMING, "enter ARMING after feed (auto rearm)");
    check(g_obs.shots == 1u, "exactly one shot");
    check(g_obs.darts_left == 3u, "darts_left 4 -> 3");
    check(g_obs.shot_reports == 1u, "one SHOT_REPORT frame");

    printf("\n[4] illegal action must be rejected with code 3\n");
    host_action(DART_ACT_GATE_OPEN, 0u);     /* ARMING 状态不允许开闸 */
    run_ms(10u, 1);
    check(g_obs.last_ack_code == DART_ACK_BAD_STATE, "GATE_OPEN in ARMING -> ack 3");

    printf("\n[5] estop / recover\n");
    host_send(DART_CMD_ESTOP, NULL, 0u);
    run_ms(30u, 1);
    check(g_obs.state == DART_STATE_ESTOP, "enter ESTOP");
    check((g_obs.io & DART_IO_BIT(DART_IO_LOAD_MOS)) == 0u, "load MOS off in ESTOP");
    host_action(DART_ACT_FIRE, 0u);
    run_ms(5u, 1);
    check(g_obs.last_ack_code == DART_ACK_ESTOP, "action in ESTOP -> ack 4");
    host_action(DART_ACT_RECOVER, 0u);       /* 保持时间未到 */
    run_ms(5u, 1);
    check(g_obs.last_ack_code == DART_ACK_BAD_STATE, "early RECOVER -> ack 3");
    run_ms(600u, 1);
    host_action(DART_ACT_RECOVER, 0u);
    run_ms(40u, 1);
    check(g_obs.state == DART_STATE_IDLE, "RECOVER -> IDLE");

    printf("\n[6] heartbeat timeout -> hardware power off\n");
    run_ms(1500u, 0);                        /* 1.5s 不发心跳 */
    check(g_obs.state == DART_STATE_FAULT, "hb timeout -> FAULT");
    check((g_obs.faults & (1u << DART_FAULT_COMM_LOSS)) != 0u, "comm loss fault bit");
    check((g_obs.io & DART_IO_BIT(DART_IO_LOAD_MOS)) == 0u, "load MOS off on hb timeout");

    host_heartbeat();
    run_ms(40u, 1);
    check(g_obs.state == DART_STATE_FAULT, "still FAULT until CLEAR_FAULT");
    host_send(DART_CMD_CLEAR_FAULT, NULL, 0u);
    run_ms(60u, 1);
    check(g_obs.state == DART_STATE_IDLE, "CLEAR_FAULT -> IDLE");

    printf("\n[7] param set / save / reload\n");
    dart_put_u16(&pl[0], DART_P_YAW_KP);
    dart_put_f32(&pl[2], 5.0f);
    host_send(DART_CMD_SET_PARAM, pl, 6u);
    run_ms(10u, 1);
    check(g_obs.last_ack_code == DART_ACK_OK, "SET_PARAM ack ok");
    check(dart_param_get(DART_P_YAW_KP) > 4.99f, "param applied");
    host_send(DART_CMD_SAVE_PARAMS, NULL, 0u);
    run_ms(10u, 1);
    check(g_obs.last_ack_code == DART_ACK_OK, "SAVE_PARAMS ack ok");
    check(g_fake.flash_valid, "flash written");

    dart_app_init_with(&g_port);             /* 重新上电：应从 Flash 恢复 5.0 */
    run_ms(2u, 1);
    check(dart_param_get(DART_P_YAW_KP) > 4.99f, "param restored from flash");
    host_send(DART_CMD_LOAD_DEFAULT_PARAMS, NULL, 0u);
    run_ms(10u, 1);
    check(dart_param_get(DART_P_YAW_KP) < 2.7f, "LOAD_DEFAULT restored 2.6");

    printf("\n[8] GET_ALL_PARAMS pacing\n");
    g_obs.param_values = 0u;
    g_obs.list_end = 0u;
    host_send(DART_CMD_GET_ALL_PARAMS, NULL, 0u);
    run_ms(200u, 1);
    check(g_obs.param_values == DART_PARAM_COUNT, "72 PARAM_VALUE frames");
    check(g_obs.list_end == 1u, "one PARAM_LIST_END");

    printf("\n[9] parser: noise / split / sticky / bad crc\n");
    {
        uint8_t junk[5] = {0x00u, 0xFFu, 0xAAu, 0x11u, 0x55u};
        uint8_t buf[DART_MAX_FRAME];
        uint8_t p2[8];
        uint16_t n;
        uint32_t pong_before = g_obs.pong;

        dart_app_on_rx(junk, (uint16_t)sizeof(junk));

        dart_put_u32(p2, 0x11223344u);
        n = dart_proto_build(buf, (uint16_t)sizeof(buf), DART_CMD_PING, 0u, p2, 4u);
        dart_app_on_rx(buf, 3u);                 /* 半包 */
        dart_app_on_rx(&buf[3], (uint16_t)(n - 3u));   /* 补完 */
        run_ms(2u, 1);
        check(g_obs.pong == pong_before + 1u, "split frame reassembled");

        /* 粘包：一次喂两帧 */
        n = dart_proto_build(buf, (uint16_t)sizeof(buf), DART_CMD_PING, 1u, p2, 4u);
        {
            uint8_t two[DART_MAX_FRAME * 2u];
            uint16_t n2 = dart_proto_build(&two[n], (uint16_t)(sizeof(two) - n),
                                           DART_CMD_PING, 2u, p2, 4u);
            memcpy(two, buf, n);
            dart_app_on_rx(two, (uint16_t)(n + n2));
        }
        run_ms(2u, 1);
        check(g_obs.pong == pong_before + 3u, "sticky frames both parsed");

        /* 坏 CRC 不应产生 PONG，且后续帧仍能解析 */
        n = dart_proto_build(buf, (uint16_t)sizeof(buf), DART_CMD_PING, 3u, p2, 4u);
        buf[n - 1u] ^= 0xFFu;
        dart_app_on_rx(buf, n);
        run_ms(2u, 1);
        check(g_obs.pong == pong_before + 3u, "bad crc frame dropped");
        n = dart_proto_build(buf, (uint16_t)sizeof(buf), DART_CMD_PING, 4u, p2, 4u);
        dart_app_on_rx(buf, n);
        run_ms(2u, 1);
        check(g_obs.pong == pong_before + 4u, "resync after bad crc");
    }

    printf("\n[10] version / telemetry sizes\n");
    check(g_obs.tele_bad_size == 0u, "every telemetry payload is 44 bytes");
    check(g_obs.crc_bad == 0u, "no corrupted tx frames");
    printf("  telemetry frames=%u, each %u bytes (payload 44 + 7)\n",
           (unsigned)g_obs.tele_frames, (unsigned)TELE_FRAME_BYTES);
    printf("  total tx frames=%u, bytes=%u\n", (unsigned)g_obs.frames, (unsigned)g_obs.bytes);
    check(g_obs.tele_frames > 100u, "telemetry keeps streaming");

    printf("\n=== %s: failures=%u ===\n", (g_fail == 0u) ? "PASS" : "FAIL", (unsigned)g_fail);
    return (g_fail == 0u) ? 0 : 1;
}
