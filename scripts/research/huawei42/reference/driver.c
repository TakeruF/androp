// SPDX-License-Identifier: GPL-3.0-only
// Offline adapter for the original communication_t2stack framing functions.
#include <arpa/inet.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// No logging, statistics or platform runtime is needed by the codec.
#define DFINDER_LOGE(...) ((void)0)
#define IncStatistics(...) ((void)0)
#define EOK 0
static int memcpy_s(void *dst, size_t capacity, const void *src, size_t count)
{
    if (!dst || !src || count > capacity) {
        return 1;
    }
    memcpy(dst, src, count);
    return EOK;
}

#include <codec.inc>

// Private stdin/stdout convention on the decoded side only: two C strings
// followed by opaque bytes. All wire framing is performed by the C reference.
int main(int argc, char **argv)
{
    uint8_t input[1472 + 1];
    size_t size = fread(input, 1, sizeof(input), stdin);
    if (argc != 2 || size == 0 || size == sizeof(input) || ferror(stdin)) {
        return 2;
    }
    uint8_t *out = NULL;
    uint16_t length = 0;
    if (strcmp(argv[1], "encode") == 0) {
        uint8_t *m = memchr(input, 0, size);
        uint8_t *d = m ? memchr(m + 1, 0, size - (m + 1 - input)) : NULL;
        if (!d || m + 1 - input > NSTACKX_MAX_MODULE_NAME_LEN || d - m > NSTACKX_MAX_DEVICE_ID_LEN) {
            return 2;
        }
        size_t body = size - (d + 1 - input);
        if (!body || body > NSTACKX_MAX_SENDMSG_DATA_LEN) {
            return 2;
        }
        out = CreateServiceMsgFrame((const char *)input, (const char *)(m + 1), d + 1, body, &length);
    } else if (strcmp(argv[1], "decode") == 0) {
        char module[NSTACKX_MAX_MODULE_NAME_LEN] = {0};
        char device[NSTACKX_MAX_DEVICE_ID_LEN] = {0};
        length = ParseServiceMsgFrame(input, size, module, device, &out);
        if (length) {
            fwrite(module, 1, strlen(module) + 1, stdout);
            fwrite(device, 1, strlen(device) + 1, stdout);
        }
    }
    if (!out || !length) {
        return 2;
    }
    fwrite(out, 1, length, stdout);
    free(out);
    return fflush(stdout) || ferror(stdout);
}
