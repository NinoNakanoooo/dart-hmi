/**
 * @file    dart_params.c
 * @brief   参数表与 Flash 存取实现
 *
 * 三张表严格同序，第 i 行对应 dart_param_ids[i]，改表时三张表必须同时改。
 * 数值全部来自 dart_hmi/core/params.py，可用 tools 里的对照脚本复核。
 */
#include "dart_params.h"
#include "dart_protocol.h"

#include <string.h>

float dart_param[DART_PARAM_COUNT];

/* ------------------------------------------------------------ 只读参数表 */
const uint16_t dart_param_ids[DART_PARAM_COUNT] = {
    /* ---- Yaw 控制 (1xx) ---- */
    DART_P_YAW_KP, DART_P_YAW_KI, DART_P_YAW_KD, DART_P_YAW_ACC_MAX,
    DART_P_YAW_MAX_SPEED, DART_P_YAW_DEADBAND, DART_P_YAW_ZERO_OFFSET,
    DART_P_YAW_LIMIT_MIN, DART_P_YAW_LIMIT_MAX, DART_P_YAW_GEAR_RATIO,
    DART_P_YAW_MAX_CURRENT,
    /* ---- 储能与拉力 (2xx) ---- */
    DART_P_TENSION_MIN, DART_P_TENSION_MAX, DART_P_CHARGE_RATE,
    DART_P_M8010_KP, DART_P_M8010_KI, DART_P_M8010_KD,
    DART_P_M8010_MAX_CURRENT, DART_P_SPOOL_RATIO, DART_P_BOW_FULL_TORQUE,
    DART_P_ARM_TIMEOUT, DART_P_TENSION_HOLD_RATIO, DART_P_M8010_GEAR_RATIO,
    /* ---- 击发时序 (3xx) ---- */
    DART_P_RELEASE_DELAY, DART_P_RELEASE_ANGLE, DART_P_RELEASE_TIMEOUT,
    DART_P_COOLDOWN_TIME, DART_P_GATE_OPEN_TIME, DART_P_GATE_CLOSE_TIME,
    DART_P_SAFETY_LOCK_DELAY, DART_P_TRIGGER_PULSE_MS,
    /* ---- 换弹供弹 (4xx) ---- */
    DART_P_FEED_ANGLE, DART_P_FEED_SPEED, DART_P_MAGNET_HOLD_MS,
    DART_P_ARM_EXTEND_MS, DART_P_ARM_RETRACT_MS, DART_P_FEED_TIMEOUT,
    DART_P_FEED_RETRY, DART_P_ARM_INSERT_ANGLE, DART_P_TRAY_SLOTS,
    DART_P_MAGNET_CURRENT,
    /* ---- 任务时序 (5xx) ---- */
    DART_P_SELFCHECK_TIMEOUT, DART_P_MISSION_TIMEOUT, DART_P_PREFIRE_DELAY,
    DART_P_AUTO_REARM, DART_P_SHOT_INTERVAL, DART_P_COOLDOWN_AFTER_FIRE,
    /* ---- 安全保护 (6xx) ---- */
    DART_P_LOW_VOLTAGE_MV, DART_P_CRITICAL_VOLTAGE_MV, DART_P_OVERCURRENT_A,
    DART_P_MAX_TEMP_C, DART_P_HEARTBEAT_TIMEOUT, DART_P_ESTOP_HOLD_MS,
    DART_P_PRECHARGE_MS, DART_P_FAN_ON_TEMP,
    /* ---- 弹道与标定 (7xx) ---- */
    DART_P_CALIB_K, DART_P_CALIB_B, DART_P_CALIB_QUAD, DART_P_ROLL_COMP_GAIN,
    DART_P_DROP_COMP_GAIN, DART_P_WIND_GAIN, DART_P_PITCH_OFFSET,
    DART_P_CALIB_VERSION, DART_P_HIT_THRESHOLD_MM, DART_P_DISPERSION_TARGET_MM,
    /* ---- 通信 (8xx) ---- */
    DART_P_MCU_ADDR, DART_P_CAN_BITRATE, DART_P_TELEMETRY_RATE, DART_P_DEBUG_ECHO,
    /* ---- 系统 (9xx) ---- */
    DART_P_BOARD_ID, DART_P_SERVO_BUS_TIMEOUT, DART_P_LED_BRIGHTNESS
};

const float dart_param_defaults[DART_PARAM_COUNT] = {
    /* ---- Yaw 控制 (1xx) ---- */
    2.6f, 0.08f, 0.35f, 720.0f, 60.0f, 0.02f, 0.0f, -25.0f, 25.0f, 36.0f, 6.0f,
    /* ---- 储能与拉力 (2xx) ---- */
    12.0f, 45.0f, 18.0f, 4.0f, 0.20f, 0.05f, 12.0f, 62.0f, 23.7f, 3.0f, 0.92f, 19.0f,
    /* ---- 击发时序 (3xx) ---- */
    60.0f, 30.0f, 300.0f, 800.0f, 400.0f, 400.0f, 100.0f, 30.0f,
    /* ---- 换弹供弹 (4xx) ---- */
    90.0f, 120.0f, 220.0f, 180.0f, 180.0f, 3000.0f, 2.0f, 12.0f, 4.0f, 0.5f,
    /* ---- 任务时序 (5xx) ---- */
    3000.0f, 30000.0f, 0.0f, 1.0f, 5000.0f, 1000.0f,
    /* ---- 安全保护 (6xx) ---- */
    13500.0f, 12800.0f, 20.0f, 65.0f, 1000.0f, 500.0f, 200.0f, 45.0f,
    /* ---- 弹道与标定 (7xx) ---- */
    1.24f, 8.2f, 0.004f, 1.0f, 1.0f, 0.0f, 0.0f, 1.0f, 60.0f, 120.0f,
    /* ---- 通信 (8xx) ---- */
    1.0f, 1000.0f, 50.0f, 0.0f,
    /* ---- 系统 (9xx) ---- */
    401.0f, 100.0f, 60.0f
};

const float dart_param_mins[DART_PARAM_COUNT] = {
    /* ---- Yaw 控制 (1xx) ---- */
    0.0f, 0.0f, 0.0f, 30.0f, 1.0f, 0.0f, -15.0f, -60.0f, 0.0f, 1.0f, 0.5f,
    /* ---- 储能与拉力 (2xx) ---- */
    0.0f, 5.0f, 1.0f, 0.0f, 0.0f, 0.0f, 1.0f, 1.0f, 1.0f, 0.2f, 0.5f, 1.0f,
    /* ---- 击发时序 (3xx) ---- */
    0.0f, 1.0f, 20.0f, 0.0f, 50.0f, 50.0f, 0.0f, 1.0f,
    /* ---- 换弹供弹 (4xx) ---- */
    1.0f, 5.0f, 20.0f, 20.0f, 20.0f, 200.0f, 0.0f, 0.0f, 1.0f, 0.0f,
    /* ---- 任务时序 (5xx) ---- */
    200.0f, 1000.0f, 0.0f, 0.0f, 500.0f, 0.0f,
    /* ---- 安全保护 (6xx) ---- */
    6000.0f, 6000.0f, 1.0f, 30.0f, 100.0f, 100.0f, 0.0f, 20.0f,
    /* ---- 弹道与标定 (7xx) ---- */
    -20.0f, -100.0f, -5.0f, -20.0f, 0.0f, -5.0f, -10.0f, 0.0f, 5.0f, 10.0f,
    /* ---- 通信 (8xx) ---- */
    0.0f, 125.0f, 1.0f, 0.0f,
    /* ---- 系统 (9xx) ---- */
    0.0f, 10.0f, 0.0f
};

const float dart_param_maxs[DART_PARAM_COUNT] = {
    /* ---- Yaw 控制 (1xx) ---- */
    30.0f, 5.0f, 10.0f, 4000.0f, 360.0f, 1.0f, 15.0f, 0.0f, 60.0f, 200.0f, 20.0f,
    /* ---- 储能与拉力 (2xx) ---- */
    40.0f, 80.0f, 60.0f, 40.0f, 10.0f, 5.0f, 40.0f, 300.0f, 45.0f, 15.0f, 1.0f, 60.0f,
    /* ---- 击发时序 (3xx) ---- */
    500.0f, 180.0f, 2000.0f, 5000.0f, 2000.0f, 2000.0f, 1000.0f, 500.0f,
    /* ---- 换弹供弹 (4xx) ---- */
    360.0f, 720.0f, 2000.0f, 2000.0f, 2000.0f, 15000.0f, 5.0f, 45.0f, 8.0f, 3.0f,
    /* ---- 任务时序 (5xx) ---- */
    20000.0f, 120000.0f, 2000.0f, 1.0f, 30000.0f, 8000.0f,
    /* ---- 安全保护 (6xx) ---- */
    25200.0f, 25200.0f, 60.0f, 100.0f, 5000.0f, 5000.0f, 2000.0f, 90.0f,
    /* ---- 弹道与标定 (7xx) ---- */
    20.0f, 100.0f, 5.0f, 20.0f, 5.0f, 5.0f, 10.0f, 999.0f, 500.0f, 400.0f,
    /* ---- 通信 (8xx) ---- */
    255.0f, 1000.0f, 200.0f, 1.0f,
    /* ---- 系统 (9xx) ---- */
    9999.0f, 1000.0f, 100.0f
};

DART_STATIC_ASSERT(sizeof(dart_param_ids)      == DART_PARAM_COUNT * sizeof(uint16_t), "id table size");
DART_STATIC_ASSERT(sizeof(dart_param_defaults) == DART_PARAM_COUNT * sizeof(float),    "default table size");
DART_STATIC_ASSERT(sizeof(dart_param_mins)     == DART_PARAM_COUNT * sizeof(float),    "min table size");
DART_STATIC_ASSERT(sizeof(dart_param_maxs)     == DART_PARAM_COUNT * sizeof(float),    "max table size");

/* ------------------------------------------------------------------ API */
void dart_params_reset_default(void)
{
    memcpy(dart_param, dart_param_defaults, sizeof(dart_param));
}

int dart_param_index(uint16_t param_id)
{
    uint16_t i;
    for (i = 0u; i < DART_PARAM_COUNT; i++) {
        if (dart_param_ids[i] == param_id) {
            return (int)i;
        }
    }
    return -1;
}

bool dart_param_exists(uint16_t param_id)
{
    return dart_param_index(param_id) >= 0;
}

float dart_param_get_at(uint16_t index)
{
    if (index >= DART_PARAM_COUNT) {
        return 0.0f;
    }
    return dart_param[index];
}

void dart_param_set_at(uint16_t index, float value)
{
    float v = value;
    if (index >= DART_PARAM_COUNT) {
        return;
    }
    if (v != v) {                       /* NaN：拒绝写入，避免钳位失效 */
        return;
    }
    if (v < dart_param_mins[index]) {
        v = dart_param_mins[index];
    }
    if (v > dart_param_maxs[index]) {
        v = dart_param_maxs[index];
    }
    dart_param[index] = v;
}

float dart_param_get(uint16_t param_id)
{
    int idx = dart_param_index(param_id);
    if (idx < 0) {
        return 0.0f;
    }
    return dart_param[idx];
}

int dart_param_set(uint16_t param_id, float value)
{
    int idx = dart_param_index(param_id);
    if (idx < 0) {
        return -1;
    }
    if (value != value) {
        return -1;
    }
    dart_param_set_at((uint16_t)idx, value);
    return 0;
}

/* ------------------------------------------------------------ Flash 存取 */
int dart_params_save(const dart_param_flash_t *fl)
{
    uint8_t blob[DART_PARAM_BLOB_SIZE];
    uint16_t i;
    uint16_t crc;
    uint16_t body = (uint16_t)(8u + 4u * DART_PARAM_COUNT);

    if (fl == NULL || fl->write == NULL) {
        return -1;
    }
    dart_put_u32(&blob[0], DART_PARAM_BLOB_MAGIC);
    dart_put_u16(&blob[4], DART_PARAM_BLOB_VER);
    dart_put_u16(&blob[6], DART_PARAM_COUNT);
    for (i = 0u; i < DART_PARAM_COUNT; i++) {
        dart_put_f32(&blob[8u + 4u * i], dart_param[i]);
    }
    crc = dart_crc16(blob, body);
    dart_put_u16(&blob[body], crc);

    if (!fl->write(fl->ctx, fl->base_offset, blob, (uint32_t)sizeof(blob))) {
        return -2;
    }
    return 0;
}

int dart_params_load(const dart_param_flash_t *fl)
{
    uint8_t blob[DART_PARAM_BLOB_SIZE];
    uint16_t i;
    uint16_t crc;
    uint16_t body = (uint16_t)(8u + 4u * DART_PARAM_COUNT);

    if (fl == NULL || fl->read == NULL) {
        return -1;
    }
    if (!fl->read(fl->ctx, fl->base_offset, blob, (uint32_t)sizeof(blob))) {
        return -2;
    }
    if (dart_get_u32(&blob[0]) != DART_PARAM_BLOB_MAGIC
        || dart_get_u16(&blob[4]) != DART_PARAM_BLOB_VER
        || dart_get_u16(&blob[6]) != (uint16_t)DART_PARAM_COUNT) {
        return -1;
    }
    crc = dart_crc16(blob, body);
    if (crc != dart_get_u16(&blob[body])) {
        return -1;              /* 参数区损坏：保持当前（默认）值 */
    }
    for (i = 0u; i < DART_PARAM_COUNT; i++) {
        dart_param_set_at(i, dart_get_f32(&blob[8u + 4u * i]));
    }
    return 0;
}
