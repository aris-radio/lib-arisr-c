/*
 * Copyright (C) 2025-2026 - ARIS Alliance
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include <string.h>
#include "arisr.h"

/* Frame: A5 len(2) type payload crc(2), len = 1 + payload. buf keeps it from len on. */
enum { SOF = 0xA5, T_INFO = 1, T_SET, T_SAVE, T_SEND = 0x10, T_COURIER = 0x11, T_SET_KEY, T_USE_KEY, T_PEERS = 0x20,
       T_MESSAGE = 0xC0, T_RESULT = 0xC1, T_KEY = 0xC5, T_TYPED = 0xC6, T_OK = 0xF0, T_ERROR = 0xF1 };

static uint16_t crc16(uint16_t c, const uint8_t *d, size_t n)
{
    while (n--) { c ^= (uint16_t)(*d++ << 8); for (int i = 0; i < 8; i++) c = (uint16_t)(c & 0x8000 ? c << 1 ^ 0x1021 : c << 1); }
    return c;
}
static uint32_t rd(const uint8_t *p, int n) { uint32_t v = 0; while (n--) v = v << 8 | *p++; return v; }
static void wr(uint8_t *p, uint32_t v, int n) { while (n--) *p++ = (uint8_t)(v >> (8 * n)); }

void arisr_open(arisr_t *a, const arisr_io_t *io, void *ctx)
{
    memset(a, 0, sizeof *a);
    a->io = *io; a->ctx = ctx; a->timeout_ms = 2000; a->fd = -1;
}
void arisr_on_message(arisr_t *a, arisr_message_cb cb, void *u) { a->on_message = cb; a->message_user = u; }
void arisr_on_result(arisr_t *a, arisr_result_cb cb, void *u) { a->on_result = cb; a->result_user = u; }
void arisr_on_key(arisr_t *a, arisr_key_cb cb, void *u) { a->on_key = cb; a->key_user = u; }

/* One frame arrived: payload in buf + 3, length len. */
static void dispatch(arisr_t *a)
{
    const uint8_t *p = a->buf + 3;
    uint16_t n = a->type == T_TYPED ? 21 : 19;
    if ((a->type == T_MESSAGE || a->type == T_TYPED) && a->len >= n) {
        if (!a->on_message) return;
        arisr_message_t m = { .net = p[0], .authenticated = p[1] != 0, .hops = p[2], .data = p + n, .len = (uint16_t)(a->len - n) };
        if (n == 21) { m.typed = true; m.type = (uint16_t)rd(p + 19, 2); }
        memcpy(m.origin_net, p + 3, 4); memcpy(m.origin, p + 7, 6); memcpy(m.dest, p + 13, 6);
        a->on_message(a->message_user, &m);
    } else if (a->type == T_RESULT && a->len == 3) {
        if (a->on_result) a->on_result(a->result_user, (int)rd(p, 2), p[2] != 0);
    } else if (a->type == T_KEY && a->len == 7) {
        if (a->on_key) a->on_key(a->key_user, p, p[6]);
    } else if (a->waiting) {
        if (a->type == T_ERROR && a->len == 2 && p[0] == a->want) { a->got_error = p[1] ? p[1] : 1; a->replied = true; }
        else if (a->type == (a->want | 0x80) || (a->type == T_OK && a->len == 1 && p[0] == a->want)) a->replied = true;
    }
}

static void feed(arisr_t *a, uint8_t b)
{
    if (a->st == 0) { if (b == SOF) { a->st = 1; a->at = 0; } return; }
    a->buf[a->at++] = b;
    if (a->st == 1 && a->at == 3) {
        uint32_t l = rd(a->buf, 2);
        if (l < 1 || l - 1 > ARISR_HOST_MAX) { a->st = 0; return; }
        a->len = (uint16_t)(l - 1); a->type = a->buf[2]; a->st = 2;
    } else if (a->st == 2 && a->at == a->len + 5) {
        a->st = 0;
        if (crc16(0xFFFF, a->buf, (size_t)a->len + 3) == rd(a->buf + a->len + 3, 2)) dispatch(a);
    }
}

/* Nothing more came for a while: what looks like a frame is half of one, but there may be whole ones behind its head */
static void quiet(arisr_t *a)
{
    size_t n = a->at, i = 0;
    a->st = 0;
    while (i + 6 <= n && !(a->waiting && a->replied)) {
        const uint8_t *f = a->buf + i + 1;
        size_t l = rd(f, 2);
        if (f[-1] != SOF || l < 1 || l - 1 > ARISR_HOST_MAX || i + l + 5 > n || crc16(0xFFFF, f, l + 2) != rd(f + l + 2, 2)) { i++; continue; }
        a->len = (uint16_t)(l - 1); a->type = f[2];
        memmove(a->buf, f, l + 4);
        i += l + 5;
        dispatch(a);
    }
}

/* Reads byte by byte while waiting, so that a reply stays in buf until the caller used it. */
static int step(arisr_t *a)
{
    uint8_t b;
    int n = a->io.read(a->ctx, &b, 1);
    if (n < 0) return ARISR_E_IO;
    if (n == 0) {
        if (a->st && a->io.millis(a->ctx) - a->last > 300) quiet(a);
        if (a->io.idle) a->io.idle(a->ctx);
        return 0;
    }
    a->last = a->io.millis(a->ctx);
    feed(a, b);
    return 1;
}

int arisr_poll(arisr_t *a, uint32_t ms)
{
    uint32_t t = a->io.millis(a->ctx);
    int r;
    do { while ((r = step(a)) > 0) { } if (r < 0) return r; } while (a->io.millis(a->ctx) - t < ms);
    return 0;
}

static int put(arisr_t *a, uint16_t *crc, const void *d, size_t n)
{
    if (!n) return 0;
    *crc = crc16(*crc, d, n);
    return a->io.write(a->ctx, d, n) < 0 ? ARISR_E_IO : 0;
}

/* Sends head + body and waits for the answer. Must not be called from a callback. */
static int request(arisr_t *a, uint8_t type, const uint8_t *head, size_t nh, const void *mid, size_t nm, const void *body, size_t nb)
{
    uint8_t h[4] = { SOF, 0, 0, type }, c[2];
    size_t n = nh + nm + nb;
    uint16_t crc = 0xFFFF;
    int r;
    if (n > ARISR_HOST_MAX) return ARISR_E_SIZE;
    if (a->waiting) return ARISR_E_REPLY;
    wr(h + 1, (uint32_t)n + 1, 2);
    if (a->io.write(a->ctx, h, 1) < 0 || put(a, &crc, h + 1, 3) || put(a, &crc, head, nh) || put(a, &crc, mid, nm) || put(a, &crc, body, nb)) return ARISR_E_IO;
    wr(c, crc, 2);
    if (a->io.write(a->ctx, c, 2) < 0) return ARISR_E_IO;
    a->want = type; a->waiting = 1; a->replied = false; a->got_error = 0;
    for (uint32_t t = a->io.millis(a->ctx); !a->replied; ) {
        if ((r = step(a)) < 0) { a->waiting = 0; return r; }
        if (a->io.millis(a->ctx) - t > a->timeout_ms) { a->waiting = 0; return ARISR_E_TIMEOUT; }
    }
    a->waiting = 0;
    return a->got_error ? -(int)a->got_error : 0;
}

int arisr_get_info(arisr_t *a, arisr_info_t *i)
{
    int r = request(a, T_INFO, NULL, 0, NULL, 0, NULL, 0);
    const uint8_t *p = a->buf + 3;
    if (r) return r;
    if (a->len < 23) return ARISR_E_REPLY;
    memset(i, 0, sizeof *i);
    i->board = p[0]; i->state = p[1]; i->protocol = p[2]; i->role = p[3]; memcpy(i->mac, p + 4, 6);
    i->region = p[10]; i->sf = p[11]; i->freq_hz = rd(p + 12, 4); i->bw_hz = rd(p + 16, 4); i->radios = p[20]; i->max_msg = (uint16_t)rd(p + 21, 2);
    size_t v = a->len - 23u;
    memcpy(i->version, p + 23, v < sizeof i->version ? v : sizeof i->version - 1);
    return 0;
}

int arisr_set(arisr_t *a, uint8_t id, const void *v, uint8_t n) { uint8_t h[2] = { id, n }; return request(a, T_SET, h, 2, v, n, NULL, 0); }

int arisr_set_network(arisr_t *a, int index, const uint8_t id[4], const uint8_t key[16], uint32_t unix_time)
{
    uint8_t b[28] = { (uint8_t)(ARISR_CFG_NET_A + index), (uint8_t)(key ? 20 : 4) };
    size_t n = 6;
    if (index < 0 || index > 1) return ARISR_E_SIZE;
    memcpy(b + 2, id, 4);
    if (key) { memcpy(b + n, key, 16); n += 16; }
    /* 4 per second since 2026: beyond what a network can use */
    if (unix_time > 1767225600u) { b[n++] = ARISR_CFG_COUNTER; b[n++] = 4; wr(b + n, (unix_time - 1767225600u) * 4u, 4); n += 4; }
    return request(a, T_SET, b, n, NULL, 0, NULL, 0);
}

int arisr_save(arisr_t *a) { return request(a, T_SAVE, NULL, 0, NULL, 0, NULL, 0); }

static int handle(arisr_t *a, int r) { return r ? r : a->len == 2 ? (int)rd(a->buf + 3, 2) : ARISR_E_REPLY; }

int arisr_send_multi(arisr_t *a, uint8_t net, const uint8_t (*macs)[6], uint8_t n, const void *d, size_t len, uint8_t flags)
{
    uint8_t h[3] = { flags, net, n };
    return handle(a, request(a, T_SEND, h, 3, macs, (size_t)n * 6, d, len));
}
int arisr_send(arisr_t *a, uint8_t net, const uint8_t mac[6], const void *d, size_t len, uint8_t flags)
{
    uint8_t all[1][6];
    if (mac) memcpy(all[0], mac, 6); else memset(all[0], 0xFF, 6);
    return arisr_send_multi(a, net, (const uint8_t (*)[6])all, 1, d, len, flags);
}
int arisr_send_typed(arisr_t *a, uint8_t net, const uint8_t mac[6], uint16_t type, const void *d, size_t len, uint8_t flags)
{
    uint8_t h[11] = { flags | 8, net, 1 };
    if (mac) memcpy(h + 3, mac, 6); else memset(h + 3, 0xFF, 6);
    wr(h + 9, type, 2);
    return handle(a, request(a, T_SEND, h, sizeof h, NULL, 0, d, len));
}
int arisr_send_courier(arisr_t *a, uint8_t net, const uint8_t dst_net[4], const uint8_t mac[6], const void *d, size_t len)
{
    uint8_t h[11] = { net };
    memcpy(h + 1, dst_net, 4); memcpy(h + 5, mac, 6);
    return handle(a, request(a, T_COURIER, h, 11, NULL, 0, d, len));
}

int arisr_set_key(arisr_t *a, uint8_t net, const uint8_t mac[6], const uint8_t admin[16], const uint8_t key[16], uint64_t t)
{
    uint8_t b[45];
    memcpy(b, mac, 6); memcpy(b + 6, admin, 16);
    wr(b + 22, (uint32_t)(t >> 32), 2); wr(b + 24, (uint32_t)t, 4);
    b[28] = net; memcpy(b + 29, key, 16);
    return handle(a, request(a, T_SET_KEY, b, sizeof b, NULL, 0, NULL, 0));
}
int arisr_use_key(arisr_t *a, uint8_t net) { return request(a, T_USE_KEY, &net, 1, NULL, 0, NULL, 0); }

int arisr_get_peers(arisr_t *a, arisr_node_info_t *out, int max)
{
    int n = 0, r = request(a, T_PEERS, NULL, 0, NULL, 0, NULL, 0);
    if (r) return r;
    for (const uint8_t *p = a->buf + 3; n < max && (n + 1) * 29 <= a->len; p += 29, n++) {
        arisr_node_info_t *q = &out[n];
        q->net = p[0]; q->reachable = p[1] & 1; q->neighbour = p[1] >> 1 & 1; q->authenticated = p[1] >> 2 & 1; q->role = p[2]; q->metric = p[3];
        q->snr = (int8_t)p[4]; q->rssi = (int16_t)rd(p + 5, 2); q->srtt_ms = (uint16_t)rd(p + 7, 2);
        memcpy(q->mac, p + 9, 6); memcpy(q->next, p + 15, 6); q->lat_e7 = (int32_t)rd(p + 21, 4); q->lon_e7 = (int32_t)rd(p + 25, 4);
    }
    return n;
}

/* ---- ARIS Data: quantity(1), size - 1 (3 bits) and channel (5 bits), value in two's complement, big endian ---- */
size_t arisr_put(uint8_t *b, size_t max, size_t n, uint8_t quantity, uint8_t channel, int64_t v)
{
    uint8_t size = 1;
    while (size < 8 && (v < -((int64_t)1 << (8 * size - 1)) || v >= (int64_t)1 << (8 * size - 1))) size++;
    if (quantity == ARISR_POSITION) size = 8;
    if (channel > 31 || n > max || max - n < (size_t)size + 2) return n;
    b[n++] = quantity;
    b[n++] = (uint8_t)((size - 1) << 5 | channel);
    for (int i = size - 1; i >= 0; i--) b[n++] = (uint8_t)((uint64_t)v >> (8 * i));
    return n;
}

int64_t arisr_position(int32_t lat, int32_t lon) { return (int64_t)((uint64_t)(uint32_t)lat << 32 | (uint32_t)lon); }

bool arisr_next(const uint8_t *d, size_t len, size_t *at, uint8_t *quantity, uint8_t *channel, int64_t *value)
{
    if (*at > len || len - *at < 3) return false;
    const uint8_t *p = d + *at;
    size_t size = (size_t)(p[1] >> 5) + 1;
    if (len - *at < size + 2) return false;
    uint64_t v = p[2] & 0x80 ? ~(uint64_t)0 : 0;
    for (size_t i = 0; i < size; i++) v = v << 8 | p[2 + i];
    *quantity = p[0]; *channel = p[1] & 31; *value = (int64_t)v;
    *at += size + 2;
    return true;
}
