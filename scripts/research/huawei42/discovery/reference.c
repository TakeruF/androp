// SPDX-License-Identifier: GPL-3.0-only
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "json_payload.h"
#include "nstackx_device_local.h"
#include "nstackx_device_remote.h"
#include "nstackx_error.h"
#include "nstackx_log.h"
#include "nstackx_util.h"

static cJSON *found;
NstakcxLogCallback g_nstackxLogCallBack;

uint32_t GetLogLevel(void) { return 0; }

void ClockGetTime(clockid_t id, struct timespec *ts)
{
    assert(clock_gettime(id, ts) == 0);
}

int32_t PthreadMutexLock(pthread_mutex_t *mutex) { return pthread_mutex_lock(mutex); }
int32_t PthreadMutexUnlock(pthread_mutex_t *mutex) { return pthread_mutex_unlock(mutex); }

void NotifyDFinderMsgRecver(DFinderMsgType type)
{
    fprintf(stderr, "Unexpected DFinder event %d\n", type);
    abort();
}

bool GetIsNotifyPerDevice(void) { return false; }
uint8_t CoapDiscoverRequestOngoing(void) { return NSTACKX_TRUE; }

int32_t ShouldAutoReplyUnicast(uint8_t businessType)
{
    assert(businessType == NSTACKX_BUSINESS_TYPE_NULL);
    return NSTACKX_TRUE;
}

DeviceInfo *GetLocalDeviceInfo(void) { return NULL; }

struct LocalIface {
    NSTACKX_InterfaceInfo info;
};

const char *GetLocalIfaceIpStr(const struct LocalIface *iface)
{
    return iface->info.networkIpAddr;
}

const char *GetLocalIfaceName(const struct LocalIface *iface)
{
    return iface->info.networkName;
}

static cJSON *device_json(const NSTACKX_DeviceInfo *device)
{
    cJSON *result = cJSON_CreateObject();
    cJSON *reserved = cJSON_Parse(device->reservedInfo);
    assert(result && reserved);
    assert(cJSON_AddStringToObject(result, "deviceId", device->deviceId));
    assert(cJSON_AddStringToObject(result, "name", device->deviceName));
    assert(cJSON_AddNumberToObject(result, "deviceType", device->deviceType));
    assert(cJSON_AddNumberToObject(result, "mode", device->mode));
    assert(cJSON_AddNumberToObject(result, "businessType", device->businessType));
    assert(cJSON_AddItemToObject(result, "capabilities",
        cJSON_CreateIntArray((const int *)device->capabilityBitmap, device->capabilityBitmapNum)));
    assert(cJSON_AddItemToObject(result, "reservedInfo", reserved));
    return result;
}

void NotifyDeviceListChanged(const NSTACKX_DeviceInfo *devices, uint32_t count)
{
    assert(devices && count == 1);
}

void NotifyDeviceFound(const NSTACKX_DeviceInfo *devices, uint32_t count)
{
    assert(count == 1 && !found);
    found = device_json(devices);
}

int main(void)
{
    uint8_t payload[2048];
    size_t length = fread(payload, 1, sizeof(payload), stdin);
    assert(length > 1 && length < sizeof(payload) && payload[length - 1] == 0);
    assert(memchr(payload, 0, length - 1) == NULL);

    DeviceInfo device = {0};
    char *reply_url = NULL;
    int parsed = ParseServiceDiscover(payload, &device, &reply_url);
    assert(parsed == NSTACKX_EOK && !reply_url);
    assert(device.businessType == NSTACKX_BUSINESS_TYPE_NULL);
    assert(device.seq.seqType == DFINDER_SEQ_TYPE_NONE);
    device.discoveryType = NSTACKX_DISCOVERY_TYPE_ACTIVE;

    struct LocalIface receiver = {.info = {.networkName = "wlan0", .networkIpAddr = "192.168.53.3"}};
    assert(strlcpy(device.networkName, receiver.info.networkName, sizeof(device.networkName))
        < sizeof(device.networkName));
    CoapCtxType context = {.iface = &receiver};
    uint32_t share = 256;
    assert(RemoteDeviceListInit() == NSTACKX_EOK);
    SetMaxDeviceNum(NSTACKX_MAX_DEVICE_NUM);
    assert(SetFilterCapability(1, &share) == NSTACKX_EOK);
    int report = ReportDiscoveredDevice(&context, &device, 0, 0);
    NSTACKX_DeviceInfo notify = {0};
    int serialize = GetNotifyDeviceInfo(&notify, &device);
    NSTACKX_DeviceInfo entry = {0};
    uint32_t listed = 1;
    GetDeviceList(&entry, &listed, true);

    cJSON *row = cJSON_CreateObject();
    assert(row);
    assert(cJSON_AddNumberToObject(row, "parsedIpFamily", device.netChannelInfo.wifiApInfo.af));
    assert(cJSON_AddNumberToObject(row, "report", report));
    assert(cJSON_AddNumberToObject(row, "serialize", serialize));
    assert(cJSON_AddNumberToObject(row, "stored", GetRemoteNodeCount()));
    assert(cJSON_AddItemToObject(row, "found", found ? found : cJSON_CreateNull()));
    assert(cJSON_AddItemToObject(row, "listed", listed ? device_json(&entry) : cJSON_CreateNull()));
    char *output = cJSON_PrintUnformatted(row);
    assert(output);
    puts(output);
    cJSON_free(output);
    cJSON_Delete(row);
    RemoteDeviceListDeinit();
    return EXIT_SUCCESS;
}
