// SPDX-License-Identifier: GPL-3.0-only
// Android ARM64 only. Plain fixture bytes only enter and leave the public SDK API.
#include <arpa/inet.h>
#include <dlfcn.h>
#include <ifaddrs.h>
#include <jni.h>
#include <net/if.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/random.h>
#include <unistd.h>

typedef struct { uint32_t length; const uint8_t *bytes; } Message;
typedef void (*Receiver)(int, int, const Message *);
typedef int (*Open)(const struct sockaddr_in *, uint32_t, const uint8_t *, uint32_t, Receiver);
typedef int (*Send)(int, const uint8_t *, size_t, int);
typedef void (*Close)(int);
_Static_assert(offsetof(Message, bytes) == 8 && sizeof(struct sockaddr_in) == 16, "arm64");
enum { RECEIVED=1, SENT=2, SEND_FAILED=3, CONNECTED=4, NEW_SESSION=6 };

#include "fixtures.h"
enum { CASES = sizeof requests / sizeof *requests };
_Static_assert(sizeof requests == sizeof replies && CASES == 5, "fixture count");
static atomic_int accepted = -1, connected = -1, received, returned, sent, bad;
static atomic_uint client_events, server_events;

static void event(bool server, int id, int kind, const Message *m) {
    if (kind >= 0 && kind < 16)
        atomic_fetch_or(server ? &server_events : &client_events, 1u << kind);
    if (kind == NEW_SESSION && server && m) accepted = (int)m->length;
    if (kind == CONNECTED && !server) connected = id;
    if (kind == SENT) ++sent;
    if (kind == SEND_FAILED) bad = 1;
    if (kind == RECEIVED) {
        const int i = server ? received : returned;
        if (i < 0 || i >= CASES) { bad = 1; return; }
        const Message *expected = server ? &requests[i] : &replies[i];
        if (!m || m->length != expected->length || !m->bytes ||
            memcmp(m->bytes, expected->bytes, m->length)) bad = 1;
        else if (server) {
            if (accepted != id) bad = 1;
            ++received;
        } else {
            if (connected != id) bad = 1;
            ++returned;
        }
    }
}
static void on_server(int id, int kind, const Message *m) { event(true, id, kind, m); }
static void on_client(int id, int kind, const Message *m) { event(false, id, kind, m); }

static bool offline(void) {
    struct ifaddrs *interfaces = NULL;
    if (getifaddrs(&interfaces)) return false;
    bool loopback = false, external = false;
    for (struct ifaddrs *p = interfaces; p; p = p->ifa_next) {
        if (!p->ifa_addr || !(p->ifa_flags & IFF_UP)) continue;
        int af = p->ifa_addr->sa_family;
        if (p->ifa_flags & IFF_LOOPBACK) { if (af == AF_INET) loopback = true; }
        else if (af == AF_INET || (af == AF_INET6 &&
                 !IN6_IS_ADDR_LINKLOCAL(&((struct sockaddr_in6 *)p->ifa_addr)->sin6_addr)))
            external = true;
    }
    freeifaddrs(interfaces);
    return loopback && !external;
}
#define WAIT_FOR(test) for (int n = 0; n < 250 && !bad && !(test); ++n) usleep(20000)

JNIEXPORT jstring JNICALL Java_local_androp_dmsg42_Probe_runProbe(JNIEnv *env, jclass cls) {
    (void)cls;
    if (!offline()) return (*env)->NewStringUTF(env,"FAIL connectivity");
    void *lib = dlopen("libnstackx_dmsg.so", RTLD_NOW | RTLD_LOCAL);
    if (!lib) {
        const char *why = dlerror();
        const char *reason = strstr(why, "cannot locate symbol") ? "FAIL unresolved_symbol" :
            (strstr(why, "not found") ? "FAIL missing_dependency" : "FAIL dlopen");
        return (*env)->NewStringUTF(env, reason);
    }
    Open server = (Open)dlsym(lib, "NSTACKX_DMsg1Server");
    Open client = (Open)dlsym(lib, "NSTACKX_DMsg1Client");
    Send send = (Send)dlsym(lib, "NSTACKX_DMsg1SendData");
    Close close = (Close)dlsym(lib, "NSTACKX_DMsg1Close");
    if (!server || !client || !send || !close) return (*env)->NewStringUTF(env,"FAIL api");

    uint8_t ephemeral[16];
    if (getrandom(ephemeral, sizeof ephemeral, 0) != sizeof ephemeral)
        return (*env)->NewStringUTF(env,"FAIL entropy");
    // This API accepts host-order IPv4 and port, as in Hicom's StartListening.
    const struct sockaddr_in addr = { .sin_family=AF_INET, .sin_port=63300,
        .sin_addr={.s_addr=INADDR_LOOPBACK} };
    int s = server(&addr, sizeof addr, ephemeral, sizeof ephemeral, on_server), c = -1;
    const char *stage = "server";
    if (s < 0) goto done;
    stage = "client";
    c = client(&addr, sizeof addr, ephemeral, sizeof ephemeral, on_client);
    if (c < 0) goto done;
    stage = "connect";
    WAIT_FOR(connected == c && accepted >= 0);
    if (bad || connected != c || accepted < 0) goto done;
    for (int i = 0; i < CASES; i++) {
        stage = "request";
        if (send(c, requests[i].bytes, requests[i].length, 0) < 0) goto done;
        WAIT_FOR(received == i + 1 && sent == i * 2 + 1);
        if (bad || received != i + 1 || sent != i * 2 + 1) goto done;
        stage = "reply";
        if (send(accepted, replies[i].bytes, replies[i].length, 0) < 0) goto done;
        WAIT_FOR(returned == i + 1 && sent == i * 2 + 2);
        if (bad || returned != i + 1 || sent != i * 2 + 2) goto done;
    }
    stage = "roundtrip";
done:
    if (c >= 0) close(c);
    if (accepted >= 0 && accepted != s) close(accepted);
    if (s >= 0) close(s);
    for (size_t i = 0; i < sizeof ephemeral; ++i) ((volatile uint8_t *)ephemeral)[i] = 0;
    char summary[120];
    snprintf(summary, sizeof summary, "%s %s client=%x server=%x sent=%d received=%d returned=%d",
        !bad && !strcmp(stage, "roundtrip") ? "PASS" : "FAIL", stage,
        atomic_load(&client_events), atomic_load(&server_events), atomic_load(&sent),
        atomic_load(&received), atomic_load(&returned));
    return (*env)->NewStringUTF(env,summary);
}
