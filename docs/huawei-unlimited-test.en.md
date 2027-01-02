# Huawei Share large-batch validation notes

[简体中文](huawei-unlimited-test.md) · English

This work started as local validation of 1.3.1 (13101) and shipped in 1.3.2 (13200). The 40-file/20-file method below records the early validation. In 1.3.2, send preparation opens and closes one file at a time, as described at the end.

The former product limits were removed for both directions: 16 files, 16 MiB received, and 4 GiB per file / 16 GiB total sent. Limits from the DFile wire format, such as uint16 file counts and IDs and uint32 data sequence numbers, still apply. So do the preview allowance, free disk space, the operating system and the peer device. Transfers of any size are not guaranteed to succeed.

Send preparation first opened 40 source files. After every 20 files processed, it closed those 20 and opened the next 20. At most one output file was open for copying. Data is read and written 1 MiB at a time and never loaded into memory in full. Receiving also writes to disk as data arrives, with at most 40 write handles. At that limit, the oldest 20 are closed. Verification during the final save also handles 1 MiB at a time. Authentication of received data, size and file name checks, safe saving and hash verification after saving are unchanged.

The fixed limits on received frames and total transfer time, which blocked large batches, were removed. The inactivity timeout remains. The allowance for photo previews was raised to 64 MiB, separate from file contents.

Validation: 200 generated files, about 48 MiB in total with a largest file of 48 MiB, made a round trip over encrypted sockets. This confirmed every SHA-256, the DONE ACK and a transfer beyond the former frame limit. Tests also cover send preparation with a soft limit of 256 file descriptors, opening 40 files and refilling 20 at a time, and closing files after a failure. The test Mac had 32 GB of memory. Responsiveness on an 8 GB Mac and a 200-file transfer with a Huawei device remain unverified.

To check on real devices:

- Send and receive 200 files, Huawei → Mac and Mac → Huawei.
- Matching count, sizes and contents, with a selection that includes empty files, Japanese file names, photos and videos.
- Memory use, responsiveness, cancellation and retry during a transfer.
- After a failure, export the diagnostic log of that transfer from Settings.

To return to the earlier public version 1.3.1, quit the app and replace the whole app from the official DMG. Keep your settings and trusted devices.

## Changes in 1.3.2 (13200)

When receiving from Huawei, anDrop first confirms that all file names and the total size match what was accepted. Each file then moves to the save location as soon as it has been received, authenticated and verified by size and hash. Unfinished files stay in a hidden temporary area. A file whose name already exists is saved under another name.

After a cancellation or connection error, files already verified and moved are kept. As before, a transfer is marked complete only after every file and the final DONE ACK are confirmed. This was at first a code change only and was later applied to 1.3.2 as part of a requested update.

As requested, send preparation in 1.3.2 changed from rotating 40/20 files to opening and closing one file at a time. The Huawei receiving socket reads ahead up to 64 KiB and handles DFile frames already in the buffer without waiting for the network. This is included in 1.3.2, but a speed improvement on real devices is unconfirmed. For the similar Android change, see [Android streaming](android-streaming.en.md).
