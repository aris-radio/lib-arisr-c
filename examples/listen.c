/* ./listen /dev/ttyUSB0 [mac text]    prints what arrives and optionally sends a reliable message */
#include <stdio.h>
#include <string.h>
#include "arisr.h"

static void message(void *u, const arisr_message_t *m)
{
    (void)u;
    printf("%02x:%02x:%02x:%02x:%02x:%02x%s: %.*s\n", m->origin[0], m->origin[1], m->origin[2], m->origin[3], m->origin[4], m->origin[5],
           m->authenticated ? "" : " (unauthenticated)", m->len, (const char *)m->data);
    fflush(stdout);
}
static void result(void *u, int h, bool ok) { (void)u; printf("message %d: %s\n", h, ok ? "delivered" : "lost"); fflush(stdout); }

int main(int argc, char **argv)
{
    static arisr_t a;
    arisr_info_t i;
    int r;
    if (argc < 2 || (r = arisr_open_serial(&a, argv[1], 115200)) < 0) { fprintf(stderr, "cannot open the port\n"); return 1; }
    arisr_on_message(&a, message, NULL);
    arisr_on_result(&a, result, NULL);
    if ((r = arisr_get_info(&a, &i)) < 0) { fprintf(stderr, "no answer (%d)\n", r); return 1; }
    printf("firmware %s, state %d, %.3f MHz SF%d\n", i.version, i.state, i.freq_hz / 1e6, i.sf);
    if (argc == 4) {
        unsigned v[6];
        uint8_t mac[6];
        if (sscanf(argv[2], "%x:%x:%x:%x:%x:%x", v, v + 1, v + 2, v + 3, v + 4, v + 5) != 6) return 2;
        for (int k = 0; k < 6; k++) mac[k] = (uint8_t)v[k];
        if ((r = arisr_send(&a, 0, mac, argv[3], strlen(argv[3]), ARISR_RELIABLE)) < 0) fprintf(stderr, "refused (%d)\n", r);
    }
    while ((r = arisr_poll(&a, 1000)) == 0) { }
    return 1;
}
