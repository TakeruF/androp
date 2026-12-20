# SPDX-License-Identifier: GPL-3.0-only
"""Deterministic directory archive for offline sender and receiver tests."""
from io import BytesIO
from zipfile import ZipFile, ZipInfo


def batch():
    archive = BytesIO()
    with ZipFile(archive, 'w') as out:
        for name, data in [
            ('資料/日本語/説明.txt', '内容確認'.encode()),
            ('資料/中文/说明.txt', '校验文件'.encode()),
            ('資料/空のフォルダ/', b''),
            ('資料/空.bin', b''),
        ]:
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (0o40700 if entry.is_dir() else 0o100600) << 16
            out.writestr(entry, data)
    return [('日本語.txt', '送信テスト'.encode()),
            ('中文.txt', '传输测试'.encode()),
            ('資料 文件夹.zip', archive.getvalue())]
