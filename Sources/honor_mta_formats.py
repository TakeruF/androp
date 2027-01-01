# SPDX-License-Identifier: GPL-3.0-only
"""HONOR MTA sendRequest fields, independent of the DTCP binary preview."""
from pathlib import Path

from file_types import file_mime_type
from photo_preview import mta_thumbnail_fields as thumbnail_fields

__all__ = ('offer_fields', 'thumbnail_fields')


def offer_fields(files):
    """Follow HnNearby's nw2.o and nw2.F using immutable basename/size pairs."""
    entries = []
    for name, size in files:
        if (not isinstance(name, str) or not name.strip() or name in ('.', '..')
                or Path(name).name != name or '\\' in name or '\x00' in name
                or type(size) is not int or not 0 <= size < 2**63):
            raise ValueError('Invalid HONOR offer item')
        mime = file_mime_type(name, fallback='application/octet-stream')
        entries.append({'name': name, 'mimeType': mime, 'size': size})
    if not entries:
        raise ValueError('Empty HONOR offer')
    types = {entry['mimeType'] for entry in entries}
    families = {mime.partition('/')[0] for mime in types}
    if len(types) == 1:
        aggregate = entries[0]['mimeType']
    elif len(families) == 1:
        aggregate = next(iter(families)) + '/*'
    else:
        aggregate = '*'
    return {'file': entries, 'mimeType': aggregate}
