/*
 * Copyright (C) 2025-2026 - ARIS Alliance
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
/* Serial port of Linux, macOS, BSD and Windows. DTR and RTS stay released: they drive RESET and BOOT0. */
#if defined(__unix__) || defined(__APPLE__)
#define _DEFAULT_SOURCE
#define _DARWIN_C_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <sys/ioctl.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>
#include "arisr.h"

static int s_read(void *c, uint8_t *b, size_t n)
{
    ssize_t r = read(((arisr_t *)c)->fd, b, n);
    return r >= 0 ? (int)r : errno == EAGAIN || errno == EINTR ? 0 : -1;
}
static int s_write(void *c, const uint8_t *b, size_t n)
{
    arisr_t *a = c;
    while (n) {
        ssize_t r = write(a->fd, b, n);
        if (r > 0) { b += r; n -= (size_t)r; continue; }
        if (r < 0 && errno != EAGAIN && errno != EINTR) return -1;
        struct pollfd p = { a->fd, POLLOUT, 0 };
        if (poll(&p, 1, 2000) == 0) return -1;
    }
    return 0;
}
static uint32_t s_millis(void *c) { (void)c; struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint32_t)(t.tv_sec * 1000 + t.tv_nsec / 1000000); }
static void s_idle(void *c) { struct pollfd p = { ((arisr_t *)c)->fd, POLLIN, 0 }; poll(&p, 1, 5); }

int arisr_open_serial(arisr_t *a, const char *port, uint32_t baud)
{
    static const arisr_io_t io = { s_read, s_write, s_millis, s_idle };
    speed_t s;
    struct termios t;
    switch (baud) { case 9600: s = B9600; break; case 57600: s = B57600; break; case 115200: s = B115200; break; case 230400: s = B230400; break; default: return ARISR_E_SIZE; }
    int fd = open(port, O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (fd < 0) return ARISR_E_IO;
    if (tcgetattr(fd, &t)) { close(fd); return ARISR_E_IO; }
    cfmakeraw(&t);
    t.c_cflag |= CLOCAL | CREAD;
    t.c_cflag &= ~(tcflag_t)(CSTOPB | HUPCL);
    t.c_cc[VMIN] = 0; t.c_cc[VTIME] = 0;
    cfsetispeed(&t, s); cfsetospeed(&t, s);
    if (tcsetattr(fd, TCSANOW, &t)) { close(fd); return ARISR_E_IO; }
    int lines = TIOCM_DTR | TIOCM_RTS;
    ioctl(fd, TIOCMBIC, &lines);                                /* a pseudo-terminal has none: ignored */
    tcflush(fd, TCIOFLUSH);
    arisr_open(a, &io, a);
    a->fd = fd;
    return 0;
}
void arisr_close_serial(arisr_t *a) { if (a->fd >= 0) close(a->fd); a->fd = -1; }

#elif defined(_WIN32)
#include <windows.h>
#include <io.h>
#include <fcntl.h>
#include <stdio.h>
#include "arisr.h"

static HANDLE port_of(void *c) { return (HANDLE)_get_osfhandle(((arisr_t *)c)->fd); }
static int s_read(void *c, uint8_t *b, size_t n) { DWORD r = 0; return ReadFile(port_of(c), b, (DWORD)n, &r, NULL) ? (int)r : -1; }
static int s_write(void *c, const uint8_t *b, size_t n) { DWORD r = 0; return WriteFile(port_of(c), b, (DWORD)n, &r, NULL) && r == n ? 0 : -1; }
static uint32_t s_millis(void *c) { (void)c; return GetTickCount(); }

int arisr_open_serial(arisr_t *a, const char *port, uint32_t baud)
{
    static const arisr_io_t io = { s_read, s_write, s_millis, NULL };
    char name[64];
    snprintf(name, sizeof name, "\\\\.\\%s", port);
    HANDLE h = CreateFileA(name, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) return ARISR_E_IO;
    DCB d = { .DCBlength = sizeof d };
    COMMTIMEOUTS t = { .ReadIntervalTimeout = MAXDWORD, .ReadTotalTimeoutMultiplier = MAXDWORD, .ReadTotalTimeoutConstant = 5, .WriteTotalTimeoutConstant = 2000 };
    GetCommState(h, &d);
    d.BaudRate = baud; d.ByteSize = 8; d.Parity = NOPARITY; d.StopBits = ONESTOPBIT; d.fBinary = TRUE;
    d.fDtrControl = DTR_CONTROL_DISABLE; d.fRtsControl = RTS_CONTROL_DISABLE; d.fOutxCtsFlow = d.fOutxDsrFlow = d.fOutX = d.fInX = FALSE;
    if (!SetCommState(h, &d) || !SetCommTimeouts(h, &t)) { CloseHandle(h); return ARISR_E_IO; }
    arisr_open(a, &io, a);
    a->fd = _open_osfhandle((intptr_t)h, _O_BINARY | _O_RDWR);
    return 0;
}
void arisr_close_serial(arisr_t *a) { if (a->fd >= 0) _close(a->fd); a->fd = -1; }
#endif
