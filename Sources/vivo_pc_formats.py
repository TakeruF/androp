# SPDX-License-Identifier: GPL-3.0-only
"""File metadata shared by VivoShare's TaskInfo offer and its PC profile.

This is distinct from the PC Suite file-manager upload. A MIME hint, including
the aggregate category, never authorizes a download or selects a save folder.
"""
from pathlib import Path

from file_types import file_mime_type
from photo_preview import mta_thumbnail_fields

_BINARY = 'application/octet-stream'
# PD2224 com.vivo.share.utils.o.k resolves the preferred extension of the
# MIME type before testing for txt/pdf/doc(x)/xls(x)/ppt(x).
_DOCUMENTS = frozenset(file_mime_type('file.' + ext)
                       for ext in ('txt', 'pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx'))
# VivoShare's file-backed source uses its own table for these extensions.
_VIVO_MIME = {
    '.m4a': 'audio/mpeg', '.wav': 'audio/x-wav', '.csv': 'text/comma-separated-values',
    '.bmp': 'image/x-ms-bmp', '.ts': 'video/mpeg',
}
# The singular "documentSize" and plural "documentsCount" are intentional.
_FIELDS = {
    'image': ('imageCount', 'imageSize'),
    'video': ('videoCount', 'videoSize'),
    'audio': ('audioCount', 'audioSize'),
    'document': ('documentsCount', 'documentSize'),
    'other': ('othersCount', 'othersSize'),
}


def offer_fields(files):
    """Accept trusted (basename, byte count) pairs from an immutable snapshot."""
    entries = []
    summary = {field: 0 for pair in _FIELDS.values() for field in pair}
    for name, size in files:
        if (not isinstance(name, str) or not name or Path(name).name != name
                or type(size) is not int or size < 0):
            raise ValueError('Invalid VivoShare item')
        mime = _VIVO_MIME.get(Path(name).suffix.lower()) or file_mime_type(name, fallback=_BINARY)
        entries.append({'name': name, 'mimeType': mime, 'size': size})
        category = mime.partition('/')[0]
        if category not in ('image', 'video', 'audio'):
            category = 'document' if mime in _DOCUMENTS else 'other'
        count, total = _FIELDS[category]
        summary[count] += 1
        summary[total] += size
    if not entries:
        raise ValueError('Empty VivoShare offer')
    # c6.b.b classifies even a one-item offer by family. Neither the MIME
    # of the first file nor a media-only category represents a mixed batch.
    aggregate = next((kind + '/*' for kind, (count, _) in _FIELDS.items()
                      if kind != 'other' and summary[count] == len(entries)), _BINARY)
    return {'mimeType': aggregate, 'file': entries, 'vivoOptionalParams': summary}


def thumbnail_fields(task_id, preview):
    """Describe only an available, bounded preview on the same task channel."""
    return mta_thumbnail_fields(task_id, preview, max_side=200)
