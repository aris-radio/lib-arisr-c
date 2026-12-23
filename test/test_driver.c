/*
 * Copyright (C) 2025-2026 - ARIS Alliance
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "arisr.h"
#define CHECK(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); exit(1); } } while (0)

static uint8_t in[8192], out[8192];
static size_t in_n, in_at, out_n;
static uint32_t ms;
static int r_(void *c, uint8_t *b, size_t n) { (void)c; if (!n || in_at == in_n) return 0; *b = in[in_at++]; return 1; }
static int w_(void *c, const uint8_t *b, size_t n) { (void)c; memcpy(out + out_n, b, n); out_n += n; return 0; }
static uint32_t t_(void *c) { (void)c; return ms++; }
static const arisr_io_t io = { r_, w_, t_, NULL };

static uint16_t crc(const uint8_t *d, size_t n) { uint16_t c = 0xFFFF; while (n--) { c ^= (uint16_t)(*d++ << 8); for (int i = 0; i < 8; i++) c = (uint16_t)(c & 0x8000 ? c << 1 ^ 0x1021 : c << 1); } return c; }
static void say(uint8_t type, const void *d, size_t n)
{
    uint8_t *p = in + in_n;
    p[0] = 0xA5; p[1] = (uint8_t)((n + 1) >> 8); p[2] = (uint8_t)(n + 1); p[3] = type;
    if (n) memcpy(p + 4, d, n);
    uint16_t c = crc(p + 1, n + 3);
    p[n + 4] = (uint8_t)(c >> 8); p[n + 5] = (uint8_t)c;
    in_n += n + 6;
}
static int count, handle_seen, len_seen;
static void msg(void *u, const arisr_message_t *m) { (void)u; count++; len_seen = m->len; }
static void res(void *u, int h, bool ok) { (void)u; handle_seen = ok ? h : -h; }

static int key_err = -1;
static void on_key(void *u, const uint8_t mac[6], uint8_t e) { (void)u; if (mac[5] == 6) key_err = e; }

int main(void)
{
    static arisr_t a;
    uint8_t m[19 + 5] = { 0, 1, 2, 'A', 'R', 'I', 'S' };
    CHECK(crc((const uint8_t *)"123456789", 9) == 0x29B1);
    arisr_open(&a, &io, NULL); arisr_on_message(&a, msg, NULL); arisr_on_result(&a, res, NULL);
    CHECK(arisr_get_info(&a, &(arisr_info_t){ 0 }) == ARISR_E_TIMEOUT);
    CHECK(out_n == 6 && !memcmp(out, "\xA5\x00\x01\x01", 4) && crc(out + 1, 3) == (out[4] << 8 | out[5]));

    say(0xC0, m, sizeof m);                                       /* a message in front of the answer */
    in[in_n++] = 0; in[in_n++] = 7;                               /* filler of the SPI bus and noise */
    say(0x90, "\x01\x02", 2);
    CHECK(arisr_send(&a, 0, NULL, "hi", 2, 0) == 0x102 && count == 1 && len_seen == 5);
    say(0xF1, "\x10\x11", 2);
    CHECK(arisr_send(&a, 0, NULL, "hi", 2, 0) == -17);
    say(0xC1, "\x01\x02\x01", 3);
    CHECK(arisr_poll(&a, 5) == 0 && handle_seen == 0x102);
    uint8_t k1[16] = { 1 }, k2[16] = { 2 }, mac[6] = { 2, 0, 0, 0, 0, 6 };
    arisr_on_key(&a, on_key, NULL);
    out_n = 0;
    say(0x92, "\x00\x09", 2);
    CHECK(arisr_set_key(&a, 1, mac, k1, k2, 0x19A0B0C0D0Eull) == 9 && out_n == 51 && out[3] == 0x12);
    CHECK(!memcmp(out + 4, mac, 6) && !memcmp(out + 10, k1, 16) && !memcmp(out + 26, "\x01\x9A\x0B\x0C\x0D\x0E\x01", 7) && !memcmp(out + 33, k2, 16));
    memcpy(m, mac, 6); m[6] = 0; say(0xC5, m, 7);
    say(0xF0, "\x13", 1);
    CHECK(arisr_use_key(&a, 1) == 0 && key_err == 0);
    CHECK(arisr_send(&a, 0, NULL, out, ARISR_HOST_MAX, 0) == ARISR_E_SIZE);
    size_t before = in_n; say(0xC0, m, sizeof m); in[before + 9] ^= 1;   /* damaged: ignored */
    say(0xC0, m, sizeof m);
    CHECK(arisr_poll(&a, 5) == 0 && count == 2);
    srand(1);
    for (int k = 0; k < 2000; k++) { in_n = in_at = 0; while (in_n < 200) in[in_n++] = (uint8_t)(rand() % 3 ? rand() : 0xA5); CHECK(arisr_poll(&a, 2) == 0); }
    printf("driver tests passed\n");
    return 0;
}
