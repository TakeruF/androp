// SPDX-License-Identifier: GPL-3.0-only
// One API 36 guest. The controller supplies only test messages, never paths,
// destinations or session material. Both SDKs take host-order IPv4 and ports.
#include <arpa/inet.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <sys/system_properties.h>
#include <unistd.h>

#ifdef COAP_DFILE_TCP
#include "tcp_endpoint.h"
#define HOME_DIR "/data/local/tmp/androp-combined-tcp42"
#else
#define HOME_DIR "/data/local/tmp/androp-combined42"
#endif
#define SOURCE HOME_DIR "/source/fixture.txt"
#define DEST HOME_DIR "/received"
enum { LIMIT = 512 };
static const char fixture[] = "anDropFixture";
static const char *files[] = {SOURCE};
static struct sockaddr_in msg_addr = {.sin_family = AF_INET, .sin_port = 63300,
                                      .sin_addr.s_addr = INADDR_LOOPBACK};
#ifdef COAP_DFILE_TCP
enum { FILE_PORT = 63128 }; // Receiver's dedicated loopback fixture endpoint.
#else
enum { FILE_PORT = 63127 };
#endif
static struct sockaddr_in file_addr = {.sin_family = AF_INET, .sin_port = FILE_PORT,
                                       .sin_addr.s_addr = INADDR_LOOPBACK};
static uint8_t msg_random[16], file_random[16];
typedef void (*Close)(int32_t);
static Close close_msg, close_file;
static int ms = -1, mc = -1, fs = -1, fc = -1;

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

// DMsg1. Only one pending exchange, including callbacks during SendData.
typedef struct { uint32_t length; const uint8_t *bytes; } Message;
typedef void (*MessageEvent)(int, int, const Message *);
typedef int (*MsgOpen)(const struct sockaddr_in *, uint32_t, const uint8_t *, uint32_t, MessageEvent);
typedef int (*MsgSend)(int, const uint8_t *, size_t, int);
_Static_assert(offsetof(Message, bytes) == 8 && sizeof(struct sockaddr_in) == 16, "arm64");
enum { MSG_RECEIVED=1, MSG_SENT=2, MSG_FAILED=3, MSG_CONNECTED=4, MSG_ACCEPTED=6 };
static MsgOpen msg_client;
static MsgSend msg_send;
static atomic_int accepted = -1, connected = -1;
static atomic_bool bad;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static struct {
    bool active, to_server, sent, received;
    size_t size;
    uint8_t request[LIMIT], reply[LIMIT];
} exchange;

static void message_event(bool server, int id, int kind, const Message *m) {
    if (kind == MSG_ACCEPTED && server && m) accepted = (int)m->length;
    if (kind == MSG_CONNECTED && !server) connected = id;
    if (kind == MSG_FAILED) bad = true;
    if (kind != MSG_RECEIVED && kind != MSG_SENT) return;
    pthread_mutex_lock(&lock);
    if (!exchange.active) {
        bad = true;
    } else if (kind == MSG_SENT) {
        if (server == exchange.to_server || exchange.sent) bad = true;
        exchange.sent = true;
    } else if (server != exchange.to_server || exchange.received ||
               id != (server ? accepted : connected) || !m || !m->bytes ||
               m->length != exchange.size || memcmp(m->bytes, exchange.request, exchange.size)) {
        bad = true;
    } else {
        memcpy(exchange.reply, m->bytes, m->length);
        exchange.received = true;
    }
    pthread_mutex_unlock(&lock);
}

static void on_server(int id, int kind, const Message *m) { message_event(true, id, kind, m); }
static void on_client(int id, int kind, const Message *m) { message_event(false, id, kind, m); }

static const char *start_messages(void) {
    if (ms >= 0) return "msg_order";
    void *lib = dlopen("./libnstackx_dmsg.so", RTLD_NOW | RTLD_LOCAL);
    if (!lib) return "msg_load";
    MsgOpen server = (MsgOpen)dlsym(lib, "NSTACKX_DMsg1Server");
    msg_client = (MsgOpen)dlsym(lib, "NSTACKX_DMsg1Client");
    msg_send = (MsgSend)dlsym(lib, "NSTACKX_DMsg1SendData");
    close_msg = (Close)dlsym(lib, "NSTACKX_DMsg1Close");
    if (!server || !msg_client || !msg_send || !close_msg) return "msg_api";
    if (getrandom(msg_random, sizeof msg_random, 0) != sizeof msg_random) return "msg_random";
    ms = server(&msg_addr, sizeof msg_addr, msg_random, sizeof msg_random, on_server);
    return ms < 0 ? "msg_server" : NULL;
}

static const char *connect_messages(void) {
    if (ms < 0 || mc >= 0) return "msg_order";
    mc = msg_client(&msg_addr, sizeof msg_addr, msg_random, sizeof msg_random, on_client);
    if (mc < 0) return "msg_client";
    for (int i = 0; i < 250 && !bad; ++i) {
        if (connected == mc && accepted >= 0) return NULL;
        usleep(20000);
    }
    return "msg_connect";
}

static int nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static const char *relay(const char *line, char *out) {
    if (mc < 0 || accepted < 0 || connected != mc) return "msg_order";
    bool to_server = line[0] == '>';
    size_t digits = strlen(line + 1);
    if (!digits || digits % 2 || digits > 2 * LIMIT) return "hex_length";
    uint8_t data[LIMIT];
    for (size_t i = 0; i < digits / 2; ++i) {
        int a = nibble(line[1 + 2*i]), b = nibble(line[2 + 2*i]);
        if (a < 0 || b < 0) return "hex_digit";
        data[i] = (uint8_t)(16 * a + b);
    }
    pthread_mutex_lock(&lock);
    exchange.active = true;
    exchange.to_server = to_server;
    exchange.sent = exchange.received = false;
    exchange.size = digits / 2;
    memcpy(exchange.request, data, exchange.size);
    pthread_mutex_unlock(&lock);
    if (msg_send(to_server ? mc : accepted, exchange.request, digits / 2, 0) < 0) return "msg_send";
    for (int i = 0; i < 250 && !bad; ++i) {
        pthread_mutex_lock(&lock);
        bool done = exchange.sent && exchange.received;
        if (done) {
            static const char hex[] = "0123456789abcdef";
            for (size_t j = 0; j < exchange.size; ++j) {
                out[2*j] = hex[exchange.reply[j] >> 4];
                out[2*j+1] = hex[exchange.reply[j] & 15];
            }
            out[digits] = 0;
            exchange.active = false;
        }
        pthread_mutex_unlock(&lock);
        if (done) break;
        usleep(20000);
    }
    if (bad) return "msg_callback";
    return exchange.active ? "msg_timeout" : NULL;
}

// DFile. No input paths are taken from the command stream.
typedef void (*Event)(int32_t, int, const void *);
typedef int32_t (*Open)(struct sockaddr_in *, socklen_t, const uint8_t *, uint32_t, Event);
typedef int32_t (*Storage)(int32_t, const char *);
typedef int32_t (*Send)(int32_t, const char **, uint32_t, const char *);
enum { CONNECTED = 1, CONNECT_ERROR, LIST, RECEIVED, RECEIVE_ERROR, SENT, SEND_ERROR, FATAL };
static atomic_uint server_events, client_events;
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

static Open file_client;
static Send file_send;

static const char *listen_files(void) {
    if (fs >= 0) return "file_order";
    void *lib = dlopen("./libnstackx_dfile.so", RTLD_NOW | RTLD_LOCAL);
    if (!lib) return "file_load";
    Open server = (Open)dlsym(lib, "NSTACKX_DFileServer");
    file_client = (Open)dlsym(lib, "NSTACKX_DFileClient");
    Storage storage = (Storage)dlsym(lib, "NSTACKX_DFileSetStoragePath");
    file_send = (Send)dlsym(lib, "NSTACKX_DFileSendFiles");
    close_file = (Close)dlsym(lib, "NSTACKX_DFileClose");
    if (!server || !file_client || !storage || !file_send || !close_file) return "file_api";
#ifdef COAP_DFILE_TCP
    typedef int32_t (*SetCapabilities)(uint32_t, uint32_t);
    SetCapabilities set = (SetCapabilities)dlsym(lib, "NSTACKX_DFileSetCapabilities");
    if (!set || set(NSTACKX_CAPS_WLAN_CATAGORY, NSTACKX_WLAN_CAT_TCP)) return "set_tcp_capability";
    if (!observe_endpoint(FILE_PORT, NO_ENDPOINT)) return "endpoint_preexists";
#endif
    if (getrandom(file_random, sizeof file_random, 0) != sizeof file_random) return "file_random";
    if (mkdir(DEST, 0700)) return "file_directory";
    fs = server(&file_addr, sizeof file_addr, file_random, sizeof file_random, server_event);
    if (fs < 0) return "file_server";
#ifdef COAP_DFILE_TCP
    if (!observe_endpoint(FILE_PORT, TCP_LISTENER)) return "tcp_listener";
#endif
    return storage(fs, DEST) ? "file_storage" : NULL;
}

static const char *transfer_file(uint16_t port) {
    if (fs < 0 || fc >= 0) return "file_order";
    if (!matches(SOURCE)) return "file_source";
    struct sockaddr_in target = file_addr;
    target.sin_port = port;
    fc = file_client(&target, sizeof target, file_random, sizeof file_random, client_event);
    if (fc < 0) return "file_client";
    if (!wait_for(0, 1u << CONNECTED)) return "file_connect";
#ifdef COAP_DFILE_TCP
    if (!observe_endpoint(port, TCP_ACCEPTED) || !offline()) return "tcp_connection";
#endif
    if (file_send(fc, files, 1, NULL)) return "file_send";
    if (!wait_for((1u << LIST) | (1u << RECEIVED), 1u << SENT)) return "file_events";
    return matches(DEST "/fixture.txt") ? NULL : "file_verify";
}

static void shutdown_sessions(void) {
    if (fc >= 0) close_file(fc);
    if (fs >= 0) close_file(fs);
    if (mc >= 0) close_msg(mc);
    if (accepted >= 0 && accepted != ms) close_msg(accepted);
    if (ms >= 0) close_msg(ms);
    for (size_t i = 0; i < sizeof msg_random; ++i) {
        ((volatile uint8_t *)msg_random)[i] = 0;
        ((volatile uint8_t *)file_random)[i] = 0;
    }
}

static const char *prepare(int argc, char **argv) {
    char hw[PROP_VALUE_MAX], api[PROP_VALUE_MAX];
    if (argc != 2 || strcmp(argv[1], "--approve-fixture-roundtrip") || getuid() != 2000 ||
        !__system_property_get("ro.hardware", hw) || strcmp(hw, "ranchu") ||
        !__system_property_get("ro.build.version.sdk", api) || strcmp(api, "36") ||
        chdir(HOME_DIR) || !offline()) return "guard";
    if (mkdir("source", 0700)) return "source_dir";
    int f = open(SOURCE, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (f < 0) return "source_open";
    ssize_t n = write(f, fixture, sizeof fixture - 1);
    if (close(f) || n != sizeof fixture - 1) return "source_write";
    return NULL;
}

static const char *dispatch(const char *line, char *reply) {
    if (bad) return "msg_callback";
    if (!offline()) return "network";
    if (!strcmp(line, "S")) return start_messages();
    if (!strcmp(line, "C")) return connect_messages();
#ifdef COAP_DFILE_TCP
    if (!strcmp(line, "W"))
        return fs >= 0 && fc < 0 && !client_events &&
            observe_endpoint(FILE_PORT, TCP_LISTENER) ? NULL : "unexpected_dfile_client";
    if (!strcmp(line, "N")) {
        struct stat info;
        return fs < 0 && fc < 0 && !server_events && !client_events &&
            lstat(DEST, &info) == -1 && errno == ENOENT &&
            observe_endpoint(FILE_PORT, NO_ENDPOINT) ? NULL : "unexpected_dfile_start";
    }
    if (!strcmp(line, "L")) {
        const char *failure = listen_files();
        if (!failure) snprintf(reply, 2 * LIMIT + 1, "TCP_LISTEN %u", FILE_PORT);
        return failure;
    }
    if (line[0] == 'F') {
        char expected[16];
        snprintf(expected, sizeof expected, "F%u", file_addr.sin_port);
        if (strcmp(line, expected)) return "file_port";
        uint16_t port = (uint16_t)strtoul(line + 1, NULL, 10);
        const char *failure = transfer_file(port);
        if (!failure) snprintf(reply, 2 * LIMIT + 1, "TCP_ACCEPTED %u", port);
        return failure;
    }
#else
    if (!strcmp(line, "L")) return listen_files();
    if (!strcmp(line, "F")) return transfer_file(FILE_PORT);
#endif
    if (!strcmp(line, "Q")) return NULL;
    if (line[0] == '>' || line[0] == '<') return relay(line, reply);
    return "command";
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    alarm(180);
    const char *failure = prepare(argc, argv);
    char line[2 * LIMIT + 4], reply[2 * LIMIT + 1];
    int status = 1;
    while (fgets(line, sizeof line, stdin)) {
        size_t n = strlen(line);
        if (!n || line[n-1] != '\n') failure = "line";
        if (!failure) {
            line[--n] = 0;
            if (n && line[n-1] == '\r') line[--n] = 0;
            strcpy(reply, "OK");
            failure = dispatch(line, reply);
        }
        if (failure) {
            printf("FAIL %s\n", failure);
            break;
        }
        puts(reply);
        if (!strcmp(line, "Q")) { status = 0; break; }
    }
    shutdown_sessions();
    return status;
}
