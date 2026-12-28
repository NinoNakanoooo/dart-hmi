/**
 * @file    dart_protocol.c
 * @brief   协议编解码实现（纯 C99，无平台依赖）
 */
#include "dart_protocol.h"

/* ------------------------------------------------------------ 小端读写工具 */
void dart_put_u8(uint8_t *p, uint8_t v)
{
    p[0] = v;
}

void dart_put_u16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
}

void dart_put_i16(uint8_t *p, int16_t v)
{
    dart_put_u16(p, (uint16_t)v);
}

void dart_put_u32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
    p[2] = (uint8_t)((v >> 16) & 0xFFu);
    p[3] = (uint8_t)((v >> 24) & 0xFFu);
}

void dart_put_i32(uint8_t *p, int32_t v)
{
    dart_put_u32(p, (uint32_t)v);
}

void dart_put_f32(uint8_t *p, float v)
{
    /* 用联合体取位模式，避免大小端与指针别名问题；前提 float 为 32 位 IEEE-754 */
    union {
        float    f;
        uint32_t u;
    } cv;
    cv.f = v;
    dart_put_u32(p, cv.u);
}

uint8_t dart_get_u8(const uint8_t *p)
{
    return p[0];
}

uint16_t dart_get_u16(const uint8_t *p)
{
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

int16_t dart_get_i16(const uint8_t *p)
{
    return (int16_t)dart_get_u16(p);
}

uint32_t dart_get_u32(const uint8_t *p)
{
    return ((uint32_t)p[0])
         | ((uint32_t)p[1] << 8)
         | ((uint32_t)p[2] << 16)
         | ((uint32_t)p[3] << 24);
}

int32_t dart_get_i32(const uint8_t *p)
{
    return (int32_t)dart_get_u32(p);
}

float dart_get_f32(const uint8_t *p)
{
    union {
        float    f;
        uint32_t u;
    } cv;
    cv.u = dart_get_u32(p);
    return cv.f;
}

/* ------------------------------------------------------------------- CRC16 */
/* 逐位实现，省 512 字节表；250 字节 @ 50Hz 在 84MHz 上约 0.1% CPU */
uint16_t dart_crc16_update(uint16_t crc, uint8_t byte)
{
    uint8_t i;
    crc ^= (uint16_t)((uint16_t)byte << 8);
    for (i = 0u; i < 8u; i++) {
        if (crc & 0x8000u) {
            crc = (uint16_t)((uint16_t)(crc << 1) ^ 0x1021u);
        } else {
            crc = (uint16_t)(crc << 1);
        }
    }
    return crc;
}

uint16_t dart_crc16(const uint8_t *data, uint16_t len)
{
    uint16_t crc = 0xFFFFu;
    uint16_t i;
    for (i = 0u; i < len; i++) {
        crc = dart_crc16_update(crc, data[i]);
    }
    return crc;
}

/* --------------------------------------------------------------- 解帧器 */
void dart_parser_init(dart_parser_t *p, dart_frame_cb on_frame, void *user)
{
    if (p == NULL) {
        return;
    }
    p->on_frame = on_frame;
    p->user     = user;
    dart_parser_reset(p);
}

void dart_parser_reset(dart_parser_t *p)
{
    if (p == NULL) {
        return;
    }
    p->ps      = DART_PS_SOF0;
    p->cmd     = 0u;
    p->seq     = 0u;
    p->len     = 0u;
    p->index   = 0u;
    p->crc     = 0xFFFFu;
    p->crc_rx  = 0u;
    p->frames_ok       = 0u;
    p->crc_errors      = 0u;
    p->overflow_errors = 0u;
    p->dropped_bytes   = 0u;
}

/**
 * 逐字节状态机解帧。
 * 半包：停在等待态，下次继续；粘包：回调返回后从 SOF0 继续；
 * 噪声：不在帧头位置直接丢弃并计数；CRC 错：计数后回到 SOF0 重新同步
 * （比整帧回退两位再扫描简单，代价是极小概率漏掉嵌在坏帧内的新帧头）。
 */
int dart_proto_feed(dart_parser_t *p, uint8_t byte)
{
    if (p == NULL) {
        return 0;
    }

    switch (p->ps) {
    case DART_PS_SOF0:
        if (byte == DART_SOF0) {
            p->ps = DART_PS_SOF1;
        } else {
            p->dropped_bytes++;
        }
        break;

    case DART_PS_SOF1:
        if (byte == DART_SOF1) {
            p->ps = DART_PS_LEN;
        } else if (byte == DART_SOF0) {
            /* AA AA 55：把当前字节当作新的 SOF0，继续等 55 */
        } else {
            p->ps = DART_PS_SOF0;
            p->dropped_bytes++;
        }
        break;

    case DART_PS_LEN:
        if (byte > DART_MAX_PAYLOAD) {
            p->overflow_errors++;
            p->dropped_bytes++;
            p->ps = DART_PS_SOF0;
        } else {
            p->len = byte;
            p->crc = dart_crc16_update(0xFFFFu, byte);  /* CRC 从 LEN 开始 */
            p->ps  = DART_PS_CMD;
        }
        break;

    case DART_PS_CMD:
        p->cmd = byte;
        p->crc = dart_crc16_update(p->crc, byte);
        p->ps  = DART_PS_SEQ;
        break;

    case DART_PS_SEQ:
        p->seq   = byte;
        p->crc   = dart_crc16_update(p->crc, byte);
        p->index = 0u;
        p->ps    = (p->len > 0u) ? DART_PS_PAYLOAD : DART_PS_CRC_LO;
        break;

    case DART_PS_PAYLOAD:
        p->payload[p->index] = byte;
        p->index++;
        p->crc = dart_crc16_update(p->crc, byte);
        if (p->index >= p->len) {
            p->ps = DART_PS_CRC_LO;
        }
        break;

    case DART_PS_CRC_LO:
        p->crc_rx = (uint16_t)byte;
        p->ps     = DART_PS_CRC_HI;
        break;

    case DART_PS_CRC_HI:
        p->crc_rx |= (uint16_t)((uint16_t)byte << 8);
        p->ps = DART_PS_SOF0;
        if (p->crc_rx == p->crc) {
            dart_frame_t f;
            p->frames_ok++;
            f.cmd     = p->cmd;
            f.seq     = p->seq;
            f.len     = p->len;
            f.payload = p->payload;
            if (p->on_frame != NULL) {
                p->on_frame(p->user, &f);
            }
            return 1;
        }
        p->crc_errors++;
        break;

    default:
        p->ps = DART_PS_SOF0;
        break;
    }
    return 0;
}

uint16_t dart_proto_feed_buf(dart_parser_t *p, const uint8_t *data, uint16_t len)
{
    uint16_t i;
    uint16_t frames = 0u;
    if (p == NULL || data == NULL) {
        return 0u;
    }
    for (i = 0u; i < len; i++) {
        frames = (uint16_t)(frames + (uint16_t)dart_proto_feed(p, data[i]));
    }
    return frames;
}

/* ----------------------------------------------------------------- 组帧 */
uint16_t dart_proto_build(uint8_t *out, uint16_t cap,
                          uint8_t cmd, uint8_t seq,
                          const void *payload, uint8_t len)
{
    uint16_t total;
    uint16_t crc;
    uint16_t i;
    const uint8_t *src = (const uint8_t *)payload;

    if (out == NULL) {
        return 0u;
    }
    if (len > DART_MAX_PAYLOAD || (payload == NULL && len > 0u)) {
        return 0u;
    }
    total = (uint16_t)(DART_HEADER_LEN + (uint16_t)len + DART_CRC_LEN);
    if (cap < total) {
        return 0u;
    }

    out[0] = DART_SOF0;
    out[1] = DART_SOF1;
    out[2] = len;
    out[3] = cmd;
    out[4] = seq;
    for (i = 0u; i < len; i++) {
        out[DART_HEADER_LEN + i] = src[i];
    }

    /* CRC 覆盖 out[2..5+len)，不含 SOF */
    crc = dart_crc16(&out[2], (uint16_t)(3u + (uint16_t)len));
    out[DART_HEADER_LEN + len]      = (uint8_t)(crc & 0xFFu);
    out[DART_HEADER_LEN + len + 1u] = (uint8_t)((crc >> 8) & 0xFFu);
    return total;
}

void dart_tx_init(dart_tx_t *tx, dart_write_fn write, void *ctx)
{
    if (tx == NULL) {
        return;
    }
    tx->write  = write;
    tx->ctx    = ctx;
    tx->seq    = 0u;
    tx->sent   = 0u;
    tx->failed = 0u;
}

bool dart_proto_send_seq(dart_tx_t *tx, uint8_t cmd, uint8_t seq,
                         const void *payload, uint8_t len)
{
    uint8_t  buf[DART_MAX_FRAME];    /* 257 字节栈缓冲，注意线程栈 >= 1KB */
    uint16_t n;

    if (tx == NULL || tx->write == NULL) {
        return false;
    }
    n = dart_proto_build(buf, (uint16_t)sizeof(buf), cmd, seq, payload, len);
    if (n == 0u) {
        tx->failed++;
        return false;
    }
    if (!tx->write(tx->ctx, buf, n)) {
        tx->failed++;
        return false;
    }
    tx->sent++;
    return true;
}

bool dart_proto_send(dart_tx_t *tx, uint8_t cmd, const void *payload, uint8_t len)
{
    bool ok;
    if (tx == NULL) {
        return false;
    }
    ok = dart_proto_send_seq(tx, cmd, tx->seq, payload, len);
    if (ok) {
        tx->seq++;      /* 序号 0..255 自然回绕 */
    }
    return ok;
}

/* --------------------------------------------------------------- 遥测结构 */
void dart_telemetry_clear(dart_telemetry_t *t)
{
    if (t != NULL) {
        memset(t, 0, sizeof(*t));
    }
}

void dart_telemetry_pack(const dart_telemetry_t *t, uint8_t out[DART_TELEMETRY_SIZE])
{
    dart_put_u32(&out[0],  t->tick_ms);
    dart_put_u8 (&out[4],  t->state);
    dart_put_u8 (&out[5],  t->mode);
    dart_put_u16(&out[6],  t->faults);
    dart_put_i32(&out[8],  t->yaw_mdeg);
    dart_put_i32(&out[12], t->yaw_target_mdeg);
    dart_put_i16(&out[16], t->roll_mdeg);
    dart_put_i16(&out[18], t->pitch_mdeg);
    dart_put_u16(&out[20], t->tension_ckg);
    dart_put_u16(&out[22], t->tension_target_ckg);
    dart_put_i16(&out[24], t->m8010_cur_ca);
    dart_put_i16(&out[26], t->yaw_cur_ca);
    dart_put_i16(&out[28], t->feed_cur_ca);
    dart_put_u8 (&out[30], (uint8_t)t->m8010_temp);
    dart_put_u8 (&out[31], (uint8_t)t->yaw_temp);
    dart_put_u8 (&out[32], (uint8_t)t->feed_temp);
    dart_put_u8 (&out[33], t->resv0);
    dart_put_u8 (&out[34], t->darts_left);
    dart_put_u8 (&out[35], t->shots);
    dart_put_u16(&out[36], t->battery_mv);
    dart_put_u16(&out[38], t->io_bits);
    dart_put_u16(&out[40], t->shot_id);
    dart_put_u16(&out[42], t->cycle_ms);
}

void dart_telemetry_unpack(dart_telemetry_t *t, const uint8_t in[DART_TELEMETRY_SIZE])
{
    if (t == NULL || in == NULL) {
        return;
    }
    t->tick_ms           = dart_get_u32(&in[0]);
    t->state             = dart_get_u8 (&in[4]);
    t->mode              = dart_get_u8 (&in[5]);
    t->faults            = dart_get_u16(&in[6]);
    t->yaw_mdeg          = dart_get_i32(&in[8]);
    t->yaw_target_mdeg   = dart_get_i32(&in[12]);
    t->roll_mdeg         = dart_get_i16(&in[16]);
    t->pitch_mdeg        = dart_get_i16(&in[18]);
    t->tension_ckg       = dart_get_u16(&in[20]);
    t->tension_target_ckg= dart_get_u16(&in[22]);
    t->m8010_cur_ca      = dart_get_i16(&in[24]);
    t->yaw_cur_ca        = dart_get_i16(&in[26]);
    t->feed_cur_ca       = dart_get_i16(&in[28]);
    t->m8010_temp        = (int8_t)in[30];
    t->yaw_temp          = (int8_t)in[31];
    t->feed_temp         = (int8_t)in[32];
    t->resv0             = in[33];
    t->darts_left        = in[34];
    t->shots             = in[35];
    t->battery_mv        = dart_get_u16(&in[36]);
    t->io_bits           = dart_get_u16(&in[38]);
    t->shot_id           = dart_get_u16(&in[40]);
    t->cycle_ms          = dart_get_u16(&in[42]);
}

void dart_shot_pack(const dart_shot_report_t *r, uint8_t out[DART_SHOT_REPORT_SIZE])
{
    if (r == NULL || out == NULL) {
        return;
    }
    dart_put_u16(&out[0],  r->shot_id);
    dart_put_u16(&out[2],  r->distance_cm);
    dart_put_f32(&out[4],  r->tension_kg);
    dart_put_i32(&out[8],  r->yaw_mdeg);
    dart_put_i16(&out[12], r->off_x_mm);
    dart_put_i16(&out[14], r->off_y_mm);
    dart_put_u8 (&out[16], r->hit);
    dart_put_u8 (&out[17], r->darts_left);
}

/* ------------------------------------------------------- 组帧发送辅助函数 */
bool dart_proto_send_telemetry(dart_tx_t *tx, const dart_telemetry_t *t)
{
    uint8_t pl[DART_TELEMETRY_SIZE];
    if (t == NULL) {
        return false;
    }
    dart_telemetry_pack(t, pl);
    return dart_proto_send(tx, DART_CMD_TELEMETRY, pl, (uint8_t)sizeof(pl));
}

bool dart_proto_send_heartbeat(dart_tx_t *tx, uint32_t host_ms)
{
    uint8_t pl[4];
    dart_put_u32(pl, host_ms);
    return dart_proto_send(tx, DART_CMD_HEARTBEAT, pl, (uint8_t)sizeof(pl));
}

bool dart_proto_send_ack(dart_tx_t *tx, uint8_t acked_cmd, uint8_t acked_seq,
                         uint8_t code, uint16_t detail)
{
    uint8_t pl[5];
    pl[0] = acked_cmd;
    pl[1] = acked_seq;
    pl[2] = code;
    dart_put_u16(&pl[3], detail);
    return dart_proto_send(tx, DART_CMD_ACK, pl, (uint8_t)sizeof(pl));
}

bool dart_proto_send_event(dart_tx_t *tx, uint8_t level, uint16_t code, const char *text)
{
    uint8_t pl[DART_MAX_PAYLOAD];
    uint16_t n = 0u;
    pl[0] = level;
    dart_put_u16(&pl[1], code);
    n = 3u;
    if (text != NULL) {
        while (text[n - 3u] != '\0' && n < (uint16_t)DART_MAX_PAYLOAD) {
            pl[n] = (uint8_t)text[n - 3u];
            n++;
        }
    }
    return dart_proto_send(tx, DART_CMD_EVENT, pl, (uint8_t)n);
}

bool dart_proto_send_shot(dart_tx_t *tx, const dart_shot_report_t *r)
{
    uint8_t pl[DART_SHOT_REPORT_SIZE];
    if (r == NULL) {
        return false;
    }
    dart_shot_pack(r, pl);
    return dart_proto_send(tx, DART_CMD_SHOT_REPORT, pl, (uint8_t)sizeof(pl));
}

bool dart_proto_send_selfcheck(dart_tx_t *tx, uint16_t passed, uint16_t failed)
{
    uint8_t pl[4];
    dart_put_u16(&pl[0], passed);
    dart_put_u16(&pl[2], failed);
    return dart_proto_send(tx, DART_CMD_SELFCHECK, pl, (uint8_t)sizeof(pl));
}

bool dart_proto_send_pong(dart_tx_t *tx, uint32_t host_ms, uint32_t local_ms)
{
    uint8_t pl[8];
    dart_put_u32(&pl[0], host_ms);   /* 原样回显上位机时间戳 */
    dart_put_u32(&pl[4], local_ms);
    return dart_proto_send(tx, DART_CMD_PONG, pl, (uint8_t)sizeof(pl));
}

bool dart_proto_send_version(dart_tx_t *tx, uint8_t major, uint8_t minor,
                             uint8_t patch, const char *board)
{
    uint8_t pl[DART_MAX_PAYLOAD];
    uint16_t n = 3u;
    pl[0] = major;
    pl[1] = minor;
    pl[2] = patch;
    if (board != NULL) {
        while (board[n - 3u] != '\0' && n < (uint16_t)DART_MAX_PAYLOAD) {
            pl[n] = (uint8_t)board[n - 3u];
            n++;
        }
    }
    return dart_proto_send(tx, DART_CMD_VERSION, pl, (uint8_t)n);
}

bool dart_proto_send_param_value(dart_tx_t *tx, uint16_t param_id, float value)
{
    uint8_t pl[6];
    if (tx == NULL) {
        return false;
    }
    dart_put_u16(&pl[0], param_id);
    dart_put_f32(&pl[2], value);
    return dart_proto_send(tx, DART_CMD_PARAM_VALUE, pl, (uint8_t)sizeof(pl));
}

bool dart_proto_send_param_list_end(dart_tx_t *tx)
{
    return dart_proto_send(tx, DART_CMD_PARAM_LIST_END, NULL, 0u);
}

bool dart_proto_send_debug_text(dart_tx_t *tx, const char *text)
{
    uint8_t pl[DART_MAX_PAYLOAD];
    uint16_t n = 0u;
    if (text == NULL) {
        return false;
    }
    while (text[n] != '\0' && n < (uint16_t)DART_MAX_PAYLOAD) {
        pl[n] = (uint8_t)text[n];
        n++;
    }
    return dart_proto_send(tx, DART_CMD_DEBUG_TEXT, pl, (uint8_t)n);
}
