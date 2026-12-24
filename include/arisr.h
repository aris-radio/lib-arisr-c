/*
 * Copyright (C) 2025-2026 - ARIS Alliance
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
/**
 * @file arisr.h
 * @brief Host driver of an ARISR module (serial or SPI). C99, no dynamic memory, no threads.
 *
 *     arisr_t a;
 *     arisr_open_serial(&a, "/dev/ttyUSB0", 115200);         // or arisr_open() with your own io
 *     arisr_on_message(&a, print, NULL);
 *     int h = arisr_send(&a, 0, mac, "hello", 5, ARISR_RELIABLE);
 *     for (;;) arisr_poll(&a, 100);
 */
#ifndef ARISR_H
#define ARISR_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

#ifndef ARISR_HOST_MAX
#define ARISR_HOST_MAX 2112            /* biggest payload of a frame. Lower it on a small microcontroller */
#endif

typedef struct {
    int      (*read)(void *ctx, uint8_t *buf, size_t max);          /* bytes read, 0 = none now, < 0 = broken */
    int      (*write)(void *ctx, const uint8_t *buf, size_t len);   /* writes everything, < 0 = broken */
    uint32_t (*millis)(void *ctx);
    void     (*idle)(void *ctx);                                    /* optional: called while waiting */
} arisr_io_t;

/* Negative results. Between -1 and -99: error code of the module (lib_arisr_err.h of lib-protoarisr-c). */
enum { ARISR_E_IO = -100, ARISR_E_TIMEOUT = -101, ARISR_E_SIZE = -102, ARISR_E_REPLY = -103 };
enum { ARISR_RELIABLE = 1, ARISR_URGENT = 2 };
enum { ARISR_LORA, ARISR_FSK50 /* 50 kbit/s: faster, nearer. The same in the whole network */ };
enum { ARISR_RUNNING, ARISR_UNPROVISIONED, ARISR_NO_RADIO };
enum { ARISR_NODE, ARISR_RELAY, ARISR_REPEATER, ARISR_COURIER };
enum { ARISR_REGION_EU868, ARISR_REGION_EU433, ARISR_REGION_US915, ARISR_REGION_AU915, ARISR_REGION_AS923, ARISR_REGION_IN865, ARISR_REGION_KR920,
       ARISR_REGION_EU869 /* 869.525 MHz, 10 % of the time: from firmware 2.4 */ };
enum { ARISR_CFG_ROLE = 1, ARISR_CFG_RELAY, ARISR_CFG_LEGACY, ARISR_CFG_REGION, ARISR_CFG_SF, ARISR_CFG_POWER, ARISR_CFG_HELLO_S,
       ARISR_CFG_POSITION, ARISR_CFG_MAC, ARISR_CFG_NET_A, ARISR_CFG_NET_B, ARISR_CFG_FREQ_A, ARISR_CFG_FREQ_B, ARISR_CFG_COUNTER,
       ARISR_CFG_ADMIN /* key of 16 bytes that lets the owner change its network key by radio */, ARISR_CFG_RADIO,
       ARISR_CFG_RADIO_B, ARISR_CFG_REGION_B, ARISR_CFG_SF_B /* of the second radio, which carries network B. Without a value, like the first */ };

typedef struct {
    uint8_t  board, state, protocol, role, mac[6], region, sf, radios;
    uint32_t freq_hz, bw_hz;
    uint16_t max_msg;
    char     version[16];
} arisr_info_t;

typedef struct {
    uint8_t net, hops, origin[6], dest[6], origin_net[4];
    bool    authenticated;             /* false: public network or legacy chunk. Do not trust it */
    bool    typed;                     /* sent with arisr_send_typed(): type says how to read data */
    uint16_t type;                     /* ARISR_MEASURES, ARISR_COMMANDS or the one of a maker, from 0x0100 */
    const uint8_t *data;               /* valid during the callback */
    uint16_t len;
} arisr_message_t;

typedef struct {
    uint8_t net, role, metric, mac[6], next[6];
    bool    reachable, neighbour, authenticated;
    int8_t  snr;
    int16_t rssi;
    uint16_t srtt_ms;
    int32_t lat_e7, lon_e7;
} arisr_node_info_t;

typedef void (*arisr_message_cb)(void *user, const arisr_message_t *m);
typedef void (*arisr_result_cb)(void *user, int handle, bool delivered);
/** error 0: that module has stored the next key. */
typedef void (*arisr_key_cb)(void *user, const uint8_t mac[6], uint8_t error);

typedef struct {
    arisr_io_t io;
    void *ctx;
    arisr_message_cb on_message; void *message_user;
    arisr_result_cb  on_result;  void *result_user;
    arisr_key_cb     on_key;     void *key_user;
    uint32_t timeout_ms;               /* of a command, 2000 by default */
    /* private */
    uint8_t  st, want, got_error, waiting;
    uint16_t len, at;
    uint32_t last;                     /* when the last byte arrived */
    int      fd;
    uint8_t  buf[ARISR_HOST_MAX + 6];
    uint8_t  type;
    bool     replied;
} arisr_t;

void arisr_open(arisr_t *a, const arisr_io_t *io, void *ctx);
void arisr_on_message(arisr_t *a, arisr_message_cb cb, void *user);
void arisr_on_result(arisr_t *a, arisr_result_cb cb, void *user);
void arisr_on_key(arisr_t *a, arisr_key_cb cb, void *user);

int arisr_get_info(arisr_t *a, arisr_info_t *info);
/** One configuration item. It takes effect with arisr_save(), which restarts the module. */
int arisr_set(arisr_t *a, uint8_t id, const void *value, uint8_t len);
/** key NULL = public network. index 0 or 1. Also raises the frame counter from the wall clock:
 *  unix_time = seconds since 1970, 0 if the host has no clock (then never reuse a key on a wiped module). */
int arisr_set_network(arisr_t *a, int index, const uint8_t id[4], const uint8_t key[16], uint32_t unix_time);
int arisr_save(arisr_t *a);
/** Handle >= 0, reported later through on_result if ARISR_RELIABLE. mac NULL = broadcast. */
int arisr_send(arisr_t *a, uint8_t net, const uint8_t mac[6], const void *data, size_t len, uint8_t flags);
int arisr_send_multi(arisr_t *a, uint8_t net, const uint8_t (*macs)[6], uint8_t n, const void *data, size_t len, uint8_t flags);
int arisr_send_typed(arisr_t *a, uint8_t net, const uint8_t mac[6], uint16_t type, const void *data, size_t len, uint8_t flags);
int arisr_send_courier(arisr_t *a, uint8_t net, const uint8_t dst_net[4], const uint8_t mac[6], const void *data, size_t len);
/**
 * Change of the network key without visiting the modules: arisr_set_key() for each one of them, one at a time, and also for this one
 * with its own MAC; when all have answered through on_key, arisr_use_key(). A module without the next key is left out.
 * unix_ms = milliseconds since 1970: it must be greater than in any previous order.
 */
int arisr_set_key(arisr_t *a, uint8_t net, const uint8_t mac[6], const uint8_t admin_key[16], const uint8_t key[16], uint64_t unix_ms);
int arisr_use_key(arisr_t *a, uint8_t net);
/** Fills up to max entries, returns how many. */
int arisr_get_peers(arisr_t *a, arisr_node_info_t *out, int max);
/** Attends to the module during ms milliseconds. 0 or a negative error. */
int arisr_poll(arisr_t *a, uint32_t ms);

/* ARIS Data: measurements that devices of different makers understand. The whole table is in the documentation.
 *
 *     uint8_t b[32]; size_t n = 0;
 *     n = arisr_put(b, sizeof b, n, ARISR_TEMPERATURE, 0, 2150);       // hundredths of a degree
 *     n = arisr_put(b, sizeof b, n, ARISR_BATTERY, 0, 80);
 *     arisr_send_typed(&a, 0, NULL, ARISR_MEASURES, b, n, 0);
 */
enum { ARISR_MEASURES = 1, ARISR_COMMANDS = 2 };
enum { ARISR_TEMPERATURE = 1 /* 0.01 C */, ARISR_HUMIDITY /* 0.01 % */, ARISR_PRESSURE /* Pa */, ARISR_BATTERY /* % */, ARISR_VOLTAGE /* mV */,
       ARISR_CURRENT /* mA */, ARISR_POWER /* mW */, ARISR_ENERGY /* Wh */, ARISR_ILLUMINANCE /* lx */, ARISR_CO2 /* ppm */, ARISR_PM2_5 /* 0.1 ug/m3 */,
       ARISR_PM10 /* 0.1 ug/m3 */, ARISR_SOIL_MOISTURE /* 0.01 % */, ARISR_DISTANCE /* mm */, ARISR_SPEED /* cm/s */, ARISR_DIRECTION /* 0.1 deg */,
       ARISR_RAIN /* 0.1 mm */, ARISR_WEIGHT /* g */, ARISR_VOLUME /* litres */, ARISR_FLOW /* 0.01 L/min */, ARISR_SOUND /* 0.1 dB */, ARISR_PH /* 0.01 */,
       ARISR_CONDUCTIVITY /* uS/cm */, ARISR_ACCELERATION /* mm/s2 */, ARISR_SWITCH = 32, ARISR_OPEN, ARISR_MOTION, ARISR_LEAK, ARISR_SMOKE, ARISR_ALARM,
       ARISR_PRESSES, ARISR_LEVEL /* % */, ARISR_POSITION = 48 /* latitude << 32 | longitude, 1e-7 deg */, ARISR_ALTITUDE /* cm */, ARISR_UPTIME /* s */,
       ARISR_TIME /* s since 1970 */, ARISR_PRIVATE = 0xC0 /* from here on, what each maker decides */ };
/** Adds a quantity after the first n bytes and returns the new length, or n if it does not fit. channel 0 to 31. */
size_t arisr_put(uint8_t *buf, size_t max, size_t n, uint8_t quantity, uint8_t channel, int64_t value);
int64_t arisr_position(int32_t lat_e7, int32_t lon_e7);
/** Reads the quantity at *at and moves on. False at the end, or if the data is cut. Skip the quantities you do not know. */
bool arisr_next(const uint8_t *data, size_t len, size_t *at, uint8_t *quantity, uint8_t *channel, int64_t *value);

#if defined(__unix__) || defined(__APPLE__) || defined(_WIN32)
int  arisr_open_serial(arisr_t *a, const char *port, uint32_t baud);
void arisr_close_serial(arisr_t *a);
#endif
#ifdef __cplusplus
}
#endif
#endif
