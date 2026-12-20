# SPDX-License-Identifier: GPL-3.0-only
"""Generate a fresh, local emulator-only CatShare project from a pinned checkout.

Run from the anDrop repository root. Never patch the upstream working tree.
Usage: python3 scripts/research/union_prepare_emulator.py PATH_TO_CATSHARE
"""
from pathlib import Path
import argparse
import io
import re
import subprocess
import tarfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("upstream", type=Path)
args = parser.parse_args()
revision = "034a52b67fd1a5834c9cb3de2656dc244f3c3b3b"
archive = subprocess.check_output(["git", "-C", str(args.upstream), "archive", revision])
root = Path(__file__).resolve().parents[2] / "build" / "catshare-lab" / "emulator-project"
root.mkdir(parents=True, exist_ok=False)
with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
    tree.extractall(root, filter="data")
assets = root / "app/src/main/assets"
assets.mkdir(parents=True, exist_ok=True)
(assets / "CatShare-LICENSE.txt").write_bytes((root / "LICENSE").read_bytes())
app = root / "app/src/main/java/moe/reimu/catshare"

def replace(p,old,new):
    s=p.read_text()
    assert s.count(old)==1, (p,old,s.count(old))
    p.write_text(s.replace(old,new))
def span(p,start,end,new):
    s=p.read_text()
    a=s.index(start)
    b=s.index(end,a)
    p.write_text(s[:a]+new+s[b:])
p = root / "app/build.gradle.kts"
replace(p,'applicationIdSuffix = ".debug"','applicationIdSuffix = ".andropemu"\n            versionNameSuffix = "-anDrop-emu"')
replace(p,'CatShare (Debug)','CatShare Emulator')
replace(app/"AppSettings.kt",'context.getString(R.string.device_name_default_value)','"anDropLab"')
replace(app/"MyApplication.kt",'        instance = this','''        check(BuildConfig.DEBUG && android.os.Build.HARDWARE in setOf("ranchu", "goldfish")) {
            "Local Android emulator only"
        }
        instance = this''')
p = root / "app/src/main/AndroidManifest.xml"
for name in ["ACCESS_WIFI_STATE","CHANGE_WIFI_STATE","LOCAL_MAC_ADDRESS","NEARBY_WIFI_DEVICES"]:
    s=p.read_text()
    s,n=re.subn(r'    <uses-permission\s+android:name="android.permission.'+name+r'"[^>]*>\n','',s)
    assert n==1
    p.write_text(s)
span(app/"MainActivity.kt",'        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(\n                this, Manifest.permission.NEARBY_WIFI_DEVICES','        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(\n                this, Manifest.permission.POST_NOTIFICATIONS','')
span(app/"ShareActivity.kt",'        val wifiManager =','        val fileInfos =','')
replace(app/"ShareActivity.kt",'        ShizukuUtils.bindService()\n\n','')
p=app/"services"/"BaseP2pService.kt"
p.write_text('''package moe.reimu.catshare.services

import android.app.Service

// Emulator networking only. Do not initialize a Wi-Fi Direct manager.
abstract class BaseP2pService : Service()
''')
p=app/"services"/"GattServerService.kt"
span(p,'        ShizukuUtils.getMacAddress(this, "p2p0")','        startAdv()','')
p=app/"services"/"P2pReceiverService.kt"
span(p,'        if (!checkP2pPermissions())','        notificationManager =','')
span(p,'    private var p2pFuture =','    private val currentTaskLock =','')
span(p,'        val p2pConfig = WifiP2pConfig.Builder()', '                val sendRequestFuture', '''        client.use { client ->
            try {
                // Emulator alias for the development host's loopback. Use only synthetic offers.
                require(p2pInfo.port in 1024..65535)
                val hostPort = "10.0.2.2:${p2pInfo.port}"
                Log.i("CatShareEmu", "Emulated group owner on port ${p2pInfo.port}")

''')
replace(p,'                p2pManager.removeGroup(p2pChannel, null)\n                p2pManager.cancelConnect(p2pChannel, null)','                Log.i("CatShareEmu", "Finished virtual receiver session")')
p=app/"services"/"P2pSenderService.kt"
replace(p,'    private var groupInfoFuture = CompletableDeferred<WifiP2pGroup>()\n\n','')
span(p,'    @Suppress("DEPRECATION")\n    override fun onP2pBroadcast','    @SuppressLint("MissingPermission")\n    suspend fun runTask','')
replace(p,'                port = 0','''                // Local emulator loopback. Establish adb forward before sharing.
                host = "127.0.0.1"
                port = 38627''')
span(p,'            val groupInfo = p2pManager.requestGroupInfo','            val ssid =','')
span(p,'            val p2pConfig = WifiP2pConfig.Builder().setGroupOperatingBand','                withTimeoutReason(','''            try {
                val p2pMac = "02:00:00:00:00:00"
                Log.i("CatShareEmu", "Virtual sender on port $serverPort")

''')
span(p,'                try {\n                    p2pManager.removeGroupSuspend','            }\n        } finally {\n            wsCloseFuture.complete','''                Log.i("CatShareEmu", "Finished virtual sender session")
''')
for p in [app/"ShareActivity.kt",*(app/"services"/i for i in ["GattServerService.kt","P2pReceiverService.kt","P2pSenderService.kt"])]:
    s=p.read_text()
    s = re.sub(r'^import (android.net.wifi.[^\n]+|moe.reimu.catshare.utils.(ShizukuUtils|checkP2pPermissions|createGroupSuspend|connectSuspend|removeGroupSuspend|requestGroupInfo))\n','',s,flags=re.MULTILINE)
    p.write_text(s)

print(root)
