# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

from pathlib import Path
import hashlib, json, os, platform, plistlib, re, runpy, shutil, subprocess, sys, tempfile
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'scripts'))
import source_manifest
PR4_MULTI_BETA='--pr4-multi-beta' in sys.argv[1:]
if PR4_MULTI_BETA and sys.argv[1:]!=['--pr4-multi-beta']:
 raise SystemExit('--pr4-multi-beta must be used on its own')
APP_STORE='--app-store' in sys.argv
USE_SPARKLE=not (APP_STORE or PR4_MULTI_BETA)
APP_NAME='anDrop Beta' if PR4_MULTI_BETA else 'anDrop'
if PR4_MULTI_BETA:
 FINAL=ROOT/'build'/f'{APP_NAME}.app'
 if FINAL.parent.is_symlink() or FINAL.exists() or FINAL.is_symlink():
  raise SystemExit(f'Refusing to overwrite or redirect the PR4 Multi Beta output: {FINAL}')
 FINAL.parent.mkdir(parents=True,exist_ok=True)
 staging=tempfile.TemporaryDirectory(prefix='.androp-pr4-multi-beta-',dir=FINAL.parent)
 APP=Path(staging.name)/FINAL.name
else:
 FINAL=Path(os.environ.get('ANDROP_OUTPUT',str(ROOT/'build/anDrop.app'))).resolve()
 APP=Path(tempfile.mkdtemp(prefix='androp-build-'))/'anDrop.app'
BUILD_WORK=APP.parent if PR4_MULTI_BETA else ROOT/'build'
IDENTITY=os.environ.get('ANDROP_SIGN_IDENTITY','-')
CONFIG=json.loads((ROOT/'release.json').read_text())
BUNDLE_ID='com.takeruf.anDrop.beta' if PR4_MULTI_BETA else os.environ.get('ANDROP_BUNDLE_ID',CONFIG['bundle_identifier'])
# Keep the selected Xcode compiler and SDK together even when the invoking
# shell exports a newer Command Line Tools SDKROOT.
os.environ['SDKROOT']=subprocess.check_output(['xcrun','--sdk','macosx','--show-sdk-path'],text=True).strip()
VERSION='1.4.0' if PR4_MULTI_BETA else os.environ.get('ANDROP_VERSION',CONFIG['version'])
BUILD='14047' if PR4_MULTI_BETA else os.environ.get('ANDROP_BUILD',str(CONFIG['build']))
if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',VERSION) or not BUILD.isdigit():raise SystemExit('Invalid version/build number')
MIN_OS=os.environ.get('ANDROP_MIN_OS',CONFIG['minimum_macos'])
ARCH=os.environ.get('ANDROP_ARCH',platform.machine())
if ARCH not in ('arm64','x86_64'):raise SystemExit('ANDROP_ARCH must be arm64 or x86_64')
if ARCH!=platform.machine() and '--ui-only' not in sys.argv:raise SystemExit('Build the engine on a Mac with the target processor, then use --ui-only.')
TARGET=ARCH+'-apple-macos'+MIN_OS
# Developer ID builds require committed inputs. The app records them in Source.json.
SOURCE=source_manifest.record(ROOT,VERSION,BUILD,official=IDENTITY!='-' and BUNDLE_ID==CONFIG['bundle_identifier'])
SPARKLE=None
if USE_SPARKLE:
 SPARKLE=runpy.run_path(str(ROOT/'scripts/fetch-sparkle.py'))['fetch_sparkle']()
SIGN_OPTIONS=['--options','runtime','--timestamp'] if IDENTITY!='-' else []
PR4_SWIFT_FLAGS=['-D','PR4_MULTI_BETA'] if PR4_MULTI_BETA else []

def run(*cmd,env=None):subprocess.run([str(x) for x in cmd],check=True,env=env)
for path in ['Contents/MacOS','Contents/Resources','Contents/PlugIns/anDropShare.appex/Contents/MacOS']:(APP/path).mkdir(parents=True,exist_ok=True)
# Declare a menu-bar app so URL launches do not promote it to regular and
# trigger an asynchronous deactivation when the runtime restores accessory.
# Petal coexistence still opts into regular activation explicitly at runtime.
url_type={'CFBundleURLName':BUNDLE_ID+'.share','CFBundleURLSchemes':['androp-beta' if PR4_MULTI_BETA else 'androp']}
if PR4_MULTI_BETA:url_type['CFBundleTypeRole']='Editor'
info={'CFBundleExecutable':'anDrop','CFBundleIdentifier':BUNDLE_ID,'CFBundleName':APP_NAME,'CFBundleDisplayName':APP_NAME,'CFBundlePackageType':'APPL','CFBundleShortVersionString':VERSION,'CFBundleVersion':BUILD,'CFBundleDevelopmentRegion':'zh-Hans','CFBundleLocalizations':['en','zh-Hans'],'LSMinimumSystemVersion':MIN_OS,'NSBluetoothAlwaysUsageDescription':'Discover nearby devices for file sharing through the Mutual Transfer Alliance (互传联盟) ecosystem.','NSLocalNetworkUsageDescription':'Send and receive files with Android devices on the same Wi-Fi.','NSHighResolutionCapable':True,'LSUIElement':True,'CFBundleURLTypes':[url_type],'CFBundleDocumentTypes':[{'CFBundleTypeName':'Files','CFBundleTypeRole':'Viewer','LSHandlerRank':'Alternate','LSItemContentTypes':['public.data','com.apple.live-photo-bundle','com.apple.private.live-photo-bundle']}],'CFBundleIconFile':'AppIconPaperplane','CFBundleIconName':'AppIconPaperplane'}
if PR4_MULTI_BETA:
 info['anDropDisplayVersion']=f'{VERSION} PR4 Multi Beta ({BUILD})'
 info['anDropShowSettingsOnLaunch']=True
if not PR4_MULTI_BETA and BUNDLE_ID=='com.takeruf.anDrop' and USE_SPARKLE:
 info['anDropXiaomiRegistration']=True
info['NSBonjourServices']=['_lyra-mdns._udp']
info['LSApplicationCategoryType']='public.app-category.utilities'
service_title=f'Send Originals with {APP_NAME}'
info['NSServices']=[{'NSMenuItem':{'default':service_title},'NSMessage':'sendOriginalFiles','NSPortName':APP_NAME,'NSSendFileTypes':['public.data'],'NSRequiredContext':{}}]
info['NSAppleEventsUsageDescription']='Show and select received files in Finder on the desktop where you clicked Show in Finder.'
info['NSPhotoLibraryAddUsageDescription']='Automatically add received pictures, videos and Live Photos to Photos when you enable this option in anDrop Settings. Successfully imported media is kept only in Photos; its received copy is removed.'
for locale, purpose in {
 'en':info['NSAppleEventsUsageDescription'],
 'zh-Hans':'在您点击“在访达中显示”的桌面上，显示访达窗口并选中已接收的文件。',
}.items():
 localized=APP/'Contents/Resources'/f'{locale}.lproj';localized.mkdir(exist_ok=True)
 (localized/'InfoPlist.strings').write_bytes(plistlib.dumps({'NSAppleEventsUsageDescription':purpose,'NSPhotoLibraryAddUsageDescription':'开启 anDrop 设置中的自动导入后，将收到的照片、视频和实况照片添加到“照片”。成功导入的媒体仅保留在“照片”，并从接收文件夹移除副本。' if locale=='zh-Hans' else info['NSPhotoLibraryAddUsageDescription']},fmt=plistlib.FMT_BINARY))
 (localized/'ServicesMenu.strings').write_bytes(plistlib.dumps({service_title:f'通过 {APP_NAME} 发送原始文件' if locale=='zh-Hans' else service_title},fmt=plistlib.FMT_BINARY))
if USE_SPARKLE:
 info.update({'SUFeedURL':os.environ.get('ANDROP_FEED_URL',CONFIG['feed_url']),'SUPublicEDKey':(ROOT/'Resources/UpdatePublicKey.txt').read_text().strip(),'SUEnableAutomaticChecks':True,'SUAutomaticallyUpdate':True,'SUEnableSystemProfiling':False,'SUVerifyUpdateBeforeExtraction':True,'SURequireSignedFeed':True,'SUScheduledCheckInterval':86400,'SUEnableInstallerLauncherService':True})
(APP/'Contents/Info.plist').write_bytes(plistlib.dumps(info))
# Migrate only this application's support data, including Huawei key continuity.
# macOS migrates the bundle's preferences separately on first sandbox launch.
if not PR4_MULTI_BETA and BUNDLE_ID==CONFIG['bundle_identifier']:
 (APP/'Contents/Resources/container-migration.plist').write_bytes(plistlib.dumps({'Move':['${ApplicationSupport}/anDrop']}))
ext=APP/'Contents/PlugIns/anDropShare.appex'
extinfo={'CFBundleIconFile':'ShareIcon','CFBundleIconName':'AppIconPaperplane','CFBundleExecutable':'anDropShare','CFBundleIdentifier':BUNDLE_ID+'.Share','CFBundleName':APP_NAME,'CFBundleDisplayName':APP_NAME,'CFBundlePackageType':'XPC!','CFBundleShortVersionString':VERSION,'CFBundleVersion':BUILD,'CFBundleDevelopmentRegion':'zh-Hans','CFBundleLocalizations':['en','zh-Hans'],'LSMinimumSystemVersion':MIN_OS,'NSExtension':{'NSExtensionPointIdentifier':'com.apple.share-services','NSExtensionPrincipalClass':'ShareViewController','NSExtensionAttributes':{'NSExtensionActivationRule':{'NSExtensionActivationDictionaryVersion':2,'NSExtensionActivationSupportsFileWithMaxCount':65535,'NSExtensionActivationSupportsImageWithMaxCount':65535,'NSExtensionActivationSupportsMovieWithMaxCount':65535}}}}
(ext/'Contents/Info.plist').write_bytes(plistlib.dumps(extinfo))
cache=BUILD_WORK/'module-cache';cache.mkdir(parents=True,exist_ok=True)
host_sources=[ROOT/'Sources'/name for name in ['AppUpdates.swift','FileAccess.swift','FileIcons.swift','FinderReveal.swift', 'FinderSharing.swift', 'SettingsView.swift', 'SettingsNavigation.swift', 'XiaomiAccount.swift','XiaomiSharing.swift','XiaomiService.swift','PhotosImporter.swift','Localization.swift','Peer.swift','ReceiveAccessPolicy.swift','TransferProgress.swift','Diagnostics.swift', 'DeveloperTrace.swift','BrandLogos.swift','HuaweiLANDiscovery.swift','main.swift']]
framework_flags=[]
host_sources.extend(ROOT/'Sources'/name for name in ['XiaomiDelivery.swift','XiaomiInbox.swift','XiaomiUnified.swift','XiaomiGuestPicker.swift','LicenseInfo.swift','VivoSuiteProtocol.swift','VivoSuite.swift'])
if not (APP_STORE or PR4_MULTI_BETA):
 # This on-demand service manages only PC Suite's per-user connection job.
 pause=APP/'Contents/XPCServices'/f'{BUNDLE_ID}.VivoPause.xpc'
 (pause/'Contents/MacOS').mkdir(parents=True)
 (pause/'Contents/Info.plist').write_bytes(plistlib.dumps({
  'CFBundleExecutable':'VivoPause','CFBundleIdentifier':BUNDLE_ID+'.VivoPause','CFBundleName':'VivoPause','CFBundlePackageType':'XPC!',
  'CFBundleShortVersionString':VERSION,'CFBundleVersion':BUILD,'LSMinimumSystemVersion':MIN_OS,'XPCService':{'ServiceType':'Application'}}))
 run('swiftc','-swift-version','6','-target',TARGET,'-module-cache-path',cache,'-parse-as-library',ROOT/'Sources/VivoSuiteProtocol.swift',ROOT/'Sources/VivoSuiteService.swift','-o',pause/'Contents/MacOS/VivoPause')
if USE_SPARKLE:
 (APP/'Contents/Frameworks').mkdir()
 shutil.copytree(SPARKLE/'Sparkle.framework',APP/'Contents/Frameworks/Sparkle.framework',symlinks=True)
 framework_flags=['-F',SPARKLE,'-framework','Sparkle','-Xlinker','-rpath','-Xlinker','@executable_path/../Frameworks']
run('swiftc','-swift-version','6','-default-isolation','MainActor','-target',TARGET,*(['-D','APP_STORE'] if APP_STORE else []),*PR4_SWIFT_FLAGS,'-D','XIAOMI_DEV','-module-name','anDrop','-module-cache-path',cache,*framework_flags,*host_sources,'-o',APP/'Contents/MacOS/anDrop')
run('swiftc','-swift-version','6','-target',TARGET,'-module-cache-path',cache,'-parse-as-library',ROOT/'Sources/FileAccess.swift',ROOT/'Sources/LivePhotoConverter.swift','-o',APP/'Contents/MacOS/anDropLivePhoto')
run('swiftc','-swift-version','6','-default-isolation','MainActor','-target',TARGET,*PR4_SWIFT_FLAGS,'-module-cache-path',cache,'-parse-as-library','-emit-executable','-Xlinker','-e','-Xlinker','_NSExtensionMain',ROOT/'Sources/Localization.swift',ROOT/'Sources/FileAccess.swift',ROOT/'Sources/SharedFileStaging.swift',ROOT/'Sources/ShareViewController.swift','-o',ext/'Contents/MacOS/anDropShare')
if '--ui-only' not in sys.argv:
 huawei_data=[]
 for name in ['huawei-auth-probe.py','huawei-transfer-probe.py','huawei-receive-probe.py','huawei-receive-channels.py','huawei-file-batch.py']:
  huawei_data+=['--add-data',str(ROOT/'scripts'/name)+':huawei']
 engine_dist=BUILD_WORK/'engine-dist'
 # PyInstaller's --clean also clears its global cache unless isolated.
 engine_env={**os.environ,'PYINSTALLER_CONFIG_DIR':str(BUILD_WORK/'pyinstaller-cache')} if PR4_MULTI_BETA else None
 run(sys.executable,'-m','PyInstaller','--noconfirm','--clean','--onedir','--name','anDropEngine','--distpath',engine_dist,'--workpath',BUILD_WORK/'engine-work','--specpath',BUILD_WORK,'--exclude-module','mtapy','--exclude-module','pytest','--hidden-import','cryptography.hazmat.primitives.ciphers.aead','--hidden-import','cryptography.hazmat.primitives.asymmetric.rsa','--hidden-import','cryptography.hazmat.primitives.asymmetric.padding',*huawei_data,ROOT/'Sources/engine.py',env=engine_env)
 run(engine_dist/'anDropEngine/anDropEngine','--huawei-check')
 if (APP/'Contents/Resources/Engine').exists():shutil.rmtree(APP/'Contents/Resources/Engine')
 shutil.copytree(engine_dist/'anDropEngine',APP/'Contents/Resources/Engine',symlinks=True)
if '--ui-only' in sys.argv:
 engine_app=Path(os.environ.get('ANDROP_ENGINE_APP',str(FINAL))).resolve()
 if info.get('anDropXiaomiRegistration') and not plistlib.loads((engine_app/'Contents/Info.plist').read_bytes()).get('anDropXiaomiRegistration'):
  raise SystemExit('Rebuild the engine with the Xiaomi registration helper before using --ui-only.')
 shutil.copytree(engine_app/'Contents/Resources/Engine',APP/'Contents/Resources/Engine',symlinks=True)
 # A reused engine must still come from the sources recorded in Source.json.
 if subprocess.run([sys.executable,'-B',str(ROOT/'scripts/check-engine.py'),str(APP/'Contents/Resources/Engine')]).returncode:
  if SOURCE['official']:raise SystemExit('Rebuild the engine from the current source.')
  SOURCE['modified'].append('reused engine')
 # Packaging probes run outside a sandboxed parent. Strip only the staged
 # copy's inherited sandbox before probing, then restore it at final signing.
 run('codesign','--force','--sign','-',APP/'Contents/Resources/Engine/anDropEngine')
live_probe=subprocess.run([str(APP/'Contents/Resources/Engine/anDropEngine'),'--live-photo-check'],
 stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15 if ARCH==platform.machine() else 90)
if live_probe.returncode or live_probe.stdout!=b'Live Photo helper packaging check passed\n':
 raise SystemExit('Live Photo helper packaging check failed; rebuild the complete engine.')
shutil.copytree(ROOT/'Resources/FileIcons',APP/'Contents/Resources/FileIcons')
shutil.copytree(ROOT/'Resources/BrandLogos',APP/'Contents/Resources/BrandLogos')
for name in ['LICENSE','NOTICE.md','NOTICE.en.md']:
 shutil.copyfile(ROOT/name,APP/'Contents/Resources'/name)
if (ROOT/'ThirdPartyNotices').exists():shutil.copytree(ROOT/'ThirdPartyNotices',APP/'Contents/Resources/ThirdPartyNotices')
# Share extensions have their own bundle/icon lookup; do not rely on a host fallback.
icon=ROOT/'AppIcon.icns'
shutil.copyfile(icon,APP/'Contents/Resources/AppIcon.icns')
shutil.copyfile(icon,APP/'Contents/Resources/AppIconPaperplane.icns')
(ext/'Contents/Resources').mkdir(parents=True,exist_ok=True)
shutil.copyfile(icon,ext/'Contents/Resources/ShareIcon.icns')
# Modern system surfaces can resolve named icon assets rather than legacy ICNS.
assets=APP.parent/'Assets.xcassets';assets.mkdir()
(assets/'Contents.json').write_text(json.dumps({'info':{'author':'anDrop','version':1}}))
iconset=APP.parent/'Paperplane.iconset'
run('iconutil','-c','iconset',icon,'-o',iconset)
appicon=assets/'AppIconPaperplane.appiconset';shutil.copytree(iconset,appicon)
images=[]
for size in [16,32,128,256,512]:
 for scale in [1,2]:
  filename=f'icon_{size}x{size}'+('@2x' if scale==2 else '')+'.png'
  images.append({'idiom':'mac','size':f'{size}x{size}','scale':f'{scale}x','filename':filename})
(appicon/'Contents.json').write_text(json.dumps({'images':images,'info':{'author':'anDrop','version':1}}))
run('xcrun','actool','--compile',APP/'Contents/Resources','--platform','macosx','--minimum-deployment-target',MIN_OS,'--app-icon','AppIconPaperplane','--output-partial-info-plist',APP.parent/'IconInfo.plist',assets)
shutil.copyfile(APP/'Contents/Resources/Assets.car',ext/'Contents/Resources/Assets.car')

helper=APP/'Contents/MacOS/anDropMi'
# ANDROP_MI_DIR reuses an output of scripts/build-mi.py, for example for the second architecture.
mi=Path(os.environ.get('ANDROP_MI_DIR',ROOT/'build/mi')).resolve()
if 'ANDROP_MI_DIR' not in os.environ:run(sys.executable,'-B',ROOT/'scripts/build-mi.py','--arch',ARCH,'--version',VERSION,'--build',BUILD)
mi_build=json.loads((mi/'Mi-build.json').read_text())
mi_adapter=source_manifest.digest({n:d for n,d in source_manifest.from_tree(ROOT).items() if n.startswith('NativeMi/')})
if ((mi_build['version'],mi_build['build'],mi_build['adapter_digest'])!=(VERSION,BUILD,mi_adapter)
  or mi_build['helpers'].get(ARCH)!=hashlib.sha256((mi/ARCH/'androp-mi').read_bytes()).hexdigest()
  or mi_build['source_sha256']!=hashlib.sha256((mi/'Mi-source.zip').read_bytes()).hexdigest()):
 raise SystemExit('anDropMi and its source archive do not match this build. Run scripts/build-mi.py again.')
shutil.copyfile(mi/ARCH/'androp-mi',helper)
helper.chmod(0o755)
for doc in ['Mi-AGPL.txt','Mi-Notice.md','Mi-source.zip']:
 shutil.copyfile(mi/doc,APP/'Contents/Resources'/doc)
shutil.copytree(mi/'ThirdPartyNotices',APP/'Contents/Resources/ThirdPartyNotices/anDropMi')
SOURCE['mi']={key:mi_build[key] for key in ['license','upstream','source_sha256','cargo_lock_sha256']}
if source_manifest.digest(source_manifest.from_tree(ROOT))!=SOURCE['source_digest']:
 raise SystemExit('Source files changed during the build. Build again.')
(APP/'Contents/Resources/Source.json').write_text(json.dumps(SOURCE,ensure_ascii=False,indent=2)+'\n')
run(sys.executable, ROOT/'scripts/check-runtime.py', APP, '--minimum', MIN_OS, '--arch', ARCH)
run('xattr','-cr',APP)
entitlements=APP.parent/'share-entitlements.plist';entitlements.write_bytes(plistlib.dumps({'com.apple.security.app-sandbox':True,'com.apple.security.files.user-selected.read-only':True}))
host_entitlements=APP.parent/'host-entitlements.plist'
host_rights={'com.apple.security.app-sandbox':True,'com.apple.security.device.bluetooth':True,'com.apple.security.network.client':True,'com.apple.security.network.server':True,'com.apple.security.files.downloads.read-write':True,'com.apple.security.files.user-selected.read-write':True,'com.apple.security.files.bookmarks.app-scope':True}
host_rights['com.apple.security.automation.apple-events']=True
host_rights['com.apple.security.personal-information.photos-library']=True
host_rights['com.apple.security.temporary-exception.apple-events']=['com.apple.finder']
if USE_SPARKLE:host_rights['com.apple.security.temporary-exception.mach-lookup.global-name']=[BUNDLE_ID+'-spks',BUNDLE_ID+'-spki']
host_entitlements.write_bytes(plistlib.dumps(host_rights))
inherit_entitlements=APP.parent/'inherit-entitlements.plist'
inherit_entitlements.write_bytes(plistlib.dumps({'com.apple.security.app-sandbox':True,'com.apple.security.inherit':True}))
def sign(path, entitlement=None, preserve=False):
 args=['codesign','--force','--sign',IDENTITY,*SIGN_OPTIONS]
 if entitlement:args+=['--entitlements',entitlement]
 elif preserve:args+=['--preserve-metadata=entitlements']
 run(*args,path)
sign(helper,inherit_entitlements)
sign(ext,entitlements)
sign(APP/'Contents/MacOS/anDropLivePhoto',inherit_entitlements)
# Sign leaves before containing framework/app bundles, preserving Sparkle helpers' entitlements.
mach_magic={b'\xcf\xfa\xed\xfe',b'\xca\xfe\xba\xbe',b'\xfe\xed\xfa\xcf',b'\xca\xfe\xba\xbf'}
leaves=[]
for parent in [APP/'Contents/Resources/Engine',APP/'Contents/Frameworks']:
 if not parent.exists():continue
 for p in parent.rglob('*'):
  if p.is_file() and not p.is_symlink():
   with p.open('rb') as handle:magic=handle.read(4)
   if magic in mach_magic:leaves.append(p)
# codesign can treat a framework's main Mach-O as the containing framework.
# Finish nested helpers first; parallel mutation leaves transient .cstemp files
# inside that container and can invalidate the outer signing operation.
for p in sorted(leaves,key=lambda p:(-len(p.parts),str(p))):
 # Only the engine executable inherits; libraries and Sparkle's independent
 # updater/XPC services retain their own signing requirements.
 sign(p,inherit_entitlements if p==APP/'Contents/Resources/Engine/anDropEngine' else None,preserve=True)
containers=[p for p in APP.rglob('*') if p.is_dir() and not p.is_symlink() and p.suffix in ('.app','.xpc','.framework')]
for p in sorted(containers,key=lambda p:len(p.parts),reverse=True):sign(p,preserve=True)
run('xattr','-cr',APP)
sign(APP,host_entitlements)
run('codesign','--verify','--deep','--strict',APP)
run(sys.executable,ROOT/'scripts/check-sandbox.py',APP)
if PR4_MULTI_BETA:
 # Publish the verified bundle in one move. A concurrent build's bundle is nonempty.
 APP.rename(FINAL)
 staging.cleanup()
else:
 if FINAL.exists():shutil.rmtree(FINAL)
 FINAL.parent.mkdir(parents=True,exist_ok=True)
 shutil.copytree(APP,FINAL,symlinks=True)
# Source-mode engine tests use the same helper as the verified app bundle.
if FINAL==ROOT/'build/anDrop.app':shutil.copy2(FINAL/'Contents/MacOS/anDropLivePhoto',ROOT/'build/anDropLivePhoto')
print(FINAL)
