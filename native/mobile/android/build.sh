#!/bin/bash
set -eu
cd "$(dirname "$0")"
sdk="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
tools="$sdk/build-tools/35.0.0"
lib="$sdk/platforms/android-35/android.jar"
mkdir -p build/classes
javac -encoding UTF-8 -source 8 -target 8 -classpath "$lib" -d build/classes Receive.java
"$tools/d8" --lib "$lib" --min-api 26 --output build build/classes/org/wechathistory/receive/*.class
"$tools/aapt2" link -I "$lib" --manifest AndroidManifest.xml -o build/raw.apk
(cd build && zip -q raw.apk classes.dex)
"$tools/zipalign" -f 4 build/raw.apk build/aligned.apk
if [ ! -f build/debug.jks ]; then
  keytool -genkeypair -alias debug -keystore build/debug.jks -storepass android -keypass android -dname CN=Debug -keyalg RSA -validity 3650
fi
"$tools/apksigner" sign --ks build/debug.jks --ks-pass pass:android --out build/Receive-debug.apk build/aligned.apk
"$tools/apksigner" verify build/Receive-debug.apk
