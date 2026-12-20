// SPDX-License-Identifier: GPL-3.0-only
// Private synthetic loopback worker. Built only by trial.py, never by anDrop.
// ABI reference: communication_t2stack/nstackx_core/dfile/interface/nstackx_dfile.h
#include <arpa/inet.h>
#include <limits.h>
#include <poll.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef void (*Receiver)(int32_t, int, const void *);
extern int32_t NSTACKX_DFileServer(struct sockaddr_in *, socklen_t, const uint8_t *, uint32_t, Receiver);
extern int32_t NSTACKX_DFileClient(struct sockaddr_in *, socklen_t, const uint8_t *, uint32_t, Receiver);
extern int32_t NSTACKX_DFileSetStoragePath(int32_t, const char *);
extern int32_t NSTACKX_DFileSendFilesWithRemotePath(int32_t, const char **, const char **, uint32_t, const char *);
extern void NSTACKX_DFileClose(int32_t);
#ifdef TRACE_TEST_SENDER
extern int log4cplus_file_reconfigure(const char *);
#endif

enum { CONNECTED = 1, CONNECT_ERROR, LIST, RECEIVED, RECEIVE_ERROR, SENT, SEND_ERROR, FATAL };
static atomic_uint events;

static void event(int32_t id, int type, const void *message) {
    (void)id;
    (void)message;
    if (type >= CONNECTED && type <= FATAL) atomic_fetch_or(&events, 1u << type);
}

static int wait_for(int type) {
    const unsigned failures = 1u << CONNECT_ERROR | 1u << RECEIVE_ERROR | 1u << SEND_ERROR | 1u << FATAL;
    for (int i = 0; i < 14000; ++i) {
        unsigned seen = atomic_load(&events);
        if (seen & failures) return 0;
        if (seen & (1u << type)) return 1;
        struct pollfd input = {STDIN_FILENO, POLLIN, 0};
        if (type == RECEIVED && poll(&input, 1, 0) > 0) return 0;
        usleep(10000);
    }
    return 0;
}

// Only generated fixtures below this worker's private directory are accepted.
static int local_path(const char *in, const char *root) {
    char full[PATH_MAX];
    size_t n = strlen(root);
    return realpath(in, full) && strncmp(full, root, n) == 0 && full[n] == '/';
}

int main(int argc, char **argv) {
    alarm(150);
    setbuf(stdout, NULL);
    char root[PATH_MAX];
    if (argc < 4 || !getcwd(root, sizeof(root)) || strstr(root, "/private/tmp/androp-dfile.") != root)
        return 1;
    int server = !strcmp(argv[1], "receive");
    int port = atoi(argv[2]);
    if (port < 49152 || port > 65535) return 2;
    const char *paths[8], *names[8];
    int count = (argc - 3) / 2;
    if (server) {
        if (argc != 4 || !local_path(argv[3], root)) return 3;
    } else {
        if (strcmp(argv[1], "send") || argc != 3 + 2 * count || count < 1 || count > 8) return 4;
        for (int i = 0; i < count; ++i) {
            paths[i] = argv[3 + 2*i];
            names[i] = argv[4 + 2*i];
            if (!local_path(paths[i], root) || !*names[i] || *names[i] == '.' || strpbrk(names[i], "/\\:"))
                return 5;
        }
    }
    uint8_t key[16];
    if (fread(key, 1, sizeof(key), stdin) != sizeof(key)) return 6;
    // DFile's public API takes the IPv4 address and port in host byte order.
    struct sockaddr_in address = { .sin_len = sizeof(address), .sin_family = AF_INET,
                                   .sin_addr.s_addr = INADDR_LOOPBACK, .sin_port = (uint16_t)port };
    int32_t session = (server ? NSTACKX_DFileServer : NSTACKX_DFileClient)(
        &address, sizeof(address), key, sizeof(key), event);
    if (session < 0) return 7;
#ifdef TRACE_TEST_SENDER
    // The client initializes its own logging. Attach our temporary console
    // afterward and only for an explicitly instrumented sender trial.
    if (!server && getenv("DFILE_TIMING")) {
        (void)log4cplus_file_reconfigure("config/logging.cfg");
    }
#endif
    int ok = 0;
    if (server) {
        if (NSTACKX_DFileSetStoragePath(session, argv[3]) != 0) goto done;
        puts("ready");
        if (!wait_for(LIST)) goto done;
        puts("list");
        if (!wait_for(RECEIVED)) goto done;
        puts("received");
        // Keep the server available until the sender gets its own completion.
        ok = getchar() == 'C';
    } else {
        if (!wait_for(CONNECTED)) goto done;
        if (NSTACKX_DFileSendFilesWithRemotePath(session, paths, names, count, NULL) != 0) goto done;
        if (!wait_for(SENT)) goto done;
        puts("sent");
        ok = 1;
    }
done:
    if (!ok) printf("events=%x\n", atomic_load(&events));
    NSTACKX_DFileClose(session);
    return ok ? 0 : 8;
}
