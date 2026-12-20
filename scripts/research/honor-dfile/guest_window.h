// SPDX-License-Identifier: GPL-3.0-only
// Emulator-only loopback backpressure. One fresh counter for exactly two
// processes, in a new guest with one synthetic transfer. No wire changes.
#ifndef ANDROP_GUEST_WINDOW_H
#define ANDROP_GUEST_WINDOW_H
#include <fcntl.h>
#include <stdatomic.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

_Static_assert(ATOMIC_INT_LOCK_FREE == 2, "shared counter requires lock-free atomics");
static atomic_uint *in_flight;

static int start_window(int relay)
{
    const char *path = relay ? "flow.counter" : "../flow.counter";
    int flags = O_NOFOLLOW | O_CLOEXEC | O_RDWR | (relay ? O_CREAT | O_EXCL : 0);
    int fd = open(path, flags, 0600);
    if (fd < 0) return -1;
    struct stat st;
    int ok = (!relay || ftruncate(fd, sizeof(*in_flight)) == 0)
        && fstat(fd, &st) == 0 && S_ISREG(st.st_mode) && st.st_uid == getuid()
        && st.st_size == sizeof(*in_flight) && st.st_nlink == 1;
    void *ptr = ok ? mmap(NULL, sizeof(*in_flight), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0) : MAP_FAILED;
    close(fd);
    if (ptr == MAP_FAILED) return -1;
    in_flight = ptr;
    if (relay) atomic_init(in_flight, 0);
    else if (unlink(path) != 0) return -1;
    return 0;
}

// Count only file-data frames. Preserve the sender's own error reporting
// if the reader goes away. No feedback is ever sent on the network here.
static inline int reserve_frame(void)
{
    for (unsigned retries = 0; retries < 10000; ++retries) {
        unsigned current = atomic_load(in_flight);
        if (current >= 32) usleep(100);
        else if (atomic_compare_exchange_weak(in_flight, &current, current + 1)) return 0;
    }
    return -1;
}

static inline void consumed_frame(void)
{
    if (atomic_fetch_sub(in_flight, 1) == 0) _exit(25);
}
#endif
