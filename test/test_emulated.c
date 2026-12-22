/*
 * Copyright (C) 2025-2026 - ARIS Alliance
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
/* The C driver against two emulated boards (firmware-core/emulation), over TCP. */
#include <arpa/inet.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#include "arisr.h"
#define CHECK(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); exit(1); } } while (0)

static int t_read(void *c, uint8_t *b, size_t n) { ssize_t r = recv(*(int *)c, b, n, MSG_DONTWAIT); return r > 0 ? (int)r : r == 0 ? -1 : 0; }
static int t_write(void *c, const uint8_t *b, size_t n) { return send(*(int *)c, b, n, 0) == (ssize_t)n ? 0 : -1; }
static uint32_t t_ms(void *c) { (void)c; struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint32_t)(t.tv_sec * 1000 + t.tv_nsec / 1000000); }
static void t_idle(void *c) { struct pollfd p = { *(int *)c, POLLIN, 0 }; poll(&p, 1, 5); }
static const arisr_io_t io = { t_read, t_write, t_ms, t_idle };

static int got_len, got_ok = -1, got_handle;
static uint8_t got[2048];
static void on_message(void *u, const arisr_message_t *m) { (void)u; CHECK(m->authenticated); got_len = m->len; memcpy(got, m->data, m->len); }
static void on_result(void *u, int h, bool ok) { (void)u; got_handle = h; got_ok = ok; }

int main(void)
{
    static arisr_t m[2];
    static int fd[2];
    arisr_info_t i[2];
    static uint8_t big[1200];
    const uint8_t key[16] = { 9, 8, 7 }, region = ARISR_REGION_KR920, hello[2] = { 0, 5 }, bad = 99;
    for (int k = 0; k < 2; k++) {
        struct sockaddr_in a = { .sin_family = AF_INET, .sin_port = htons((uint16_t)(3401 + k)), .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
        fd[k] = socket(AF_INET, SOCK_STREAM, 0);
        CHECK(connect(fd[k], (struct sockaddr *)&a, sizeof a) == 0);
        arisr_open(&m[k], &io, &fd[k]);
        m[k].timeout_ms = 8000;
        CHECK(arisr_set(&m[k], ARISR_CFG_SF, &bad, 1) == -6);           /* the reason of the module arrives */
        CHECK(arisr_set(&m[k], ARISR_CFG_REGION, &region, 1) == 0);
        CHECK(arisr_set(&m[k], ARISR_CFG_HELLO_S, hello, 2) == 0);
        CHECK(arisr_set_network(&m[k], 0, (const uint8_t *)"CTST", key, (uint32_t)time(NULL)) == 0);
        CHECK(arisr_save(&m[k]) == 0);
    }
    for (int k = 0; k < 2; k++) {
        m[k].timeout_ms = 1000;
        int r = -1;
        for (int t = 0; t < 30 && (r != 0 || i[k].state != ARISR_RUNNING); t++) { arisr_poll(&m[k], 300); r = arisr_get_info(&m[k], &i[k]); }
        CHECK(r == 0 && i[k].state == ARISR_RUNNING && i[k].protocol == 3 && !strcmp(i[k].version, "2.0.0"));
    }
    arisr_node_info_t p[4];
    int n = 0;
    for (int t = 0; t < 60 && !(n > 0 && p[0].reachable); t++) { arisr_poll(&m[0], 300); n = arisr_get_peers(&m[0], p, 4); }
    CHECK(n == 1 && !memcmp(p[0].mac, i[1].mac, 6) && p[0].rssi == -60 && p[0].snr == 9);
    for (size_t k = 0; k < sizeof big; k++) big[k] = (uint8_t)(k * 31 + 5);
    arisr_on_result(&m[0], on_result, NULL);
    arisr_on_message(&m[1], on_message, NULL);
    int h = arisr_send(&m[0], 0, i[1].mac, big, sizeof big, ARISR_RELIABLE);
    CHECK(h >= 0);
    for (int t = 0; t < 100 && (got_ok < 0 || !got_len); t++) { CHECK(!arisr_poll(&m[0], 100)); CHECK(!arisr_poll(&m[1], 100)); }
    CHECK(got_ok == 1 && got_handle == h && got_len == (int)sizeof big && !memcmp(got, big, sizeof big));
    printf("C driver: provisioning, discovery and 1200 bytes acknowledged between two emulated boards\n");
    return 0;
}
