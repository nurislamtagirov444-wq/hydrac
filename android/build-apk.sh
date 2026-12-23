#!/usr/bin/env bash
set -euo pipefail
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:?Android SDK not found}}
bt="$sdk/build-tools/35.0.0"; platform="$sdk/platforms/android-35/android.jar"
src=android/app/src/main; out="$PWD/dist"; apk="$out/AgentDesk-FX-debug.apk"
w=$(mktemp -d); trap 'rm -rf -- "$w"' EXIT
mkdir -p "$w"/{gen,classes,dex} "$out"
res=(); if [[ -d "$src/res" ]]; then "$bt/aapt2" compile --dir "$src/res" -o "$w/res.zip"; res+=("$w/res.zip"); fi
if [[ -d "$src/assets" ]]; then res+=(-A "$src/assets"); fi
"$bt/aapt2" link -I "$platform" --manifest "$src/AndroidManifest.xml" --java "$w/gen" -o "$w/app.apk" "${res[@]}"
mapfile -d '' -t inputs < <(find "$src/java" "$w/gen" -type f -name '*.java' -print0)
javac -encoding UTF-8 -source 8 -target 8 -bootclasspath "$platform" -d "$w/classes" "${inputs[@]}"
jar cf "$w/classes.jar" -C "$w/classes" .
"$bt/d8" --min-api 23 --lib "$platform" --output "$w/dex" "$w/classes.jar"
(cd "$w/dex" && zip -q -0 "$w/app.apk" classes*.dex)
"$bt/zipalign" -f 4 "$w/app.apk" "$w/aligned.apk"
keytool -genkeypair -storetype PKCS12 -keystore "$w/debug.p12" -storepass android -keypass android -alias debug -keyalg RSA -keysize 2048 -validity 3650 -dname 'CN=AgentDesk FX Test'
"$bt/apksigner" sign --ks "$w/debug.p12" --ks-key-alias debug --ks-pass pass:android --key-pass pass:android --v4-signing-enabled false --out "$apk" "$w/aligned.apk"
"$bt/apksigner" verify --verbose --print-certs "$apk"
"$bt/zipalign" -c 4 "$apk"
unzip -t "$apk"; unzip -Z1 "$apk" | grep -Fx classes.dex
"$bt/aapt" dump badging "$apk" > "$w/badging"; cat "$w/badging"
grep -F "package: name='io.agentdesk.fx'" "$w/badging"
grep -F 'launchable-activity:' "$w/badging"
"$bt/aapt" dump permissions "$apk" | tee "$w/permissions"
test "$(sed -n "s/^uses-permission: name='\([^']*\)'.*/\1/p" "$w/permissions")" = android.permission.INTERNET
(cd "$out" && sha256sum AgentDesk-FX-debug.apk > AgentDesk-FX-debug.apk.sha256 && cat AgentDesk-FX-debug.apk.sha256)
