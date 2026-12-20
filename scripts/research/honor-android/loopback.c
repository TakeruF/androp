// SPDX-License-Identifier: GPL-3.0-only
// Standalone Android virtual-device fixture. No addresses, credentials or files as input.
#include <fcntl.h>
#include <limits.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "nstackx_dfile.h"

static const char content[] = "Hello, World!";
static _Atomic unsigned events;
#define EVENT(n) (1u << (n))

static void event(int32_t id, DFileMsgType type, const DFileMsg *info)
{
    (void)id;
    (void)info;
    if ((unsigned)type < 32) {
        atomic_fetch_or(&events, EVENT(type));
    }
}

static int wait_for(unsigned required)
{
    const unsigned failure = EVENT(DFILE_ON_CONNECT_FAIL) | EVENT(DFILE_ON_FATAL_ERROR)
        | EVENT(DFILE_ON_FILE_SEND_FAIL) | EVENT(DFILE_ON_FILE_RECEIVE_FAIL);
    for (int i = 0; i < 800; ++i) {
        unsigned seen = atomic_load(&events);
        if (seen & failure) return 0;
        if ((seen & required) == required) return 1;
        usleep(10000);
    }
    return 0;
}

static int transfer(const char *src, const char *dst)
{
    uint8_t key[16];
    arc4random_buf(key, sizeof(key));
    // The public T2 API expects address and port in host byte order.
    struct sockaddr_in address = {
        .sin_family = AF_INET,
        .sin_port = 51000 + arc4random_uniform(10000),
        .sin_addr.s_addr = INADDR_LOOPBACK,
    };
    int server = NSTACKX_DFileServer(&address, sizeof(address), key, sizeof(key), event);
    if (server < 0) return 3;
    int client = -1;
    int result = 4;
    if (NSTACKX_DFileSetStoragePath(server, dst) != 0) goto close;
    result = 5;
#ifdef MISMATCH_TEST
    // Negative control. Both endpoints still require encryption.
    key[0] ^= 1;
#endif
    client = NSTACKX_DFileClient(&address, sizeof(address), key, sizeof(key), event);
    if (client < 0) goto close;
    result = 6;
    if (!wait_for(EVENT(DFILE_ON_CONNECT_SUCCESS))) goto close;
    const char *names[] = {"anDropFixture.txt"};
    result = 7;
    if (NSTACKX_DFileSendFilesWithRemotePath(client, &src, names, 1, NULL) != 0) goto close;
    result = wait_for(EVENT(DFILE_ON_FILE_SEND_SUCCESS) | EVENT(DFILE_ON_FILE_RECEIVE_SUCCESS)) ? 0 : 8;
close:
    if (client >= 0) NSTACKX_DFileClose(client);
    NSTACKX_DFileClose(server);
    return result;
}

int main(void)
{
    alarm(25);
    umask(0077);
    if (!freopen("/dev/null", "w", stdout)) return 1;
    char dir[] = "androp-XXXXXX";
    if (!mkdtemp(dir) || chdir(dir) != 0) return 2;
    int result = 2;
    char src[PATH_MAX], dst[PATH_MAX];
    int fd = open("in", O_CREAT | O_EXCL | O_WRONLY, 0600);
    if (fd < 0) goto done;
    ssize_t bytes = write(fd, content, sizeof(content) - 1);
    if (close(fd) || bytes != sizeof(content) - 1 || mkdir("out", 0700)
            || !realpath("in", src) || !realpath("out", dst)) goto done;
    result = transfer(src, dst);
#ifdef MISMATCH_TEST
    // A timeout or connection failure alone is inconclusive. Require a file
    // list and an explicit receive failure, with no saved data.
    const unsigned required = EVENT(DFILE_ON_FILE_LIST_RECEIVED) | EVENT(DFILE_ON_FILE_RECEIVE_FAIL);
    if (result == 8 && (atomic_load(&events) & required) == required
            && !(atomic_load(&events) & EVENT(DFILE_ON_FILE_RECEIVE_SUCCESS))) {
        struct stat st;
        result = (lstat("out/anDropFixture.txt", &st) == 0 && st.st_size > 0) ? 10 : 0;
    } else if (result == 0) {
        result = 11;
    }
#else
    if (result == 0) {
        char buf[sizeof(content)];
        fd = open("out/anDropFixture.txt", O_RDONLY | O_NOFOLLOW);
        if (fd < 0 || read(fd, buf, sizeof(buf)) != sizeof(content) - 1
                || memcmp(buf, content, sizeof(content) - 1)) result = 9;
        if (fd >= 0) close(fd);
    }
#endif
done:
    unlink("in");
    unlink("out/anDropFixture.txt");
    rmdir("out");
    if (chdir("..") == 0) rmdir(dir);
#ifdef MISMATCH_TEST
    fprintf(stderr, "T2 DFile mismatch result=%d events=%x rejected=%d\n",
            result, atomic_load(&events), result == 0);
#else
    fprintf(stderr, "T2 DFile loopback result=%d events=%x verified=%d\n",
            result, atomic_load(&events), result == 0 ? 13 : 0);
#endif
    return result;
}
