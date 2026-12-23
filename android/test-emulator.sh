#!/usr/bin/env bash
set -euo pipefail
sdk=${ANDROID_HOME:?}; export PATH="$sdk/platform-tools:$sdk/emulator:$sdk/cmdline-tools/latest/bin:$PATH"
export ANDROID_SERIAL=emulator-5554
mapfile -d '' -t received < <(find incoming -type f -print0)
[[ ${#received[@]} -eq 1 ]]; apk=${received[0]}; "$sdk/build-tools/35.0.0/apksigner" verify "$apk"
[[ -c /dev/kvm ]] || { echo 'No KVM on runner'; exit 1; }
if [[ ! -w /dev/kvm ]]; then sudo setfacl -m "u:$(id -un):rw" /dev/kvm; fi
img='system-images;android-35;google_apis;x86_64'
sdkmanager 'emulator' "$img" </dev/null
printf 'no\n' | avdmanager create avd --name agentdesk-smoke --package "$img" --device pixel_2 --force
mkdir -p screenshots
emulator -avd agentdesk-smoke -port 5554 -accel on -gpu swiftshader -no-window -no-snapshot -no-boot-anim -no-audio -camera-back none -camera-front none > "$RUNNER_TEMP/emulator.log" 2>&1 &
pid=$!
finish(){ status=$?; if [[ $status != 0 ]]; then tail -80 "$RUNNER_TEMP/emulator.log"; timeout 12 adb logcat -d -s 'AndroidRuntime:E' || :; fi; kill "$pid" 2>/dev/null || :; }
trap finish EXIT
adb start-server; timeout 160 adb wait-for-device
for n in $(seq 1 120); do [[ $(timeout 6 adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r') == 1 ]] && break; kill -0 "$pid"; sleep 2; done
[[ $(adb shell getprop sys.boot_completed | tr -d '\r') == 1 ]]
adb shell input keyevent KEYCODE_WAKEUP; adb shell wm dismiss-keyguard
adb shell cmd connectivity airplane-mode enable
adb shell settings put global window_animation_scale 0; adb shell settings put global transition_animation_scale 0; adb shell settings put global animator_duration_scale 0
adb shell wm size 1080x2100; adb shell wm density 300
# Raw artifacts can be returned with a generic filename.
cp -- "$apk" "$RUNNER_TEMP/smoke.apk"; adb install "$RUNNER_TEMP/smoke.apk"
adb shell am start -W -n io.agentdesk.fx/.MainActivity
python3 android/ui-smoke.py
