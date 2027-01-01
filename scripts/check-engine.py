#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026-2027 anDrop contributors
"""Check that a packaged engine was built from the Python files in a source tree.

build.py --ui-only reuses an engine, for example one made for the other
processor. Needs PyInstaller and the Python minor version used for the engine.
"""
from pathlib import Path
import argparse
import marshal
import types

PROJECT = ('lyra_', 'huawei_', 'vivo_', 'vendor_', 'xiaomi_', 'oppo_', 'honor_', 'union_')


def normal(code):
    """Describe compiled code without file names, which differ between builds."""
    def constant(value):
        if isinstance(value, types.CodeType):
            return normal(value)
        return type(value).__name__, sorted(map(repr, value)) if isinstance(value, frozenset) else repr(value)
    return (code.co_code, code.co_names, code.co_varnames, code.co_freevars, code.co_cellvars, code.co_flags,
            code.co_argcount, code.co_kwonlyargcount, code.co_qualname, code.co_firstlineno, [constant(c) for c in code.co_consts])


def differences(engine, root):
    """Return project files whose packaged code differs from the source tree."""
    from PyInstaller.archive.readers import CArchiveReader
    engine, root, wrong = Path(engine), Path(root), []
    archive = CArchiveReader(str(engine/'anDropEngine'))
    modules = archive.open_embedded_archive(next(n for n in archive.toc if n.startswith('PYZ')))
    sources = {path.stem: path for path in (root/'Sources').glob('*.py')}
    for name, path in sorted(sources.items()):
        if name == 'engine':
            packaged = marshal.loads(archive.extract('engine'))
        elif name in modules.toc:
            packaged = modules.extract(name)
        else:
            continue  # Not imported by the engine.
        if normal(compile(path.read_bytes(), path.name, 'exec', dont_inherit=True, optimize=0)) != normal(packaged):
            wrong.append(path.name)
    wrong += [f'{name}.py (no source)' for name in modules.toc if name.startswith(PROJECT) and name not in sources]
    scripts = sorted((engine/'_internal/huawei').glob('*.py'))
    wrong += [path.name for path in scripts if not (root/'scripts'/path.name).is_file()
              or path.read_bytes() != (root/'scripts'/path.name).read_bytes()]
    return wrong if scripts else wrong + ['huawei scripts missing']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine', type=Path, help='Contents/Resources/Engine of an app')
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1], help='source tree')
    args = parser.parse_args()
    found = differences(args.engine, args.root)
    if found:
        raise SystemExit('The engine was not built from this source: ' + ', '.join(found))
    print('The engine matches the source files.')
