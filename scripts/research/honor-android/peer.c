// SPDX-License-Identifier: GPL-3.0-only
// AVD-only, one fixed file, one loopback port per role, ephemeral key on stdin.
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "nstackx_dfile.h"
#ifdef GUEST_WINDOW
#include "../honor-dfile/guest_window.h"

ssize_t __real_sendto(int, const void *, size_t, int, const struct sockaddr *, socklen_t);
ssize_t __wrap_sendto(int fd, const void *data, size_t size, int flags, const struct sockaddr *to, socklen_t length)
{
    int file_data = size >= 14 && ((const uint8_t *)data)[0] == 4 && to &&
        length >= sizeof(struct sockaddr_in) && to->sa_family == AF_INET &&
        ((const struct sockaddr_in *)to)->sin_addr.s_addr == htonl(INADDR_LOOPBACK) &&
        ((const struct sockaddr_in *)to)->sin_port == htons(53442);
    if (file_data && reserve_frame()) {
        errno = ETIMEDOUT;
        return -1;
    }
    ssize_t result = __real_sendto(fd, data, size, flags, to, length);
    if (file_data && result < 0) consumed_frame();
    return result;
}
#endif

static const char fixture[] = "anDropFixture";
static size_t large_size = 100u * 1024 * 1024;
static _Atomic unsigned events;
#define EVENT(n) (1u << (n))

#ifdef TRACE_TEST_UDP
static _Atomic unsigned frames, gaps, last_sequence;
static _Atomic uint64_t first_ms, last_ms;
static int stats_fd = -1;

ssize_t __real_recvfrom(int, void *, size_t, int, struct sockaddr *, socklen_t *);
ssize_t __wrap_recvfrom(int fd, void *data, size_t size, int flags, struct sockaddr *from, socklen_t *length)
{
    ssize_t n = __real_recvfrom(fd, data, size, flags, from, length);
    unsigned char *bytes = data;
    if (n >= 14 && size >= 14 && bytes[0] == 4 && !(flags & MSG_PEEK) &&
        from && length && *length >= sizeof(struct sockaddr_in) && from->sa_family == AF_INET &&
        ((struct sockaddr_in *)from)->sin_addr.s_addr == htonl(INADDR_LOOPBACK) &&
        ((struct sockaddr_in *)from)->sin_port == htons(53442)) {
#ifdef GUEST_WINDOW
        consumed_frame();
#endif
        struct timespec t;
        clock_gettime(CLOCK_MONOTONIC, &t);
        uint64_t ms = (uint64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
        uint32_t sequence;
        memcpy(&sequence, bytes + 10, sizeof(sequence));
        sequence = ntohl(sequence);
        if (atomic_fetch_add(&frames, 1) == 0) atomic_store(&first_ms, ms);
        else if (sequence != atomic_load(&last_sequence) + 1) atomic_fetch_add(&gaps, 1);
        atomic_store(&last_sequence, sequence);
        atomic_store(&last_ms, ms);
    }
    return n;
}

static void snapshot(void)
{
    if (stats_fd < 0) return;
    char summary[100];
    int n = snprintf(summary, sizeof(summary), "%u %u %u %llu\n", atomic_load(&frames),
        atomic_load(&last_sequence), atomic_load(&gaps),
        (unsigned long long)(atomic_load(&last_ms) - atomic_load(&first_ms)));
    if (n > 0 && n < (int)sizeof(summary)) (void)pwrite(stats_fd, summary, (size_t)n, 0);
}
#endif

static void note(int32_t id, DFileMsgType type, const DFileMsg *message)
{
    (void)id;
    (void)message;
    if ((unsigned)type < 32) atomic_fetch_or(&events, EVENT(type));
}

static int wait_for(DFileMsgType type, int large)
{
    const unsigned failures = EVENT(DFILE_ON_CONNECT_FAIL) | EVENT(DFILE_ON_FATAL_ERROR)
        | EVENT(DFILE_ON_FILE_SEND_FAIL) | EVENT(DFILE_ON_FILE_RECEIVE_FAIL);
    for (int i = 0; i < (large ? 14500 : 3000); ++i) {
#ifdef TRACE_TEST_UDP
        if (i % 20 == 0) snapshot();
#endif
        unsigned seen = atomic_load(&events);
        if (seen & failures) return 0;
        if (seen & EVENT(type)) return 1;
        // A controlled cut sends an explicit abort while waiting for bytes.
        struct pollfd input = {STDIN_FILENO, POLLIN, 0};
        if (type == DFILE_ON_FILE_RECEIVE_SUCCESS && poll(&input, 1, 0) > 0) return 0;
        usleep(10000);
    }
    return 0;
}

// The buffer length is a multiple of 256. Keep the pattern aligned even when
// read() or write() returns only part of a block.
static int fixture_io(int fd, int large, int writing)
{
    unsigned char expected[64 * 1024], actual[sizeof(expected)];
    size_t remaining = large ? large_size : sizeof(fixture) - 1;
    if (large) {
        for (size_t i = 0; i < sizeof(expected); ++i) expected[i] = (unsigned char)i;
    } else {
        memcpy(expected, fixture, remaining);
    }
    while (remaining) {
        size_t count = remaining < sizeof(expected) ? remaining : sizeof(expected);
        // Stamp every 256-byte region with its absolute byte position.
        if (large) {
            for (size_t i = 0; i < count; i += 256) {
                uint32_t offset = htonl((uint32_t)(large_size - remaining + i));
                memcpy(expected + i, &offset, sizeof(offset));
            }
        }
        for (size_t done = 0; done < count;) {
            ssize_t n = writing ? write(fd, expected + done, count - done)
                                : read(fd, actual + done, count - done);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) return 0;
            done += (size_t)n;
        }
        if (!writing && memcmp(actual, expected, count)) return 0;
        remaining -= count;
    }
    return writing || read(fd, actual, 1) == 0;
}

static int verified(int large)
{
    struct stat st;
    int fd = open("out/anDropFixture.txt", O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return 0;
    int ok = !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_nlink == 1
        && st.st_size == (off_t)(large ? large_size : sizeof(fixture) - 1)
        && fixture_io(fd, large, 0);
    close(fd);
    return ok;
}

static int receive(int32_t session, FILE *status, int large, int *created)
{
    char out[PATH_MAX];
    if (mkdir("out", 0700)) return 0;
    *created = 1;
    struct stat st;
    if (lstat("out", &st) || !S_ISDIR(st.st_mode) || !realpath("out", out)) return 0;
    DIR *dir = opendir(out);
    if (!dir) return 0;
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        if (strcmp(entry->d_name, ".") && strcmp(entry->d_name, "..")) {
            closedir(dir);
            return 0;
        }
    }
    closedir(dir);
    if (NSTACKX_DFileSetStoragePath(session, out)) return 0;
    fputs("ready\n", status);
    if (!wait_for(DFILE_ON_FILE_LIST_RECEIVED, large)) return 0;
    fputs("list\n", status);
    if (!wait_for(DFILE_ON_FILE_RECEIVE_SUCCESS, large)) return 0;
    if (!verified(large)) return 0;
    fputs("received\n", status);
    return getchar() == 'C';
}

static int transmit(int32_t session, FILE *status, const char *src, int large)
{
    const char *names[] = {"anDropFixture.txt"};
    if (!wait_for(DFILE_ON_CONNECT_SUCCESS, large)) return 0;
    if (NSTACKX_DFileSendFilesWithRemotePath(session, &src, names, 1, NULL)) return 0;
    if (!wait_for(DFILE_ON_FILE_SEND_SUCCESS, large)) return 0;
    fputs("sent\n", status);
    return 1;
}

int main(int argc, char **argv)
{
    umask(0077);
    int controlled = argc == 3 && !strcmp(argv[2], "dtcp");
    if (argc != 2 && !controlled) return 1;
    int large = !strcmp(argv[1], "receive-large") || !strcmp(argv[1], "send-large");
    int server = !strcmp(argv[1], "receive") || !strcmp(argv[1], "receive-large");
    if (controlled && !large && !server) {
        // The synthetic size sweep only changes the expected fixture bytes.
        const unsigned sizes[] = {8, 16, 20, 24, 32};
        for (size_t i = 0; i < sizeof(sizes) / sizeof(sizes[0]); ++i) {
            char role[32];
            snprintf(role, sizeof(role), "receive-%um-large", sizes[i]);
            if (!strcmp(argv[1], role)) {
                large_size = (size_t)sizes[i] << 20;
                large = server = 1;
                break;
            }
        }
    }
    if (!server && !large && strcmp(argv[1], "send")) return 1;
    alarm(large ? 150 : 50);
    // Keep library messages off the private status pipe.
    FILE *status = fdopen(dup(STDOUT_FILENO), "w");
    if (!status || !freopen("/dev/null", "w", stdout)) return 2;
    setbuf(status, NULL);
    uint8_t key[16];
    if (fread(key, 1, sizeof(key), stdin) != sizeof(key)) return 3;
    // A DTCP-selected client port must point at our isolated AVD pipe.
    uint16_t port = server ? 53441 : 53442;
    if (controlled && !server) {
        if (fread(&port, 1, sizeof(port), stdin) != sizeof(port)) return 3;
        port = ntohs(port);
        if (port != 53442) return 3;
    }
#ifdef GUEST_WINDOW
    if (!controlled || start_window(0)) return 9;
#endif
    struct sockaddr_in addr = { .sin_family = AF_INET, .sin_addr.s_addr = INADDR_LOOPBACK,
                                .sin_port = port };
    int32_t session = (server ? NSTACKX_DFileServer : NSTACKX_DFileClient)(
        &addr, sizeof(addr), key, sizeof(key), note);
    if (session < 0) return 7;
    int ok = 0;
    char file[] = "androp-in-XXXXXX";
    int created = 0, staged = 0;
    if (server) {
#ifdef TRACE_TEST_UDP
        if (large) stats_fd = open("received.stats", O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
#endif
        ok = receive(session, status, large, &staged);
#ifdef TRACE_TEST_UDP
        snapshot();
        if (stats_fd >= 0) close(stats_fd);
#endif
    } else {
        int fd = mkstemp(file);
        if (fd >= 0) {
            created = 1;
            char src[PATH_MAX];
            int written = fixture_io(fd, large, 1);
            if (close(fd) == 0 && written && realpath(file, src))
                ok = transmit(session, status, src, large);
        }
    }
    if (!ok) fprintf(status, "events=%x\n", atomic_load(&events));
    NSTACKX_DFileClose(session);
    // Private test pipe, not DTCP wire bytes. No publication until the
    // controller has accepted DfileFinishOk and the native writer has stopped.
    if (controlled && staged) {
        if (ok) {
            fputs("closed\n", status);
            int decision = getchar();
            if (decision == 'P') {
                // Both paths are relative to the new private test folder.
                // Exclusive directory creation prevents stale-file replacement.
                if (!verified(large)) return 10;
                if (mkdir("published", 0700)) return 11;
                if (rename("out/anDropFixture.txt", "published/anDropFixture.txt")) return 12;
            } else {
                ok = decision == 'D';
            }
        }
        if (unlink("out/anDropFixture.txt") && errno != ENOENT) ok = 0;
        if (rmdir("out")) ok = 0;
    }
    if (created) unlink(file);
    return ok ? 0 : 8;
}
