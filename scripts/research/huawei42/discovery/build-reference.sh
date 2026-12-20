#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Build the public reference's in-memory path on macOS. No Android or sockets.
set -eu
if [[ $# != 4 ]]; then
    echo "usage: $0 T2STACK CJSON_DIR BOUNDS_DIR WORK_DIR" >&2
    exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
t2=$(cd "$1" && pwd)
cjson=$(cd "$2" && pwd)
bounds=$(cd "$3" && pwd)
mkdir -p "$4"
out=$(cd "$4" && pwd)
mkdir -p "$out/include/coap3"
cd "$out"
export TMPDIR="$out"
export CLANG_MODULE_CACHE_PATH="$out/modules"

# Only types required by declarations in the public sources. libcoap's
# transport implementation is outside the source path linked by this probe.
cat > include/coap3/coap.h <<'HEADER'
#pragma once
typedef struct coap_context_t coap_context_t;
typedef struct coap_session_t coap_session_t;
typedef struct coap_pdu_t coap_pdu_t;
typedef struct coap_address_t coap_address_t;
typedef struct coap_str_const_t coap_str_const_t;
typedef int coap_proto_t;
typedef int coap_response_t;
typedef int coap_mid_t;
HEADER

# Replace Linux-only includes with the Darwin headers used by this probe.
cat > include/sys_common_header.h <<'HEADER'
#pragma once
#define SYS_COMMON_HEADER_H
#include <arpa/inet.h>
#include <net/if.h>
#include <pthread.h>
#include <semaphore.h>
#include <stdint.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
#define NSTACKX_EXPORT extern
#define NSTACKX_EXPORT_VARIABLE
typedef int32_t SocketDesc;
HEADER

ctrl="$t2/nstackx_ctrl"
util="$t2/nstackx_util"
cc -std=gnu11 -O1 -ffunction-sections -fdata-sections -Wl,-dead_strip \
    -DDFINDER_SAVE_DEVICE_LIST -DDFINDER_DISTINGUISH_ACTIVE_PASSIVE_DISCOVERY \
    -Iinclude -I"$cjson" -I"$bounds/include" -I"$ctrl/interface" -I"$ctrl/include" \
    -I"$ctrl/include/coap_discover" -I"$util/interface" -I"$util/platform/unix" \
    "$here/reference.c" "$cjson/cJSON.c" \
    "$ctrl/core/json_payload.c" "$ctrl/core/nstackx_device.c" "$ctrl/core/nstackx_device_remote.c" \
    "$ctrl/core/nstackx_inet.c" "$ctrl/core/nstackx_statistics.c" "$util/core/nstackx_timer.c" \
    "$bounds/src/"{strcpy_s,strncpy_s,memcpy_s,memset_s,sprintf_s,vsprintf_s,secureprintoutput_a,securecutil}.c \
    -o public-reference
