# SPDX-License-Identifier: GPL-3.0-only
"""MiShare Union sendRequest. Lyra's protobuf uses a different file list."""
from pathlib import Path

from file_types import file_mime_type
from photo_preview import mta_thumbnail_fields


def offer_fields(files):
    """Match MiShare 5.5.0 FileTransferConfig.fromClipData without sending URIs."""
    types = []
    for name, size in files:
        if (not isinstance(name, str) or not name.strip() or name in ('.', '..')
                or Path(name).name != name or '\\' in name or '\x00' in name
                or type(size) is not int or not 0 <= size < 2**63):
            raise ValueError('Invalid Xiaomi offer item')
        types.append(file_mime_type(name, fallback='*/*'))
    if not types:
        raise ValueError('Empty Xiaomi offer')
    # 0x36d4a6–0x36d4e8. All-media selections retain the *first* concrete
    # MIME, even for different formats. Other batches clear the preview.
    if len(types) > 1 and not all(t.startswith(('image/', 'video/')) for t in types):
        return {'mimeType': '*/*'}
    return {'mimeType': types[0]}


def thumbnail_fields(task_id, preview):
    """MiShare 5.5.0 uses a relative URL and PNG bytes for the first media item."""
    return mta_thumbnail_fields(task_id, preview, image_format='png')
