/**
 * @file    dart_protocol.h
 * @brief   飞镖机器人上位机通信协议（纯 C99，与芯片/外设无关）
 *
 * 帧格式（与 dart_hmi/core/protocol.py 逐字节一致）：
 *
 *   偏移    长度   字段
 *   0       2      SOF = 0xAA 0x55
 *   2       1      LEN   负载长度 0..250
 *   3       1      CMD   命令字
 *   4       1      SEQ   序号（0..255 循环）
 *   5       LEN    PAYLOAD
 *   5+LEN   2      CRC16/CCITT-FALSE，小端，覆盖 LEN..PAYLOAD
 *
 * 易错点（改代码前务必确认）：
 *   1) CRC 覆盖范围从 LEN 开始，不含 SOF；
 *   2) CRC 低字节在前（小端）；
 *   3) 遥测结构固定 44 字节且 #pragma pack(1)，字段顺序不可调整；
 *   4) 所有多字节字段一律小端，禁止把结构体直接 memcpy 上总线，
 *      必须走本文件的 dart_put_* / dart_get_*。
 */
#ifndef DART_PROTOCOL_H
#define DART_PROTOCOL_H

#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdbool.h>

/* ---------------------------------------------------------------- 帧常量 */
#define DART_SOF0            0xAAu
#define DART_SOF1            0x55u
#define DART_MAX_PAYLOAD     250u
#define DART_HEADER_LEN      5u     /* SOF0 SOF1 LEN CMD SEQ */
#define DART_CRC_LEN         2u
#define DART_MAX_FRAME       (DART_HEADER_LEN + DART_MAX_PAYLOAD + DART_CRC_LEN) /* 257 */
#define DART_TELEMETRY_SIZE  44u

/* 编译期断言：C11 用 _Static_assert，C99 用负长度数组 */
#define DART_SA_CAT_(a, b) a##b
#define DART_SA_CAT(a, b)  DART_SA_CAT_(a, b)
#if defined(__STDC_VERSION__) && (__STDC_VERSION__ >= 201112L)
#  define DART_STATIC_ASSERT(cond, msg) _Static_assert(cond, msg)
#else
#  define DART_STATIC_ASSERT(cond, msg) \
       typedef char DART_SA_CAT(dart_static_assert_line_, __LINE__)[(cond) ? 1 : -1]
#endif

/* ---------------------------------------------------------------- 命令字 */
/* 上位机 -> 下位机 */
#define DART_CMD_HEARTBEAT          0x01u
#define DART_CMD_GET_PARAM          0x02u
#define DART_CMD_SET_PARAM          0x03u
#define DART_CMD_GET_ALL_PARAMS     0x04u
#define DART_CMD_SAVE_PARAMS        0x05u
#define DART_CMD_LOAD_DEFAULT_PARAMS 0x06u
#define DART_CMD_ACTION             0x07u
#define DART_CMD_SET_MODE           0x08u
#define DART_CMD_AIM                0x09u
#define DART_CMD_SET_TARGET         0x0Au
#define DART_CMD_CALIB_POINT        0x0Bu
#define DART_CMD_CALIB_WRITE        0x0Cu
#define DART_CMD_ESTOP              0x0Du
#define DART_CMD_CLEAR_FAULT        0x0Eu
#define DART_CMD_PING               0x0Fu
#define DART_CMD_SET_TENSION        0x10u
#define DART_CMD_MOTOR_TEST         0x11u
#define DART_CMD_VISION_TARGET      0x12u
/* 下位机 -> 上位机 */
#define DART_CMD_TELEMETRY          0x80u
#define DART_CMD_PARAM_VALUE        0x81u
#define DART_CMD_ACK                0x82u
#define DART_CMD_EVENT              0x83u
#define DART_CMD_SHOT_REPORT        0x84u
#define DART_CMD_SELFCHECK          0x85u
#define DART_CMD_PONG               0x86u
#define DART_CMD_VERSION            0x87u
#define DART_CMD_PARAM_LIST_END     0x88u
#define DART_CMD_DEBUG_TEXT         0x89u

/* ACK 结果码（与上位机 controller.py 文案一致） */
#define DART_ACK_OK         0u  /* 成功 */
#define DART_ACK_UNSUPPORTED 1u /* 不支持的命令 */
#define DART_ACK_BAD_PARAM  2u  /* 参数错误 */
#define DART_ACK_BAD_STATE  3u  /* 当前状态不允许 */
#define DART_ACK_ESTOP      4u  /* 急停中 */

/* ------------------------------------------------------------ 小端读写工具 */
void    dart_put_u8 (uint8_t *p, uint8_t  v);
void    dart_put_u16(uint8_t *p, uint16_t v);
void    dart_put_i16(uint8_t *p, int16_t  v);
void    dart_put_u32(uint8_t *p, uint32_t v);
void    dart_put_i32(uint8_t *p, int32_t  v);
void    dart_put_f32(uint8_t *p, float    v);   /* IEEE-754 位模式，不经过浮点运算 */

uint8_t  dart_get_u8 (const uint8_t *p);
uint16_t dart_get_u16(const uint8_t *p);
int16_t  dart_get_i16(const uint8_t *p);
uint32_t dart_get_u32(const uint8_t *p);
int32_t  dart_get_i32(const uint8_t *p);
float    dart_get_f32(const uint8_t *p);

/* ------------------------------------------------------------------- CRC16 */
/* CRC16/CCITT-FALSE: poly=0x1021 init=0xFFFF refin/refout=false xorout=0 */
uint16_t dart_crc16_update(uint16_t crc, uint8_t byte);
uint16_t dart_crc16(const uint8_t *data, uint16_t len);

/* --------------------------------------------------------------- 解帧器 */
typedef struct {
    uint8_t        cmd;
    uint8_t        seq;
    uint8_t        len;
    const uint8_t *payload;   /* 指向解帧器内部缓冲，仅在回调期间有效 */
} dart_frame_t;

typedef void (*dart_frame_cb)(void *user, const dart_frame_t *frame);

/* 状态机内部状态，无需外部修改 */
#define DART_PS_SOF0     0u
#define DART_PS_SOF1     1u
#define DART_PS_LEN      2u
#define DART_PS_CMD      3u
#define DART_PS_SEQ      4u
#define DART_PS_PAYLOAD  5u
#define DART_PS_CRC_LO   6u
#define DART_PS_CRC_HI   7u

typedef struct {
    uint8_t  ps;                     /* 解帧状态 */
    uint8_t  cmd;
    uint8_t  seq;
    uint8_t  len;
    uint16_t index;                  /* payload 写入位置 */
    uint16_t crc;                    /* 增量 CRC */
    uint16_t crc_rx;                 /* 收到的 CRC */
    uint8_t  payload[DART_MAX_PAYLOAD];
    uint32_t frames_ok;
    uint32_t crc_errors;
    uint32_t overflow_errors;
    uint32_t dropped_bytes;
    dart_frame_cb on_frame;
    void *user;
} dart_parser_t;

void dart_parser_init(dart_parser_t *p, dart_frame_cb on_frame, void *user);
void dart_parser_reset(dart_parser_t *p);

/* 逐字节喂入；返回 1 表示本字节触发了一帧回调，0 表示没有 */
int  dart_proto_feed(dart_parser_t *p, uint8_t byte);
/* 缓冲喂入；返回本次回调的帧数 */
uint16_t dart_proto_feed_buf(dart_parser_t *p, const uint8_t *data, uint16_t len);

/* ----------------------------------------------------------------- 组帧 */
/* 把一帧写入 out，返回总字节数；容量不足或 len 越界返回 0 */
uint16_t dart_proto_build(uint8_t *out, uint16_t cap,
                          uint8_t cmd, uint8_t seq,
                          const void *payload, uint8_t len);

/* 发送句柄：write 由具体的串口/CAN 等实现提供 */
typedef bool (*dart_write_fn)(void *ctx, const uint8_t *data, uint16_t len);

typedef struct {
    dart_write_fn write;
    void       *ctx;
    uint8_t     seq;        /* 自动递增序号 */
    uint16_t    sent;
    uint16_t    failed;
} dart_tx_t;

void dart_tx_init(dart_tx_t *tx, dart_write_fn write, void *ctx);
/* 发送并对 seq 自增；返回 false 表示 write 失败或参数非法 */
bool dart_proto_send(dart_tx_t *tx, uint8_t cmd, const void *payload, uint8_t len);
/* 指定 seq 发送（用于 ACK/PONG 等需要回填请求序号的场景） */
bool dart_proto_send_seq(dart_tx_t *tx, uint8_t cmd, uint8_t seq,
                         const void *payload, uint8_t len);

/* --------------------------------------------------- 遥测 / 载荷数据结构 */
/* 44 字节，字段顺序与 protocol.py TELEMETRY_FIELDS 完全一致 */
#pragma pack(push, 1)
typedef struct {
    uint32_t tick_ms;
    uint8_t  state;
    uint8_t  mode;
    uint16_t faults;
    int32_t  yaw_mdeg;
    int32_t  yaw_target_mdeg;
    int16_t  roll_mdeg;
    int16_t  pitch_mdeg;
    uint16_t tension_ckg;
    uint16_t tension_target_ckg;
    int16_t  m8010_cur_ca;
    int16_t  yaw_cur_ca;
    int16_t  feed_cur_ca;
    int8_t   m8010_temp;
    int8_t   yaw_temp;
    int8_t   feed_temp;
    uint8_t  resv0;
    uint8_t  darts_left;
    uint8_t  shots;
    uint16_t battery_mv;
    uint16_t io_bits;
    uint16_t shot_id;
    uint16_t cycle_ms;
} dart_telemetry_t;
#pragma pack(pop)

DART_STATIC_ASSERT(sizeof(dart_telemetry_t) == DART_TELEMETRY_SIZE,
                   "dart_telemetry_t must be 44 bytes");

/* 18 字节，与 unpack_shot("<HHfihhBB") 一致 */
typedef struct {
    uint16_t shot_id;
    uint16_t distance_cm;
    float    tension_kg;
    int32_t  yaw_mdeg;
    int16_t  off_x_mm;
    int16_t  off_y_mm;
    uint8_t  hit;
    uint8_t  darts_left;
} dart_shot_report_t;

#define DART_SHOT_REPORT_SIZE 18u

void dart_telemetry_clear(dart_telemetry_t *t);
/* 显式序列化到 44 字节小端缓冲 */
void dart_telemetry_pack(const dart_telemetry_t *t, uint8_t out[DART_TELEMETRY_SIZE]);
void dart_telemetry_unpack(dart_telemetry_t *t, const uint8_t in[DART_TELEMETRY_SIZE]);
/* 序列化为 18 字节 */
void dart_shot_pack(const dart_shot_report_t *r, uint8_t out[DART_SHOT_REPORT_SIZE]);

/* ------------------------------------------------------- 组帧发送辅助函数 */
bool dart_proto_send_telemetry (dart_tx_t *tx, const dart_telemetry_t *t);
bool dart_proto_send_heartbeat (dart_tx_t *tx, uint32_t host_ms);
bool dart_proto_send_ack       (dart_tx_t *tx, uint8_t acked_cmd, uint8_t acked_seq,
                                uint8_t code, uint16_t detail);
bool dart_proto_send_event     (dart_tx_t *tx, uint8_t level, uint16_t code, const char *text);
bool dart_proto_send_shot      (dart_tx_t *tx, const dart_shot_report_t *r);
bool dart_proto_send_selfcheck (dart_tx_t *tx, uint16_t passed, uint16_t failed);
bool dart_proto_send_pong      (dart_tx_t *tx, uint32_t host_ms, uint32_t local_ms);
bool dart_proto_send_version   (dart_tx_t *tx, uint8_t major, uint8_t minor,
                                uint8_t patch, const char *board);
bool dart_proto_send_param_value(dart_tx_t *tx, uint16_t param_id, float value);
bool dart_proto_send_param_list_end(dart_tx_t *tx);
bool dart_proto_send_debug_text(dart_tx_t *tx, const char *text);

#endif /* DART_PROTOCOL_H */
