# SPDX-License-Identifier: GPL-3.0-only
"""Advance asyncio deadlines without depending on wall-clock scheduling."""
import asyncio
from contextlib import contextmanager
import itertools
from unittest.mock import patch


@contextmanager
def advancing_clock():
    loop = asyncio.get_running_loop()
    start, ticks = loop.time(), itertools.count()
    select = loop._selector.select
    # Advance even when readers are idle; callers can bound stalls with wait_for.
    with patch.object(loop, 'time', side_effect=lambda: start + next(ticks) * .0001), \
            patch.object(loop._selector, 'select', side_effect=lambda timeout=None: select(0)):
        yield
