# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""从固定提交组装独立的 macOS 文件互传目标，保留上游 SDK 的账号认证实现。"""
from pathlib import Path
import hashlib, subprocess, shutil, sys
HERE = Path(__file__).resolve().parent
BUILD = HERE.parent / 'build'
UP = BUILD/'mi-upstream'
OUT = BUILD/'native-mi'
REV = '652d13943ac0f30c24e37d1416797ce376a53195'
URL = 'https://github.com/YunZiA/xiaomi-interconnect'
# AGPL-3.0 第 5 条（a）要求注明修改者、修改事实与日期。完整说明见 NativeMi/CHANGES.md。
MARK = ('// SPDX-License-Identifier: AGPL-3.0-only\n'
        f'// From XiaomiInterconnect v0.1.0, {URL} commit {REV}\n'
        '// Source file: {origin}\n'
        '// Modified for anDropMi on 2026-12-30 by marktiwnzhao and anDrop contributors: {change}\n'
        '// See NativeMi/CHANGES.md.\n')
def check_upstream():
    """逐个核对 Git 对象 ID。源码包不含 .git，校验方式与克隆的仓库相同。"""
    for line in (HERE/'upstream-files.txt').read_text().splitlines():
        blob, name = line.split('  ', 1)
        path = UP/name
        if not path.is_file():
            raise SystemExit(f'Missing upstream SDK file: {name}')
        data = path.read_bytes()
        if hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest() != blob:
            raise SystemExit(f'Upstream SDK file differs from {REV}: {name}')
if not UP.exists():
    BUILD.mkdir(exist_ok=True)
    subprocess.run(['git','clone','--depth','1','--sparse','--branch','v0.1.0', URL+'.git', UP], check=True)
    subprocess.run(['git','sparse-checkout','set','interconnect-sdk','src/services/file_transfer',
                    'src/services/micloud','src/host','src/runtime'], cwd=UP,check=True)
if (UP/'.git').exists() and subprocess.check_output(['git','rev-parse','HEAD'], cwd=UP,text=True).strip()!=REV:
    raise SystemExit('Unexpected SDK revision')
check_upstream()
if '--check' in sys.argv[1:]:
    print(f'Upstream SDK matches {REV}')
    raise SystemExit
SRC = OUT/'src'
if SRC.exists(): shutil.rmtree(SRC)
SRC.mkdir(parents=True)
def emit(rel, text, origin=None, change=None):
    dest = SRC/rel
    dest.parent.mkdir(exist_ok=True, parents=True)
    if change: text = MARK.format(origin=origin, change=change) + text
    dest.write_text(text)
def vendor(name, ranges=None):
    raw = (UP/'src'/name).read_text()
    if ranges: raw=''.join(''.join(raw.splitlines(True)[a-1:b]) for a,b in ranges)
    return raw
for f in ['Cargo.toml','Cargo.lock']: shutil.copyfile(HERE/f,OUT/f)
for f in HERE.glob('*.rs'): emit(f.name,f.read_text())
emit('passport.rs',vendor('services/micloud/passport.rs',[(1,10),(21,28),(55,175),(696,701)]),
     'src/services/micloud/passport.rs','excerpt of the QR sign-in parts')
emit('qr_login.rs',vendor('services/micloud/qr_login.rs'))
emit('host/device_profile.rs',vendor('host/device_profile.rs',[(1,3),(18,106)]),
     'src/host/device_profile.rs','excerpt')
base='services/file_transfer/'
for name in ('protocol','protocol/','channel_adapter','channel_socket','channel_socket/','channel_inbound','channel_wire','confirmation','receive_gate','engine/outbound_native','engine/outbound_negotiated','engine/outbound_negotiated/'):
    path=UP/'src'/base
    files=(path/name).glob('*.rs') if name.endswith('/') else [path/(name+'.rs')]
    for f in files:
        rel=str(f.relative_to(UP/'src'))
        emit(rel,vendor(rel))
engine=vendor(base+'engine/mod.rs',[(1,9),(13,30),(32,904)])
engine=engine.replace('use super::{pc_http, protocol};','use super::protocol;')
engine=''.join(line for line in engine.splitlines(True) if 'pc_tasks:' not in line)
emit(base+'engine/mod.rs',engine,'src/'+base+'engine/mod.rs','excerpt; PC HTTP transfers removed')
emit('services_list.rs','pub fn services() -> Vec<interconnect_core::sdk::BusinessServiceInfo> { use interconnect_core::sdk::BusinessServiceInfo; vec![\n'+vendor('runtime/service_registration.rs',[(51,113)])+']}\n',
     'src/runtime/service_registration.rs','service list excerpt wrapped in a function')
adapter=vendor(base+'channel_adapter.rs').replace('medium_policy: MediumPolicy::Any','medium_policy: MediumPolicy::WlanOnly').replace('trust_policy: TrustPolicy::Authenticated','trust_policy: TrustPolicy::SameAccount')
guard='if ctx.direction == interconnect_core::sdk::ChannelDirection::Outbound {'
assert adapter.count(guard)==1
receive='super::channel_socket::serve_mishare_stream('
assert adapter.count(receive)==1
adapter=adapter.replace(receive, 'let _incoming = crate::network::InboundStream::begin();\n        '+receive)
emit(base+'channel_adapter.rs',adapter.replace(guard,'''anyhow::ensure!(ctx.medium == interconnect_core::sdk::MediumKind::Wlan &&
            ctx.trust == interconnect_core::sdk::AuthenticatedTrust::SameAccount &&
            ctx.authenticated_account.is_some(), "Expected authenticated same-account WLAN");
        '''+guard),'src/'+base+'channel_adapter.rs','WLAN and same-account only; inbound streams tracked')

# Reuse the upstream native service declarations with no shared or clipboard services.
mac=vendor('runtime/service_registration/macbook.rs').split('#[cfg(test)]',1)[0]
emit('macbook_services.rs',mac.replace('use super::{BusinessServiceInfo, DeviceMode};',
    'use interconnect_core::sdk::BusinessServiceInfo; use crate::host::device_profile::DeviceMode;'),
     'src/runtime/service_registration/macbook.rs','imports adapted; tests removed')
