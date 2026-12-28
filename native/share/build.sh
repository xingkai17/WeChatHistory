#!/bin/bash
set -eu
cd "$(dirname "$0")"
app="${1:-$PWD/build}/WeChatHistory.app"
ext="$app/Contents/PlugIns/Receive.appex"
mkdir -p "$app/Contents/MacOS" "$ext/Contents/MacOS"
python3 - "$app" "$ext" <<'PY'
import sys,plistlib
from pathlib import Path
for i,path in enumerate(sys.argv[1:]):
    info=dict(CFBundleName='存入微信档案' if i else 'WeChatHistory',
        CFBundleIdentifier='org.wechathistory.local'+('.receive' if i else ''),
        CFBundleExecutable='Receive' if i else 'Host',
        CFBundleDisplayName='存入微信档案' if i else 'WeChatHistory',
        CFBundleVersion='2',CFBundleShortVersionString='1.0',
        LSMinimumSystemVersion='13.0',CFBundlePackageType='XPC!' if i else 'APPL')
    if i:
        # A shared ZIP can be advertised only as a file URL by the host.
        types = ("public.file-url", "public.zip-archive", "public.plain-text")
        match = " OR ".join(
            f'ANY $a.registeredTypeIdentifiers UTI-CONFORMS-TO "{uti}"' for uti in types)
        rule = (f"SUBQUERY(extensionItems, $i, SUBQUERY($i.attachments, $a, {match})"
                ".@count == 1).@count == 1")
        info['NSExtension']=dict(NSExtensionPointIdentifier='com.apple.share-services',
            NSExtensionPrincipalClass='ArchiveShare',
            NSExtensionAttributes=dict(NSExtensionActivationRule=rule))
    (Path(path)/'Contents/Info.plist').write_bytes(plistlib.dumps(info))
PY
swiftc -O Host.swift -o "$app/Contents/MacOS/Host"
swiftc -O -application-extension -parse-as-library -Xlinker -e -Xlinker _NSExtensionMain Share.swift -o "$ext/Contents/MacOS/Receive"
codesign -f -s "${SIGN_IDENTITY:--}" --entitlements sandbox.plist "$ext"
codesign -f -s "${SIGN_IDENTITY:--}" "$app"
codesign --verify --deep --strict "$app"
