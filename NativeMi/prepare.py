# SPDX-License-Identifier: AGPL-3.0-only
"""从固定提交组装独立的 macOS 文件互传目标，保留上游 SDK 的账号认证实现。"""
from pathlib import Path
import subprocess, shutil
HERE = Path(__file__).resolve().parent
BUILD = HERE.parent / 'build'
UP = BUILD/'mi-upstream'
OUT = BUILD/'native-mi'
REV = '652d13943ac0f30c24e37d1416797ce376a53195'
if not UP.exists():
    BUILD.mkdir(exist_ok=True)
    subprocess.run(['git','clone','--depth','1','--sparse','--branch','v0.1.0',
                    'https://github.com/YunZiA/xiaomi-interconnect.git',UP], check=True)
    subprocess.run(['git','sparse-checkout','set','interconnect-sdk','src/services/file_transfer',
                    'src/services/micloud','src/host','src/runtime'], cwd=UP,check=True)
if subprocess.check_output(['git','rev-parse','HEAD'], cwd=UP,text=True).strip()!=REV:
    raise SystemExit('Unexpected SDK revision')
subprocess.run(['git','diff','--quiet','HEAD','--','src','interconnect-sdk'], cwd=UP,check=True)
SRC = OUT/'src'
SRC.mkdir(parents=True,exist_ok=True)
def emit(rel, text):
    dest = SRC/rel
    dest.parent.mkdir(exist_ok=True, parents=True)
    if not dest.exists() or dest.read_text()!=text: dest.write_text(text)
def vendor(name, ranges=None):
    raw = (UP/'src'/name).read_text()
    if ranges: raw=''.join(''.join(raw.splitlines(True)[a-1:b]) for a,b in ranges)
    return raw
for f in ['Cargo.toml','Cargo.lock']:
    if (HERE/f).exists(): shutil.copyfile(HERE/f,OUT/f)
for f in HERE.glob('*.rs'): emit(f.name,f.read_text())
emit('passport.rs',vendor('services/micloud/passport.rs',[(1,10),(21,28),(55,175),(696,701)]))
emit('qr_login.rs',vendor('services/micloud/qr_login.rs'))
emit('host/device_profile.rs',vendor('host/device_profile.rs',[(1,3),(18,106)]))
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
emit(base+'engine/mod.rs',engine)
emit('services_list.rs','pub fn services() -> Vec<interconnect_core::sdk::BusinessServiceInfo> { use interconnect_core::sdk::BusinessServiceInfo; vec![\n'+vendor('runtime/service_registration.rs',[(51,113)])+']}\n')
adapter=vendor(base+'channel_adapter.rs').replace('medium_policy: MediumPolicy::Any','medium_policy: MediumPolicy::WlanOnly').replace('trust_policy: TrustPolicy::Authenticated','trust_policy: TrustPolicy::SameAccount')
guard='if ctx.direction == interconnect_core::sdk::ChannelDirection::Outbound {'
assert adapter.count(guard)==1
receive='super::channel_socket::serve_mishare_stream('
assert adapter.count(receive)==1
adapter=adapter.replace(receive, 'let _incoming = crate::network::InboundStream::begin();\n        '+receive)
emit(base+'channel_adapter.rs',adapter.replace(guard,'''anyhow::ensure!(ctx.medium == interconnect_core::sdk::MediumKind::Wlan &&
            ctx.trust == interconnect_core::sdk::AuthenticatedTrust::SameAccount &&
            ctx.authenticated_account.is_some(), "Expected authenticated same-account WLAN");
        '''+guard))

# Reuse the upstream native service declarations with no shared or clipboard services.
mac=vendor('runtime/service_registration/macbook.rs').split('#[cfg(test)]',1)[0]
emit('macbook_services.rs',mac.replace('use super::{BusinessServiceInfo, DeviceMode};',
    'use interconnect_core::sdk::BusinessServiceInfo; use crate::host::device_profile::DeviceMode;'))
