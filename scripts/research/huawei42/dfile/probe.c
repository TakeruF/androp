// SPDX-License-Identifier: GPL-3.0-only
// The only input is a fixed synthetic file. No file, IP or key arguments.
// Public ABI: OpenHarmony communication_t2stack nstackx_dfile.h.
#include <arpa/inet.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <limits.h>
#include <net/if.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <sys/system_properties.h>
#include <unistd.h>

typedef void (*Event)(int32_t, int, const void *);
typedef int32_t (*Open)(struct sockaddr_in *, socklen_t, const uint8_t *, uint32_t, Event);
typedef int32_t (*Storage)(int32_t, const char *);
typedef int32_t (*Send)(int32_t, const char **, uint32_t, const char *);
typedef void (*Close)(int32_t);
enum { CONNECTED = 1, CONNECT_ERROR, LIST, RECEIVED, RECEIVE_ERROR, SENT, SEND_ERROR, FATAL };
static atomic_uint server_events, client_events;
static const char fixture[] = "anDropFixture";
static const char name[] = "fixture.txt";

static void server_event(int32_t id, int type, const void *data) {
    (void)id; (void)data;
    if (type > 0 && type < 16) atomic_fetch_or(&server_events, 1u << type);
}
static void client_event(int32_t id, int type, const void *data) {
    (void)id; (void)data;
    if (type > 0 && type < 16) atomic_fetch_or(&client_events, 1u << type);
}

static bool wait_for(unsigned server, unsigned client) {
    const unsigned failed = (1u << CONNECT_ERROR) | (1u << RECEIVE_ERROR) | (1u << SEND_ERROR) | (1u << FATAL);
    for (int i = 0; i < 500; ++i) {
        unsigned s = server_events, c = client_events;
        if ((s | c) & failed) return false;
        if ((s & server) == server && (c & client) == client) return true;
        usleep(20000);
    }
    return false;
}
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

static bool matches(const char *file) {
    char buf[sizeof fixture];
    int fd = open(file, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return false;
    struct stat info;
    bool ok = !fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_size == sizeof fixture - 1 &&
        read(fd, buf, sizeof buf) == sizeof fixture - 1 && !memcmp(fixture, buf, sizeof fixture - 1);
    close(fd);
    return ok;
}

static bool transfer(void *lib, const char *source, const char *dest, uint16_t port) {
    Open server = (Open)dlsym(lib, "NSTACKX_DFileServer");
    Open client = (Open)dlsym(lib, "NSTACKX_DFileClient");
    Storage storage = (Storage)dlsym(lib, "NSTACKX_DFileSetStoragePath");
    Send send_files = (Send)dlsym(lib, "NSTACKX_DFileSendFiles");
    Close close_session = (Close)dlsym(lib, "NSTACKX_DFileClose");
    if (!server || !client || !storage || !send_files || !close_session || !offline()) {
        puts("FAIL api_or_network"); return false;
    }
    uint8_t key[16];
    if (getrandom(key, sizeof key, 0) != sizeof key) return false;
    char from[PATH_MAX], to[PATH_MAX];
    if (snprintf(from, sizeof from, "%s/%s", source, name) >= (int)sizeof from ||
        snprintf(to, sizeof to, "%s/%s", dest, name) >= (int)sizeof to ||
        !matches(from) || mkdir(dest, 0700)) return false;
    struct sockaddr_in addr = { .sin_family = AF_INET, .sin_port = port,
                                .sin_addr.s_addr = INADDR_LOOPBACK }; // host byte order
    server_events = client_events = 0;
    int s = server(&addr, sizeof addr, key, sizeof key, server_event), c = -1;
    const char *stage = "server";
    if (s < 0) goto done;
    stage = "storage";
    if (storage(s, dest)) goto done;
    stage = "client";
    c = client(&addr, sizeof addr, key, sizeof key, client_event);
    if (c < 0) goto done;
    stage = "connect";
    if (!wait_for(0, 1u << CONNECTED)) goto done;
    stage = "send";
    const char *files[] = {from};
    if (send_files(c, files, 1, NULL)) goto done;
    stage = "transfer";
    if (!wait_for((1u << LIST) | (1u << RECEIVED), 1u << SENT)) goto done;
    stage = "verify";
    if (matches(to)) stage = NULL;
done:
    if (c >= 0) close_session(c);
    if (s >= 0) close_session(s);
    for (size_t i = 0; i < sizeof key; ++i) ((volatile uint8_t *)key)[i] = 0;
    printf("%s %s server=%x client=%x\n", stage ? "FAIL" : "PASS", stage ? stage : "transfer",
        atomic_load(&server_events), atomic_load(&client_events));
    return !stage;
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    alarm(60);
    char hw[PROP_VALUE_MAX], api[PROP_VALUE_MAX];
    const char *home = "/data/local/tmp/androp-dfile42";
    if (argc != 2 || strcmp(argv[1], "--approve-fixture-roundtrip") || getuid() != 2000 ||
        !__system_property_get("ro.hardware", hw) || strcmp(hw, "ranchu") ||
        !__system_property_get("ro.build.version.sdk", api) || strcmp(api, "36") ||
        chdir(home) || !offline() || mkdir("source", 0700)) {
        puts("FAIL guard"); return 1;
    }
    int f = open("source/fixture.txt", O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (f < 0 || write(f, fixture, sizeof fixture - 1) != sizeof fixture - 1 || close(f)) return 1;
    void *lib = dlopen("./libnstackx_dfile.so", RTLD_NOW | RTLD_LOCAL);
    if (!lib) {
        fprintf(stderr, "FAIL loader %s\n", dlerror()); return 1;
    }
    const char *first = "/data/local/tmp/androp-dfile42/received";
    if (!transfer(lib, "/data/local/tmp/androp-dfile42/source", first, 63127) ||
        !transfer(lib, first, "/data/local/tmp/androp-dfile42/returned", 63128)) return 1;
    puts("PASS roundtrip");
    return 0;
}
