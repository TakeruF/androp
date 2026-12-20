// SPDX-License-Identifier: GPL-3.0-only
// Opt-in, loopback-only compatibility peer for the pinned Mac DFile.
// The existing public T2Stack heartbeat emits only optional backpressure,
// which this older peer cannot negotiate. This test receiver additionally
// reports new, successfully written data on the original heartbeat timer.
#include "nstackx_dfile_retransmission.h"
#include "nstackx_dfile_session.h"
#include <string.h>

void __real_SendFileDataAck(DFileTrans *trans, DFileReceiveState *next);
void __wrap_SendFileDataAck(DFileTrans *trans, DFileReceiveState *next)
{
    // This fixture process accepts exactly one transfer and exits.
    static uint64_t reported, previous_frames;
    struct timespec before = trans->heartBeatTs;
    uint64_t frames = trans->receivedDataFrameCnt - previous_frames;
    previous_frames = trans->receivedDataFrameCnt;
    __real_SendFileDataAck(trans, next);
    int64_t elapsed = (trans->heartBeatTs.tv_sec - before.tv_sec) * 1000000000LL +
                      (trans->heartBeatTs.tv_nsec - before.tv_nsec);
    if (trans->isSender || !frames || elapsed <= 0 || trans->allFileDataReceived ||
            trans->recvState != STATE_SEND_FILE_DATA_ACK || CapsTcp(trans->session) ||
            CapsNoRW(trans->session)) return;
    uint64_t total, written;
    if (FileManagerGetTransUpdateInfo(trans->fileManager, trans->transId, &total, &written) != NSTACKX_EOK ||
            written <= reported || written >= total) return;

    // Observed body: 16-bit receive rate in frames per 5 ms send cycle
    // followed by four zero bytes when no retransmission is requested.
    // Only the receiver generates this. DONE and verification are unchanged.
    uint64_t rate = (frames * DATA_FRAME_SEND_INTERVAL_MS * 1000000 + elapsed - 1) / elapsed;
    uint8_t message[sizeof(DFileFrameHeader) + 6] = {0};
    DFileFrameHeader *header = (DFileFrameHeader *)message;
    header->type = NSTACKX_DFILE_FILE_DATA_ACK_FRAME;
    header->length = htons(6);
    uint16_t hint = htons(rate > UINT16_MAX ? UINT16_MAX : (uint16_t)rate);
    memcpy(message + sizeof(*header), &hint, sizeof(hint));
    if (SendFrame(trans, message, sizeof(message), NULL, next) == NSTACKX_EOK)
        reported = written;
}
