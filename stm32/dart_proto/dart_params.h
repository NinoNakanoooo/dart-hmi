/**
 * @file    dart_params.h
 * @brief   参数表（纯 C99，与芯片无关）
 *
 * 参数 ID / 默认值 / 量纲与 dart_hmi/core/params.py 一一对应，共 72 项。
 * 运行期参数放在 dart_param[]，索引 = 下表下标；上位机按 ID 访问，用
 * dart_param_index() 把 ID 换成下标。
 */
#ifndef DART_PARAMS_H
#define DART_PARAMS_H

#include <stdint.h>
#include <stdbool.h>

/* --------------------------------------------------------------- 参数 ID */
typedef enum {
    /* ---- Yaw 控制 (1xx) ---- */
    DART_P_YAW_KP               = 100,
    DART_P_YAW_KI               = 101,
    DART_P_YAW_KD               = 102,
    DART_P_YAW_ACC_MAX          = 103,
    DART_P_YAW_MAX_SPEED        = 104,
    DART_P_YAW_DEADBAND         = 105,
    DART_P_YAW_ZERO_OFFSET      = 106,
    DART_P_YAW_LIMIT_MIN        = 107,
    DART_P_YAW_LIMIT_MAX        = 108,
    DART_P_YAW_GEAR_RATIO       = 109,
    DART_P_YAW_MAX_CURRENT      = 110,

    /* ---- 储能与拉力 (2xx) ---- */
    DART_P_TENSION_MIN          = 200,
    DART_P_TENSION_MAX          = 201,
    DART_P_CHARGE_RATE          = 202,
    DART_P_M8010_KP             = 203,
    DART_P_M8010_KI             = 204,
    DART_P_M8010_KD             = 205,
    DART_P_M8010_MAX_CURRENT    = 206,
    DART_P_SPOOL_RATIO          = 207,
    DART_P_BOW_FULL_TORQUE      = 208,
    DART_P_ARM_TIMEOUT          = 209,
    DART_P_TENSION_HOLD_RATIO   = 210,
    DART_P_M8010_GEAR_RATIO     = 211,

    /* ---- 击发时序 (3xx) ---- */
    DART_P_RELEASE_DELAY        = 300,
    DART_P_RELEASE_ANGLE        = 301,
    DART_P_RELEASE_TIMEOUT      = 302,
    DART_P_COOLDOWN_TIME        = 303,
    DART_P_GATE_OPEN_TIME       = 304,
    DART_P_GATE_CLOSE_TIME      = 305,
    DART_P_SAFETY_LOCK_DELAY    = 306,
    DART_P_TRIGGER_PULSE_MS     = 307,

    /* ---- 换弹供弹 (4xx) ---- */
    DART_P_FEED_ANGLE           = 400,
    DART_P_FEED_SPEED           = 401,
    DART_P_MAGNET_HOLD_MS       = 402,
    DART_P_ARM_EXTEND_MS        = 403,
    DART_P_ARM_RETRACT_MS       = 404,
    DART_P_FEED_TIMEOUT         = 405,
    DART_P_FEED_RETRY           = 406,
    DART_P_ARM_INSERT_ANGLE     = 407,
    DART_P_TRAY_SLOTS           = 408,
    DART_P_MAGNET_CURRENT       = 409,

    /* ---- 任务时序 (5xx) ---- */
    DART_P_SELFCHECK_TIMEOUT    = 500,
    DART_P_MISSION_TIMEOUT      = 501,
    DART_P_PREFIRE_DELAY        = 502,
    DART_P_AUTO_REARM           = 503,
    DART_P_SHOT_INTERVAL        = 504,
    DART_P_COOLDOWN_AFTER_FIRE  = 505,

    /* ---- 安全保护 (6xx) ---- */
    DART_P_LOW_VOLTAGE_MV       = 600,
    DART_P_CRITICAL_VOLTAGE_MV  = 601,
    DART_P_OVERCURRENT_A        = 602,
    DART_P_MAX_TEMP_C           = 603,
    DART_P_HEARTBEAT_TIMEOUT    = 604,
    DART_P_ESTOP_HOLD_MS        = 605,
    DART_P_PRECHARGE_MS         = 606,
    DART_P_FAN_ON_TEMP          = 607,

    /* ---- 弹道与标定 (7xx) ---- */
    DART_P_CALIB_K              = 700,
    DART_P_CALIB_B              = 701,
    DART_P_CALIB_QUAD           = 702,
    DART_P_ROLL_COMP_GAIN       = 703,
    DART_P_DROP_COMP_GAIN       = 704,
    DART_P_WIND_GAIN            = 705,
    DART_P_PITCH_OFFSET         = 706,
    DART_P_CALIB_VERSION        = 707,
    DART_P_HIT_THRESHOLD_MM     = 708,
    DART_P_DISPERSION_TARGET_MM = 709,

    /* ---- 通信 (8xx) ---- */
    DART_P_MCU_ADDR             = 800,
    DART_P_CAN_BITRATE          = 801,
    DART_P_TELEMETRY_RATE       = 802,
    DART_P_DEBUG_ECHO           = 803,

    /* ---- 系统 (9xx) ---- */
    DART_P_BOARD_ID             = 900,
    DART_P_SERVO_BUS_TIMEOUT    = 901,
    DART_P_LED_BRIGHTNESS       = 902
} dart_param_id_t;

#define DART_PARAM_COUNT  72u

/* ------------------------------------------------------- 参数表（只读） */
extern const uint16_t dart_param_ids[DART_PARAM_COUNT];      /* 下标 -> 协议 ID */
extern const float    dart_param_defaults[DART_PARAM_COUNT];
extern const float    dart_param_mins[DART_PARAM_COUNT];
extern const float    dart_param_maxs[DART_PARAM_COUNT];

/* ------------------------------------------------------- 运行期参数值 */
extern float dart_param[DART_PARAM_COUNT];

/* 全部恢复出厂默认值 */
void dart_params_reset_default(void);

/* ID -> 下标；未知 ID 返回 -1 */
int  dart_param_index(uint16_t param_id);
bool dart_param_exists(uint16_t param_id);

/* 按 ID 读写：超出范围自动钳位；未知 ID 返回 0 / -1 */
float dart_param_get(uint16_t param_id);
int   dart_param_set(uint16_t param_id, float value);

/* 按下标读写（表内使用，越界安全返回 0 / 忽略） */
float dart_param_get_at(uint16_t index);
void  dart_param_set_at(uint16_t index, float value);

/* ------------------------------------------------------------ Flash 存取 */
/*
 * 参数区镜像布局（小端，共 298 字节，建议单独占一个 Flash 扇区）：
 *   0   u32 magic  = 'D' 'R' 'P' 'T'
 *   4   u16 ver    = 1
 *   6   u16 count  = 72
 *   8   f32[count] 参数值（按 dart_param 下标顺序）
 *   8+4*count u16 crc16（覆盖前面所有字节，CRC16/CCITT-FALSE）
 *
 * 注意：STM32F4 只能按扇区擦除后写入，write 回调内部要先擦除再写；
 *       298 字节远小于一个扇区，直接整块重写即可。
 */
#define DART_PARAM_BLOB_MAGIC  0x54505244u   /* 字节序列 'D','R','P','T' */
#define DART_PARAM_BLOB_VER    1u
#define DART_PARAM_BLOB_SIZE   (8u + 4u * DART_PARAM_COUNT + 2u)   /* 298 */

typedef struct {
    bool (*read)(void *ctx, uint32_t offset, void *buf, uint32_t len);
    bool (*write)(void *ctx, uint32_t offset, const void *buf, uint32_t len);
    void *ctx;
    uint32_t base_offset;   /* 参数区在 Flash 中的起始偏移（通常按页对齐） */
} dart_param_flash_t;

/* 保存：0 成功、-1 参数非法、-2 Flash 写失败 */
int dart_params_save(const dart_param_flash_t *fl);
/* 载入：0 成功、-1 魔数/版本/CRC 不一致（保持当前值不变）、-2 Flash 读失败 */
int dart_params_load(const dart_param_flash_t *fl);

#endif /* DART_PARAMS_H */
