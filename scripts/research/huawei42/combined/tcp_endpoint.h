// SPDX-License-Identifier: GPL-3.0-only
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <stdlib.h>

// OpenHarmony communication_t2stack's public nstackx_dfile.h.
enum { NSTACKX_CAPS_WLAN_CATAGORY = 1U << 2, NSTACKX_WLAN_CAT_TCP = 4U };
enum EndpointState { NO_ENDPOINT, TCP_LISTENER, TCP_ACCEPTED };

// Inspect only this process's existing descriptors at the receiver-selected loopback port.
static bool observe_endpoint(uint16_t port, enum EndpointState expected) {
    for (int attempt = 0; attempt < (expected == NO_ENDPOINT ? 1 : 100); ++attempt) {
        DIR *dir = opendir("/proc/self/fd");
        if (!dir) return false;
        unsigned count = 0;
        const char *error = NULL;
        struct dirent *entry;
        while ((entry = readdir(dir))) {
            char *end;
            long number = strtol(entry->d_name, &end, 10);
            if (!*entry->d_name || *end || number < 0 || number > INT_MAX ||
                number == dirfd(dir)) continue;
            int fd = (int)number;
            struct sockaddr_in local = {0};
            socklen_t length = sizeof local;
            if (getsockname(fd, (struct sockaddr *)&local, &length) ||
                length != sizeof local || local.sin_family != AF_INET ||
                ntohs(local.sin_port) != port) continue;
            if (expected == NO_ENDPOINT) {
                error = "endpoint_preexists";
                break;
            }
            if (local.sin_addr.s_addr != htonl(INADDR_LOOPBACK)) {
                error = "endpoint_address";
                break;
            }

            int type, protocol, listening;
            socklen_t option_len = sizeof type;
            if (getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &option_len)) {
                error = "socket_type";
                break;
            }
            option_len = sizeof protocol;
            if (getsockopt(fd, SOL_SOCKET, SO_PROTOCOL, &protocol, &option_len)) {
                error = "socket_protocol";
                break;
            }
            if (type != SOCK_STREAM || protocol != IPPROTO_TCP) {
                fprintf(stderr, "endpoint type=%d protocol=%d\n", type, protocol);
                error = "endpoint_not_tcp";
                break;
            }
            option_len = sizeof listening;
            if (getsockopt(fd, SOL_SOCKET, SO_ACCEPTCONN, &listening, &option_len)) {
                error = "accept_state";
                break;
            }
            if (expected == TCP_LISTENER && !listening) {
                error = "stream_not_listening";
                break;
            }
            if (expected == TCP_ACCEPTED) {
                if (listening) continue;
                struct sockaddr_in peer = {0};
                length = sizeof peer;
                if (getpeername(fd, (struct sockaddr *)&peer, &length) ||
                    length != sizeof peer || peer.sin_family != AF_INET || !peer.sin_port ||
                    peer.sin_addr.s_addr != htonl(INADDR_LOOPBACK)) {
                    error = "tcp_peer";
                    break;
                }
            }
            ++count;
        }
        closedir(dir);
        if (error) {
            fprintf(stderr, "FAIL %s\n", error);
            return false;
        }
        if (expected == NO_ENDPOINT) return true;
        if (count > 1) { fputs("FAIL ambiguous_endpoint\n", stderr); return false; }
        if (count == 1) return true;
        usleep(20000);
    }
    fputs("FAIL endpoint_not_observed\n", stderr);
    return false;
}
