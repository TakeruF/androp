// SPDX-License-Identifier: GPL-3.0-only
// In-memory adapter between the public full and Mini NSTACKX CoAP paths.
#include <arpa/inet.h>
#include <netdb.h>
#include <semaphore.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "mini_discover/coap_adapter.h"

#define DFINDER_LOGE(...) ((void)0)
#define DFINDER_LOGW(...) ((void)0)
#define DFINDER_LOGD(...) ((void)0)
#define DFINDER_LOGI(...) ((void)0)
#define DFINDER_MGT_REQ_LOG(...) ((void)0)
#define IncStatistics(...) ((void)0)
#define Coverity_Tainted_Set(...) ((void)0)
#define EOK 0
#define NSTACKX_EOK 0
#define NSTACKX_EFAILED (-1)
#define NSTACKX_EINVAL (-2)
#define COAP_RXBUFFER_SIZE 1472
#define COAP_INVALID_MID (-1)
#define COAP_PROTO_RELIABLE(proto) ((proto) != COAP_PROTO_UDP)

static int memcpy_s(void *dst, size_t cap, const void *src, size_t n)
{
    if (n > cap) {
        return 1;
    }
    memcpy(dst, src, n);
    return EOK;
}

static int memset_s(void *dst, size_t cap, int byte, size_t n)
{
    if (n > cap) {
        return 1;
    }
    memset(dst, byte, n);
    return EOK;
}

#define sprintf_s snprintf
#include "mini_discover/coap_adapter.c"

typedef enum { COAP_PROTO_UDP } coap_proto_t;
typedef enum { COAP_URI_SCHEME_COAP } scheme_t;
typedef int coap_mid_t;
typedef struct { const uint8_t *s; size_t length; } coap_str_const_t;
typedef CoapBuffer coap_string_t;
typedef struct { coap_str_const_t host, path; scheme_t scheme; } coap_uri_t;
typedef struct {
    socklen_t size;
    union { struct sockaddr sa; struct sockaddr_in sin; struct sockaddr_in6 sin6; } addr;
} coap_address_t;
typedef struct coap_session_t { coap_address_t local, remote; } coap_session_t;
typedef struct { unsigned integer, fractional; } coap_fixed_point_t;
typedef struct {
    CoapPacketParam header;
    CoapOption options[2];
    CoapBuffer payload;
} coap_pdu_t;
typedef void coap_resource_t;
typedef void coap_context_t;
struct LocalIface { const char *address; };
typedef struct { coap_context_t *ctx; struct LocalIface *iface; } CoapCtxType;

enum {
    COAP_MESSAGE_CON = COAP_TYPE_CON, COAP_REQUEST_POST = COAP_METHOD_POST,
    COAP_OPTION_URI_HOST = DISCOVERY_MSG_URI_HOST, COAP_OPTION_URI_PATH = DISCOVERY_MSG_URI_PATH,
    COAP_RESPONSE_CODE_CREATED = COAP_RESPONSE_201,
};

static struct LocalIface iface = {"192.168.30.3"};
static CoapCtxType context = { .iface = &iface };
static coap_session_t session;
static coap_pdu_t outgoing;
static const char *identity;
static const char *module;
static CoapBuffer input;
static unsigned callback_count;
static char request_wire[1024], response_wire[1024];
static size_t request_size, response_size;

static CoapCtxType *LocalIfaceGetCoapCtxByRemoteIp(const struct in_addr *remote, uint8_t type)
{
    return remote && type == 0 ? &context : NULL;
}
static const char *GetLocalDeviceId(void) { return identity; }
static uint8_t GetLocalIfaceAf(const struct LocalIface *local) { return local ? AF_INET : AF_UNSPEC; }
static const char *GetLocalIfaceIpStr(const struct LocalIface *local) { return local->address; }

// The harness accepts the one numeric IPv4 URI produced by CoapSendServiceMsg.
static int coap_split_uri(const unsigned char *uri, size_t len, coap_uri_t *value)
{
    static const char prefix[] = "coap://";
    const uint8_t *host = uri + sizeof(prefix) - 1;
    const uint8_t *path = (const uint8_t *)strchr((const char *)host, '/');
    if (strncmp((const char *)uri, prefix, sizeof(prefix) - 1) || !path || path == host) {
        return -1;
    }
    value->host = (coap_str_const_t){ host, (size_t)(path - host) };
    value->path = (coap_str_const_t){ path + 1, (size_t)(uri + len - path - 1) };
    printf("uri=%s\n", (const char *)uri);
    return 0;
}
static int numeric_getaddrinfo(const char *addr, const char *port, const struct addrinfo *hints,
    struct addrinfo **result)
{
    struct addrinfo numeric = *hints;
    numeric.ai_flags |= AI_NUMERICHOST | AI_NUMERICSERV;
    return getaddrinfo(addr, port, &numeric, result);
}
#define getaddrinfo numeric_getaddrinfo

static void coap_address_init(coap_address_t *addr) { memset(addr, 0, sizeof(*addr)); }
static coap_session_t *coap_session_get_by_peer(coap_context_t *ctx, const coap_address_t *dst, int index)
{
    return NULL; // No cached session at the first request.
}
static coap_session_t *coap_new_client_session(coap_context_t *ctx, const coap_address_t *src,
    const coap_address_t *dst, coap_proto_t proto)
{
    if (!src || !dst || src->addr.sa.sa_family != AF_INET || dst->addr.sa.sa_family != AF_INET) {
        return NULL;
    }
    session = (coap_session_t){*src, *dst};
    printf("source_port=%u\ndestination_port=%u\n", ntohs(src->addr.sin.sin_port),
        ntohs(dst->addr.sin.sin_port));
    return &session;
}
static coap_session_t *coap_session_reference(coap_session_t *s) { return s; }
static void coap_session_release(coap_session_t *s) {}
static void coap_session_set_ack_timeout(coap_session_t *s, coap_fixed_point_t v) {}
static void coap_session_set_ack_random_factor(coap_session_t *s, coap_fixed_point_t v) {}
static void coap_session_set_max_retransmit(coap_session_t *s, unsigned n) {}

static coap_pdu_t *coap_new_pdu(uint8_t type, uint8_t code, coap_session_t *s)
{
    outgoing.header = (CoapPacketParam){ .protocol = COAP_UDP, .type = type, .code = code,
        .msgId = CoapSoftBusMsgId(), .options = outgoing.options };
    return &outgoing;
}
static size_t coap_add_token(coap_pdu_t *pdu, size_t n, const uint8_t *data)
{
    abort(); // FillCoapRequest must leave the token empty.
}
static size_t coap_add_option(coap_pdu_t *pdu, uint16_t tag, size_t n, const uint8_t *data)
{
    if (!n || pdu->header.optionsNum >= 2) {
        abort();
    }
    pdu->options[pdu->header.optionsNum++] = (CoapOption){data, (uint32_t)n, tag};
    return n;
}
static int coap_add_data(coap_pdu_t *pdu, size_t len, const uint8_t *data)
{
    pdu->payload = (CoapBuffer){data, (uint32_t)len};
    return 1;
}
static coap_mid_t coap_pdu_get_mid(const coap_pdu_t *pdu) { return pdu->header.msgId; }

static size_t serialize(const coap_pdu_t *pdu, char *bytes, uint32_t cap)
{
    CoapPacket packet = {0};
    CoapReadWriteBuffer out = { .readWriteBuf = bytes, .size = cap };
    const CoapBuffer *payload = pdu->payload.len ? &pdu->payload : NULL;
    return CoapSoftBusEncode(&packet, &pdu->header, payload, &out) == 0 ? out.len : 0;
}

static coap_mid_t coap_send(coap_session_t *s, coap_pdu_t *pdu)
{
    request_size = serialize(pdu, request_wire, sizeof(request_wire));
    return request_size ? pdu->header.msgId : COAP_INVALID_MID;
}
static int coap_get_data(const coap_pdu_t *pdu, size_t *len, const uint8_t **data)
{
    *len = pdu->payload.len;
    *data = pdu->payload.buffer;
    return *len != 0;
}
static uint8_t RefreshMsgIdList(coap_mid_t id) { return 1; } // First delivery only.
static const coap_address_t *coap_session_get_addr_remote(const coap_session_t *s) { return &s->remote; }
static void coap_pdu_set_code(coap_pdu_t *pdu, uint8_t code) { pdu->header.code = code; }
static void on_message(const char *m, const char *id, const uint8_t *body, uint32_t len, const char *ip)
{
    if (strcmp(m, module) || strcmp(id, identity) || len != input.len ||
        memcmp(body, input.buffer, len) || strcmp(ip, iface.address)) {
        abort();
    }
    callback_count++;
}
static struct {
    void (*onMsgReceived)(const char *, const char *, const uint8_t *, uint32_t, const char *);
} g_parameter = {on_message};

#include "wire.inc"

int main(int argc, char **argv)
{
    uint8_t body[NSTACKX_MAX_SENDMSG_DATA_LEN + 1];
    size_t len = fread(body, 1, sizeof(body), stdin);
    const char *target = "192.168.30.2";
    struct in_addr address;
    if (argc != 3 || ferror(stdin) || !len || len >= sizeof(body) ||
        strlen(argv[1]) >= NSTACKX_MAX_MODULE_NAME_LEN ||
        strlen(argv[2]) >= NSTACKX_MAX_DEVICE_ID_LEN || inet_pton(AF_INET, target, &address) != 1) {
        return 2;
    }
    module = argv[1];
    identity = argv[2];
    input = (CoapBuffer){body, (uint32_t)len};
    MsgCtx msg = {.moduleName = module, .data = body, .len = (uint32_t)len};
    if (CoapSendServiceMsg(&msg, target, &address) != NSTACKX_EOK) {
        return 3;
    }

    CoapPacket decoded = { .protocol = COAP_UDP };
    if (CoapSoftBusDecode(&decoded, (uint8_t *)request_wire, (uint32_t)request_size) != 0) {
        return 4;
    }
    coap_pdu_t request = { .header.msgId = decoded.header.varSection.msgId, .payload = decoded.payload };
    coap_pdu_t response = { .header = {.type = COAP_TYPE_ACK, .msgId = request.header.msgId} };
    coap_session_t receiver = { .remote = session.local };
    if (HndPostServiceMsgEx(NULL, &receiver, &request, NULL, &response) != NSTACKX_EOK) {
        return 5;
    }
    response_size = serialize(&response, response_wire, sizeof(response_wire));
    if (response_size != 4 || callback_count != 1) {
        return 6;
    }
    printf("callback=%u\nrequest=", callback_count);
    for (size_t i = 0; i < request_size; i++) {
        printf("%02x", (unsigned char)request_wire[i]);
    }
    printf("\nresponse=");
    for (size_t i = 0; i < response_size; i++) {
        printf("%02x", (unsigned char)response_wire[i]);
    }
    puts("");
    return 0;
}
