# SPDX-License-Identifier: GPL-3.0-only
"""Local code entry for Transfer Lab from an authorized macOS host."""
import asyncio
import sys

import AppKit as ui
from CoreBluetooth import CBManager
from union_lan_lab import run

if CBManager.authorization() != 3:
    sys.exit("Bluetooth unavailable for this host")
app = ui.NSApplication.sharedApplication()
app.setActivationPolicy_(ui.NSApplicationActivationPolicyAccessory)
app.activateIgnoringOtherApps_(True)
mode = sys.argv[1] if len(sys.argv) > 1 else "Xiaomi"
if mode not in ("Xiaomi", "vivo", "HONOR"):
    sys.exit("Unknown layout")
alert = ui.NSAlert.alloc().init()
alert.setMessageText_("anDrop Transfer Lab")
alert.setInformativeText_(f"OPPO の Transfer Lab を開き直して {mode} を選び、12 桁を入力してください。期限切れならアプリを開き直してください。\nMac から 13 バイトのテストファイルを送ります。OPPO に確認が出たら Accept を押してください。")
field = ui.NSSecureTextField.alloc().initWithFrame_(((0, 0), (280, 26)))
field.setPlaceholderString_("12 桁のコード")
alert.setAccessoryView_(field)
alert.addButtonWithTitle_("接続")
alert.addButtonWithTitle_("キャンセル")
alert.window().setInitialFirstResponder_(field)
print("waiting for local entry", flush=True)
if alert.runModal() != ui.NSAlertFirstButtonReturn:
    sys.exit("cancelled")
code = str(field.stringValue()).strip().replace(" ", "")
field.setStringValue_("")
print("starting", flush=True)
try:
    asyncio.run(asyncio.wait_for(run(code, False), 110))
except Exception as error:
    import traceback
    print(type(error).__name__, [(f.name, f.lineno) for f in traceback.extract_tb(error.__traceback__)])
    sys.exit(1)
