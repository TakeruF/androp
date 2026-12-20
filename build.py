# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

from pathlib import Path
import json, os, platform, plistlib, re, runpy, shutil, subprocess, sys, tempfile
ROOT=Path(__file__).resolve().parent
XIAOMI_ACCOUNT_BETA='--xiaomi-account-beta' in sys.argv[1:]
XIAOMI_ACCOUNT_MODULES=('lyra_account_auth','lyra_account_channel','lyra_account_binding')
if XIAOMI_ACCOUNT_BETA and sorted(sys.argv[1:])!=['--xiaomi-account-beta','--xiaomi-beta']:
 raise SystemExit('Use --xiaomi-account-beta only with --xiaomi-beta and no other options.')
FINAL=Path(os.environ.get('ANDROP_OUTPUT',str(ROOT/'build/anDrop.app'))).resolve()
# Keep staging alive through signing and copying, including cleanup on a failed build.
staging=tempfile.TemporaryDirectory(prefix='androp-build-')
APP=Path(staging.name)/'anDrop.app'
IDENTITY=os.environ.get('ANDROP_SIGN_IDENTITY','-')
CONFIG=json.loads((ROOT/'release.json').read_text())
BUNDLE_ID=os.environ.get('ANDROP_BUNDLE_ID',CONFIG['bundle_identifier'])
VENDOR_BETA='--vendor-beta' in sys.argv
XIAOMI_BETA='--xiaomi-beta' in sys.argv
BETA=VENDOR_BETA or XIAOMI_BETA
# Keep the selected Xcode compiler and SDK together even when the invoking
# shell exports a newer Command Line Tools SDKROOT.
os.environ['SDKROOT']=subprocess.check_output(['xcrun','--sdk','macosx','--show-sdk-path'],text=True).strip()
VERSION=os.environ.get('ANDROP_VERSION',CONFIG['version'])
BUILD=os.environ.get('ANDROP_BUILD',str(CONFIG['build']))
if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',VERSION) or not BUILD.isdigit():raise SystemExit('Invalid version/build number')
APP_STORE='--app-store' in sys.argv or BETA
RADIO_LAB='--radio-lab' in sys.argv
if BETA:
 if not XIAOMI_ACCOUNT_BETA and len(sys.argv)!=2:
  raise SystemExit('Choose one beta and build it on its own, with the complete engine.')
 VERSION='1.4.0'
 if XIAOMI_ACCOUNT_BETA:
  BUILD, BETA_DIR, BETA_SUFFIX='14035','xiaomi-account-beta-4','-xiaomi-account-beta.4'
  research=ROOT/'scripts/research'
  account_license=research/'lyra-lab/LICENSE.hyperclix.txt'
  account_helpers=[research/'xiaomi-beta'/f'{module}.py' for module in ('xiaomi_link',*XIAOMI_ACCOUNT_MODULES)]
  account_helpers.append(research/'lyra-lab/identity.py')
  for source in [*account_helpers,account_license]:
   if not source.is_file():raise SystemExit(f'Missing Xiaomi account beta input: {source.name}')
 elif XIAOMI_BETA:
  BUILD, BETA_DIR, BETA_SUFFIX='14031','xiaomi-beta','-xiaomi-beta.2'
 else:
  BUILD, BETA_DIR, BETA_SUFFIX='14036','vendor-beta','-beta'
 BUNDLE_ID=CONFIG['bundle_identifier']+'.beta'
 FINAL=ROOT/'build'/BETA_DIR/'anDrop Beta.app'
if RADIO_LAB and (not APP_STORE or BUNDLE_ID==CONFIG['bundle_identifier']):
 raise SystemExit('Radio Lab needs --app-store and an isolated ANDROP_BUNDLE_ID.')
MIN_OS=CONFIG['minimum_macos']
TARGET=platform.machine()+'-apple-macos'+MIN_OS
SPARKLE=None
if not APP_STORE:
 SPARKLE=runpy.run_path(str(ROOT/'scripts/fetch-sparkle.py'))['fetch_sparkle']()
SIGN_OPTIONS=['--options','runtime','--timestamp'] if IDENTITY!='-' else []
account_profile=None
if XIAOMI_ACCOUNT_BETA and (IDENTITY!='-' or 'ANDROP_XIAOMI_ACCOUNT_PROFILE' in os.environ):
 account_profile=runpy.run_path(str(ROOT/'scripts/research/xiaomi-beta/account_profile.py'))['prepare'](
  BUNDLE_ID,IDENTITY,os.environ.get('ANDROP_XIAOMI_ACCOUNT_PROFILE'))

def run(*cmd):subprocess.run([str(x) for x in cmd],check=True)
for path in ['Contents/MacOS','Contents/Resources','Contents/PlugIns/anDropShare.appex/Contents/MacOS']:(APP/path).mkdir(parents=True,exist_ok=True)
# Declare a menu-bar app so URL launches do not promote it to regular and
# trigger an asynchronous deactivation when the runtime restores accessory.
# Petal coexistence still opts into regular activation explicitly at runtime.
info={'CFBundleExecutable':'anDrop','CFBundleIdentifier':BUNDLE_ID,'CFBundleName':'anDrop','CFBundleDisplayName':'anDrop','CFBundlePackageType':'APPL','CFBundleShortVersionString':VERSION,'CFBundleVersion':BUILD,'CFBundleDevelopmentRegion':'zh-Hans','CFBundleLocalizations':['en','zh-Hans'],'LSMinimumSystemVersion':MIN_OS,'NSBluetoothAlwaysUsageDescription':'Discover nearby devices for file sharing through the Mutual Transfer Alliance (互传联盟) ecosystem.','NSLocalNetworkUsageDescription':'Send and receive files with Android devices on the same Wi-Fi.','NSHighResolutionCapable':True,'LSUIElement':True,'CFBundleURLTypes':[{'CFBundleURLName':BUNDLE_ID+'.share','CFBundleURLSchemes':['androp']}],'CFBundleDocumentTypes':[{'CFBundleTypeName':'Files','CFBundleTypeRole':'Viewer','LSHandlerRank':'Alternate','LSItemContentTypes':['public.data','com.apple.live-photo-bundle','com.apple.private.live-photo-bundle']}],'CFBundleIconFile':'AppIconPaperplane','CFBundleIconName':'AppIconPaperplane'}
info['LSApplicationCategoryType']='public.app-category.utilities'
info['NSServices']=[{'NSMenuItem':{'default':'Send Originals with anDrop'},'NSMessage':'sendOriginalFiles','NSPortName':'anDrop','NSSendFileTypes':['public.data'],'NSRequiredContext':{}}]
info['NSAppleEventsUsageDescription']='Show and select received files in Finder on the desktop where you clicked Show in Finder.'
if BETA:
 info['NSBonjourServices']=['_lyra-mdns._udp','_mi-connect._udp']
info['NSPhotoLibraryAddUsageDescription']='Automatically add received pictures, videos and Live Photos to Photos when you enable this option in anDrop Settings. Successfully imported media is kept only in Photos; its received copy is removed.'
for locale, purpose in {
 'en':info['NSAppleEventsUsageDescription'],
 'zh-Hans':'在您点击“在访达中显示”的桌面上，显示访达窗口并选中已接收的文件。',
}.items():
 localized=APP/'Contents/Resources'/f'{locale}.lproj';localized.mkdir(exist_ok=True)
 (localized/'InfoPlist.strings').write_bytes(plistlib.dumps({'NSAppleEventsUsageDescription':purpose,'NSPhotoLibraryAddUsageDescription':'开启 anDrop 设置中的自动导入后，将收到的照片、视频和实况照片添加到“照片”。成功导入的媒体仅保留在“照片”，并从接收文件夹移除副本。' if locale=='zh-Hans' else info['NSPhotoLibraryAddUsageDescription']},fmt=plistlib.FMT_BINARY))
 (localized/'ServicesMenu.strings').write_bytes(plistlib.dumps({'Send Originals with anDrop':'通过 anDrop 发送原始文件' if locale=='zh-Hans' else 'Send Originals with anDrop'},fmt=plistlib.FMT_BINARY))
if not APP_STORE:
 info.update({'SUFeedURL':os.environ.get('ANDROP_FEED_URL',CONFIG['feed_url']),'SUPublicEDKey':(ROOT/'Resources/UpdatePublicKey.txt').read_text().strip(),'SUEnableAutomaticChecks':True,'SUAutomaticallyUpdate':True,'SUEnableSystemProfiling':False,'SUVerifyUpdateBeforeExtraction':True,'SURequireSignedFeed':True,'SUScheduledCheckInterval':86400,'SUEnableInstallerLauncherService':True})
if RADIO_LAB:
 # Avoid claiming the installed app's sharing URLs, documents or Finder service.
 for key in ('CFBundleURLTypes','CFBundleDocumentTypes','NSServices'):info.pop(key,None)
 info.update(CFBundleDisplayName='anDrop Rotation Lab', anDropShowSettingsOnLaunch=True, anDropRadioLab=True)
if BETA:
 info.update(CFBundleName='anDrop Beta', CFBundleDisplayName='anDrop Beta',
             anDropDisplayVersion=VERSION+BETA_SUFFIX,
             anDropShowSettingsOnLaunch=True)
 info['CFBundleURLTypes'][0]['CFBundleURLSchemes']=['androp-beta']
 info['NSServices'][0].update(NSMenuItem={'default':'Send Originals with anDrop Beta'}, NSPortName='anDrop Beta')
(APP/'Contents/Info.plist').write_bytes(plistlib.dumps(info))
# Migrate only this application's support data, including Huawei key continuity.
# macOS migrates the bundle's preferences separately on first sandbox launch.
if BUNDLE_ID==CONFIG['bundle_identifier']:
 (APP/'Contents/Resources/container-migration.plist').write_bytes(plistlib.dumps({'Move':['${ApplicationSupport}/anDrop']}))
ext=APP/'Contents/PlugIns/anDropShare.appex'
extinfo={'CFBundleIconFile':'ShareIcon','CFBundleIconName':'AppIconPaperplane','CFBundleExecutable':'anDropShare','CFBundleIdentifier':BUNDLE_ID+'.Share','CFBundleName':'anDrop','CFBundleDisplayName':'anDrop','CFBundlePackageType':'XPC!','CFBundleShortVersionString':VERSION,'CFBundleVersion':BUILD,'CFBundleDevelopmentRegion':'zh-Hans','CFBundleLocalizations':['en','zh-Hans'],'LSMinimumSystemVersion':MIN_OS,'NSExtension':{'NSExtensionPointIdentifier':'com.apple.share-services','NSExtensionPrincipalClass':'ShareViewController','NSExtensionAttributes':{'NSExtensionActivationRule':{'NSExtensionActivationDictionaryVersion':2,'NSExtensionActivationSupportsFileWithMaxCount':65535,'NSExtensionActivationSupportsImageWithMaxCount':65535,'NSExtensionActivationSupportsMovieWithMaxCount':65535}}}}
if RADIO_LAB:
 extinfo['CFBundleDisplayName']='anDrop Rotation Lab'
 extinfo['NSExtension']['NSExtensionAttributes']['NSExtensionActivationRule']='FALSEPREDICATE'
if BETA:
 extinfo.update(CFBundleDisplayName='anDrop Beta', CFBundleName='anDrop Beta')
(ext/'Contents/Info.plist').write_bytes(plistlib.dumps(extinfo))
cache=ROOT/'build/module-cache';cache.mkdir(parents=True,exist_ok=True)
host_sources=[ROOT/'Sources'/name for name in ['AppUpdates.swift','FileAccess.swift','FileIcons.swift','FinderReveal.swift','PhotosImporter.swift','Localization.swift','Peer.swift','ReceiveAccessPolicy.swift','TransferProgress.swift','Diagnostics.swift', 'DiagnosticTrace.swift','BrandLogos.swift','HuaweiLANDiscovery.swift','TransferTrial.swift','AdvertisementRotation.swift','RadioTrialBeacon.swift','main.swift']]
framework_flags=[]
beta_flags=[]
if XIAOMI_BETA:
 beta_flags=['-D','XIAOMI_BETA']
 framework_flags+=beta_flags
 if XIAOMI_ACCOUNT_BETA:
  framework_flags+=['-D','XIAOMI_ACCOUNT_BETA']
  host_sources.extend(ROOT/'Sources'/name for name in ['XiaomiLinkKeychain.swift','XiaomiLink.swift'])
elif VENDOR_BETA:
 research=ROOT/'scripts/research'
 host_sources.extend(research/name for name in ['connect-lab/Session.swift','connect-lab/ConnectLab.swift',
    'apple-radio/Radio.swift','apple-radio/HonorLink.swift','virtual-union/AppleAdvertising.swift'])
 beta_flags=['-D','VENDOR_BETA']
 framework_flags+=beta_flags+['-D','CONNECT_LAB','-D','HONOR_DISCOVERY','-D','HONOR_LINK']
if not APP_STORE:
 (APP/'Contents/Frameworks').mkdir()
 shutil.copytree(SPARKLE/'Sparkle.framework',APP/'Contents/Frameworks/Sparkle.framework',symlinks=True)
 framework_flags=['-F',SPARKLE,'-framework','Sparkle','-Xlinker','-rpath','-Xlinker','@executable_path/../Frameworks']
run('swiftc','-swift-version','6','-default-isolation','MainActor','-target',TARGET,*(['-D','APP_STORE'] if APP_STORE else []),'-module-name','anDrop','-module-cache-path',cache,*framework_flags,*host_sources,'-o',APP/'Contents/MacOS/anDrop')
run('swiftc','-swift-version','6','-target',TARGET,'-module-cache-path',cache,'-parse-as-library',ROOT/'Sources/FileAccess.swift',ROOT/'Sources/LivePhotoConverter.swift','-o',APP/'Contents/MacOS/anDropLivePhoto')
run('swiftc','-swift-version','6','-default-isolation','MainActor','-target',TARGET,'-module-cache-path',cache,*beta_flags,'-parse-as-library','-emit-executable','-Xlinker','-e','-Xlinker','_NSExtensionMain',ROOT/'Sources/Localization.swift',ROOT/'Sources/FileAccess.swift',ROOT/'Sources/SharedFileStaging.swift',ROOT/'Sources/ShareViewController.swift','-o',ext/'Contents/MacOS/anDropShare')
if '--ui-only' not in sys.argv:
 engine_root=APP.parent if BETA else ROOT/'build'
 huawei_data=['--exclude-module','direct_receive']
 # Shared engine imports must not pull account transports into other editions.
 if not XIAOMI_ACCOUNT_BETA:
  for module in XIAOMI_ACCOUNT_MODULES:
   huawei_data+=['--exclude-module',module]
 if BETA:
  os.environ['PYINSTALLER_CONFIG_DIR']=str(engine_root/'pyinstaller-cache')
 if XIAOMI_BETA:
  if XIAOMI_ACCOUNT_BETA:
   # Run before worker.py. The opt-in belongs to this frozen executable, never its environment.
   account_hook=engine_root/'xiaomi_account_beta.py'
   account_hook.write_text('import sys\nsys._androp_xiaomi_account_beta = True\n')
   huawei_data+=['--runtime-hook',account_hook,'--paths',research/'xiaomi-beta','--paths',research/'lyra-lab']
   for source in account_helpers:
    huawei_data+=['--hidden-import',source.stem]
  else:
   huawei_data+=['--exclude-module','xiaomi_link','--exclude-module','identity']
  huawei_data+=['--runtime-hook',ROOT/'scripts/research/xiaomi-beta/worker.py']
  for module in ('union_sender','union_probe','transfer_trial','honor_native','honor_contact',
                 'vivo_native','vivo_receive','vivo_request','vivo_apple','vivo_pc','vivo_connbase','vivo_discovery',
                 'trial_samples','listener'):
   huawei_data+=['--exclude-module',module]
 elif VENDOR_BETA:
  huawei_data+=['--paths',research/'vivo-lab','--paths',research/'connect-lab',
                '--runtime-hook',research/'connect-lab/beta_worker.py']
 else:
  huawei_data+=['--exclude-module','native_discovery','--exclude-module','honor_native','--exclude-module','honor_contact']
  for module in ('lyra_transfer','lyra_receive','lyra_advertise','lyra_channel','lyra_kcp'):
   huawei_data+=['--exclude-module',module]
  huawei_data+=['--exclude-module','union_sender','--exclude-module','vivo_native','--exclude-module','vivo_receive','--exclude-module','vivo_apple','--exclude-module','vivo_request']
 for name in ['huawei-auth-probe.py','huawei-transfer-probe.py','huawei-receive-probe.py','huawei-receive-channels.py','huawei-file-batch.py']:
  huawei_data+=['--add-data',str(ROOT/'scripts'/name)+':huawei']
 run(sys.executable,'-m','PyInstaller','--noconfirm','--clean','--onedir','--name','anDropEngine','--distpath',engine_root/'engine-dist','--workpath',engine_root/'engine-work','--specpath',engine_root,'--exclude-module','mtapy','--exclude-module','pytest','--hidden-import','cryptography.hazmat.primitives.ciphers.aead','--hidden-import','cryptography.hazmat.primitives.asymmetric.rsa','--hidden-import','cryptography.hazmat.primitives.asymmetric.padding',*huawei_data,ROOT/'Sources/engine.py')
 run(engine_root/'engine-dist/anDropEngine/anDropEngine','--huawei-check')
 if (APP/'Contents/Resources/Engine').exists():shutil.rmtree(APP/'Contents/Resources/Engine')
 shutil.copytree(engine_root/'engine-dist/anDropEngine',APP/'Contents/Resources/Engine',symlinks=True)
if '--ui-only' in sys.argv:
 engine_app=Path(os.environ.get('ANDROP_ENGINE_APP',str(FINAL))).resolve()
 # A UI-only build must not transplant the opt-in helper into another edition.
 engine_info=engine_app/'Contents/Info.plist'
 if engine_info.is_file() and '-xiaomi-account-beta.' in plistlib.loads(engine_info.read_bytes()).get('anDropDisplayVersion',''):
  raise SystemExit('Cannot reuse the Xiaomi account beta engine in a UI-only build.')
 shutil.copytree(engine_app/'Contents/Resources/Engine',APP/'Contents/Resources/Engine',symlinks=True)
 # Packaging probes run outside a sandboxed parent. Strip only the staged
 # copy's inherited sandbox before probing, then restore it at final signing.
 run('codesign','--force','--sign','-',APP/'Contents/Resources/Engine/anDropEngine')
live_probe=subprocess.run([str(APP/'Contents/Resources/Engine/anDropEngine'),'--live-photo-check'],
 stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
if live_probe.returncode or live_probe.stdout!=b'Live Photo helper packaging check passed\n':
 raise SystemExit('Live Photo helper packaging check failed; rebuild the complete engine.')
shutil.copytree(ROOT/'Resources/BrandLogos',APP/'Contents/Resources/BrandLogos')
shutil.copytree(ROOT/'Resources/FileIcons',APP/'Contents/Resources/FileIcons')
for name in ['LICENSE','NOTICE.md']:
 shutil.copyfile(ROOT/name,APP/'Contents/Resources'/name)
if XIAOMI_ACCOUNT_BETA:
 shutil.copyfile(account_license,APP/'Contents/Resources'/account_license.name)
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

run(sys.executable, ROOT/'scripts/check-runtime.py', APP, '--minimum', MIN_OS, '--arch', platform.machine())
run('xattr','-cr',APP)
entitlements=APP.parent/'share-entitlements.plist';entitlements.write_bytes(plistlib.dumps({'com.apple.security.app-sandbox':True,'com.apple.security.files.user-selected.read-only':True}))
host_entitlements=APP.parent/'host-entitlements.plist'
host_rights={'com.apple.security.app-sandbox':True,'com.apple.security.device.bluetooth':True,'com.apple.security.network.client':True,'com.apple.security.network.server':True,'com.apple.security.files.downloads.read-write':True,'com.apple.security.files.user-selected.read-write':True,'com.apple.security.files.bookmarks.app-scope':True}
host_rights['com.apple.security.automation.apple-events']=True
host_rights['com.apple.security.personal-information.photos-library']=True
host_rights['com.apple.security.temporary-exception.apple-events']=['com.apple.finder']
if not APP_STORE:host_rights['com.apple.security.temporary-exception.mach-lookup.global-name']=[BUNDLE_ID+'-spks',BUNDLE_ID+'-spki']
host_entitlements.write_bytes(plistlib.dumps(host_rights))
inherit_entitlements=APP.parent/'inherit-entitlements.plist'
inherit_entitlements.write_bytes(plistlib.dumps({'com.apple.security.app-sandbox':True,'com.apple.security.inherit':True}))
def sign(path, entitlement=None, preserve=False):
 args=['codesign','--force','--sign',IDENTITY,*SIGN_OPTIONS]
 if entitlement:args+=['--entitlements',entitlement]
 elif preserve:args+=['--preserve-metadata=entitlements']
 if account_profile:
  account_profile.codesign(*args[1:],path)
  return
 run(*args,path)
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
if account_profile:
 # Keep the exact original sandbox check above. Only the outer signature changes.
 account_profile.embed(APP,host_rights)
 host_entitlements.write_bytes(plistlib.dumps(host_rights))
 sign(APP,host_entitlements)
 account_profile.verify(APP,host_rights)
if FINAL.exists():shutil.rmtree(FINAL)
FINAL.parent.mkdir(parents=True,exist_ok=True)
shutil.copytree(APP,FINAL,symlinks=True)
staging.cleanup()
# Source-mode engine tests use the same helper as the verified app bundle.
if FINAL==ROOT/'build/anDrop.app':shutil.copy2(FINAL/'Contents/MacOS/anDropLivePhoto',ROOT/'build/anDropLivePhoto')
print(FINAL)
