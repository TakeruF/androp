// SPDX-License-Identifier: GPL-3.0-only
// Isolated AVD only. One local DFile peer, one short-lived binary test stream.
// No forwarding to an external address. Only 127.0.0.1 and two fixed lab ports.
#include <arpa/inet.h>
#include <poll.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#ifdef GUEST_WINDOW
#include "guest_window.h"
#endif

#ifndef BURST_DELAY_US
#define BURST_DELAY_US 1400
#endif
#ifndef BURST_COUNT
#define BURST_COUNT 32
#endif

static int transfer(int fd, void *buffer, size_t n, int writing) {
    uint8_t *bytes = buffer;
    while (n) {
        ssize_t k = writing ? write(fd, bytes, n) : read(fd, bytes, n);
        if (k <= 0) return -1;
        bytes += k;
        n -= k;
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc != 2 || (strcmp(argv[1], "send") && strcmp(argv[1], "receive"))) return 1;
    alarm(155);
    int sender = !strcmp(argv[1], "send");
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in local = {.sin_family=AF_INET, .sin_addr.s_addr=htonl(INADDR_LOOPBACK),
                                 .sin_port=htons(53442)};
    int capacity = 4 * 1024 * 1024;
    if (fd < 0 || setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &capacity, sizeof(capacity))
            || bind(fd, (struct sockaddr *)&local, sizeof(local))) return 2;
    struct sockaddr_in peer = local;
    peer.sin_port = sender ? 0 : htons(53441);
    struct pollfd pair[] = {{STDIN_FILENO, POLLIN, 0}, {fd, POLLIN, 0}};
    unsigned forwarded = 0;
    uint8_t packet[4096 + 2];
#ifdef GUEST_WINDOW
    if (start_window(1)) return 10;
#endif
    if (write(1, "R", 1) != 1) return 3;
    for (int i = 0; i < 524288; ++i) {
        if (poll(pair, 2, 15000) < 1) return 4;
        if (pair[0].revents & POLLIN) {
            uint16_t size;
            if (transfer(0, &size, sizeof(size), 0)) return 0;
            size = ntohs(size);
            if (!size || size > 4096 || !peer.sin_port || transfer(0, packet, size, 0)) return 5;
            // Bound bursts from the ADB stream into the guest UDP queue.
            if (++forwarded % BURST_COUNT == 0) usleep(BURST_DELAY_US);
#ifdef GUEST_WINDOW
            if (!sender && packet[0] == 4 && reserve_frame()) return 11;
#endif
            if (sendto(fd, packet, size, 0, (struct sockaddr *)&peer, sizeof(peer)) != size) return 6;
        }
        if (pair[1].revents & POLLIN) {
            struct sockaddr_in src;
            socklen_t length = sizeof(src);
            ssize_t n = recvfrom(fd, packet + 2, 4096, MSG_TRUNC, (struct sockaddr *)&src, &length);
            if (n < 1 || n > 4096 || src.sin_addr.s_addr != local.sin_addr.s_addr ||
                    (peer.sin_port && src.sin_port != peer.sin_port)) return 7;
            peer.sin_port = src.sin_port;
#ifdef GUEST_WINDOW
            if (sender && packet[2] == 4) consumed_frame();
#endif
            uint16_t size = htons((uint16_t)n);
            memcpy(packet, &size, sizeof(size));
            if (transfer(1, packet, n + 2, 1)) return 8;
        }
        if (pair[0].revents & POLLHUP) return 0;
    }
    return 9;
}
