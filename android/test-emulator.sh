#!/usr/bin/env bash
# Disposable, offline acceptance on the branch's GitHub-hosted CI runner only.
set -euo pipefail

die() { printf 'FAIL [%s]: %s\n' "$phase" "$*" >&2; exit 1; }
bounded() { local secs=$1; shift; timeout -k 5s "${secs}s" "$@"; }
phase=runner-guard
# This acceptance permission is limited to the exact disposable public CI job.
# https://docs.github.com/en/actions/reference/runners/github-hosted-runners
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted &&
   ${RUNNER_OS:-} == Linux && ${RUNNER_ARCH:-} == X64 &&
   ${GITHUB_REPOSITORY:-} == nurislamtagirov444-wq/hydrac &&
   ${GITHUB_REF:-} == refs/heads/fx-android-acceptance &&
   ${GITHUB_JOB:-} == emulator && ${GITHUB_EVENT_NAME:-} == push &&
   ${GITHUB_RUN_ATTEMPT:-} == 1 ]] || die 'not the authorized disposable CI job'
phase=artifacts
sdk=${ANDROID_HOME:?ANDROID_HOME must name the installed SDK}
[[ $sdk == /* ]] || die 'SDK must be absolute'
export ANDROID_SDK_ROOT="$sdk"
tools="$sdk/cmdline-tools/latest/bin"
export ADB="$sdk/platform-tools/adb" ANDROID_SERIAL=emulator-5554
emu="$sdk/emulator/emulator"
bt="$sdk/build-tools/35.0.0"
work=$(mktemp -d "${RUNNER_TEMP:?}/agentdesk-avd.XXXXXXXX")
# Align modern and legacy lookups. ANDROID_SDK_HOME is the parent of .android,
# NOT the SDK installation. Keep HOME isolated for tools falling back to it.
export HOME="$work/home" ANDROID_SDK_HOME="$work/home"
export ANDROID_USER_HOME="$HOME/.android" ANDROID_EMULATOR_HOME="$HOME/.android"
export ANDROID_AVD_HOME="$ANDROID_USER_HOME/avd"
mkdir -p "$ANDROID_AVD_HOME" screenshots
img='system-images;android-35;google_apis;x86_64'
name=agentdesk-smoke
dir="$ANDROID_AVD_HOME/$name.avd"
log="$work/emulator.log"
pid=
acl_saved=0
acl_file="$work/kvm-acl.txt"
finish() {
  local rc=$?; trap - EXIT; set +e
  if (( rc != 0 )) && [[ -s $log ]]; then
    printf 'Failed phase: %s; emulator diagnostic:\n' "$phase" >&2
    tail -60 "$log" | sed -E 's/(Sending adb public key|androidboot.qemu.adb.pubkey=).*/\1 [omitted]/' >&2
  fi
  if [[ -n $pid ]] && kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null
    for _ in {1..5}; do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
    kill -KILL "$pid" 2>/dev/null || :
  fi
  if [[ -n $pid ]]; then wait "$pid" 2>/dev/null || :; fi
  if (( acl_saved )); then
    if bounded 15 sudo -n setfacl --set-file="$acl_file" /dev/kvm; then
      echo 'Original /dev/kvm ACL restored.'
    else
      echo 'FAIL [cleanup]: could not restore temporary device ACL; disposable runner will be destroyed.' >&2
      rc=1
    fi
  fi
  exit "$rc"
}
trap finish EXIT
for tool in "$tools/sdkmanager" "$tools/avdmanager" "$bt/apksigner" "$ADB"; do
  [[ -x $tool ]] || die "required SDK tool missing: $tool"
done

# Artifacts are raw downloads. Never evaluate a path from the checksum file.
[[ -d incoming && -d incoming-checksum ]] || die 'APK/checksum directories missing'
mapfile -d '' -t apks < <(find incoming -type f -print0)
mapfile -d '' -t sums < <(find incoming-checksum -type f -print0)
[[ ${#apks[@]} -eq 1 && ${#sums[@]} -eq 1 ]] || die 'expected one APK and one checksum'
mapfile -t records < "${sums[0]}"
[[ ${#records[@]} -eq 1 ]] || die 'bad checksum line count'
record_re='^([a-f0-9]{64})  AgentDesk-FX-debug\.apk$'
[[ ${records[0]} =~ $record_re ]] || die 'invalid checksum record'
expected=${BASH_REMATCH[1]}
actual=$(sha256sum < "${apks[0]}")
actual=${actual%% *}
[[ $actual == "$expected" ]] || die 'downloaded APK checksum does not match build'
printf 'APK SHA-256 verified: %s\n' "$actual"
apk="$work/verified.apk"
cp -- "${apks[0]}" "$apk"
bounded 30 "$bt/apksigner" verify --verbose --print-certs "$apk"

phase=avd
# https://developer.android.com/tools/variables
# https://developer.android.com/tools/avdmanager
bounded 420 "$tools/sdkmanager" --sdk_root="$sdk" 'emulator' "$img" </dev/null
[[ -x $emu ]] || die 'SDK emulator missing after installation'

phase=kvm-preflight
[[ -c /dev/kvm && ! -L /dev/kvm ]] || die 'KVM character device unavailable; no software fallback'
stat -c 'KVM device mode=%a owner=%u group=%g' /dev/kvm
# GitHub supports hardware acceleration; grant the current runner UID only,
# on this single device and only in this ephemeral job. No group, udev, or
# global changes; restore the original ACL in the EXIT trap.
if [[ ! -r /dev/kvm || ! -w /dev/kvm ]]; then
  command -v getfacl >/dev/null && command -v setfacl >/dev/null || die 'device ACL tools unavailable'
  bounded 10 getfacl -c /dev/kvm > "$acl_file" || die 'cannot snapshot device ACL'
  [[ -s $acl_file ]] || die 'empty device ACL snapshot'
  # Do not let mask recalculation widen another named principal's existing ACL.
  if grep -Eq '^(user|group):[^:]+:|^mask:' "$acl_file"; then
    die 'unexpected extended device ACL; refusing to alter it'
  fi
  acl_saved=1
  bounded 15 sudo -n setfacl -m "u:$(id -u):rw" /dev/kvm || die 'temporary per-UID KVM ACL failed'
  echo 'Temporary KVM device access granted to current CI UID only.'
fi
[[ -r /dev/kvm && -w /dev/kvm ]] || die 'KVM device remains inaccessible'
accel_rc=0
accel_result=$(bounded 20 "$emu" -accel-check 2>&1) || accel_rc=$?
printf 'emulator -accel-check exit=%s\n%s\n' "$accel_rc" "$accel_result"
(( accel_rc == 0 )) && grep -Fx '0' <<<"$accel_result" >/dev/null &&
  grep -Ei 'KVM.*installed and usable' <<<"$accel_result" >/dev/null ||
  die 'KVM acceleration not proven; no software fallback'
echo 'Hardware KVM preflight passed.'
phase=avd
bounded 90 "$tools/avdmanager" create avd -n "$name" -k "$img" -p "$dir" --device pixel_2 <<<no
ini="$ANDROID_AVD_HOME/$name.ini"
[[ -s $ini ]] || die 'AVD registry absent from isolated ANDROID_AVD_HOME'
grep -Fx "path=$dir" "$ini" >/dev/null || die 'AVD registry points to unexpected directory'
[[ -s $dir/config.ini ]] || die 'AVD config.ini is missing'
listed=$(bounded 15 "$emu" -list-avds)
grep -Fx "$name" <<<"$listed" >/dev/null || die 'emulator cannot discover AVD, refusing boot'
printf 'AVD creation and emulator discovery verified: %s\n' "$name"

phase=boot
boot_budget=300
printf 'Emulator acceleration=on, boot+PM deadline=%ss\n' "$boot_budget"
bounded 15 "$ADB" start-server
devices=$(bounded 8 "$ADB" devices)
if grep -Eq "^$ANDROID_SERIAL[[:space:]]" <<<"$devices"; then die 'target serial already occupied'; fi
"$emu" -avd "$name" -port 5554 -accel on -gpu swiftshader -no-window -no-snapshot \
  -no-boot-anim -no-audio -camera-back none -camera-front none >"$log" 2>&1 &
pid=$!
ad() { bounded 18 "$ADB" -s "$ANDROID_SERIAL" "$@"; }
probe() { bounded 5 "$ADB" -s "$ANDROID_SERIAL" "$@" 2>/dev/null | tr -d '\r'; }
until_at=$((SECONDS + boot_budget)); ready=0
while (( SECONDS < until_at )); do
  kill -0 "$pid" 2>/dev/null || die 'emulator exited before readiness'
  if [[ $(probe get-state) == device && $(probe shell getprop sys.boot_completed) == 1 &&
        $(probe shell pm path android) == package:* ]]; then ready=1; break; fi
  sleep 2
done
((ready)) || die 'timed out waiting for selected serial, boot, and package manager'
avd_reply=$(ad emu avd name | tr -d '\r')
grep -Fx "$name" <<<"$avd_reply" >/dev/null || die 'unexpected AVD on target serial'
api=$(probe shell getprop ro.build.version.sdk)
abi=$(probe shell getprop ro.product.cpu.abi)
[[ $api == 35 && $abi == x86_64 ]] || die 'unexpected emulator API or ABI'
printf 'Boot and PM verified: %s %s API %s / %s\n' "$ANDROID_SERIAL" "$name" "$api" "$abi"

# A completed boot and responsive package manager do not imply that all Android
# binder services are registered yet, especially under software CPU emulation.
phase=offline-services
services_until=$((SECONDS + 120))
wait_service() {
  local name=$1 status='not probed'
  while (( SECONDS < services_until )); do
    kill -0 "$pid" 2>/dev/null || die "emulator exited waiting for $name service"
    status=$(probe shell service check "$name") || status='probe failed'
    if [[ $status == "Service $name: found" ]]; then
      printf 'Binder ready: %s\n' "$name"
      return 0
    fi
    sleep 2
  done
  die "service $name did not become ready; last status: $status"
}
for service in settings connectivity wifi input window activity; do wait_service "$service"; done
phase=offline-wakeup
ad shell input keyevent KEYCODE_WAKEUP || die 'wakeup failed'
ad shell wm dismiss-keyguard || die 'dismiss-keyguard failed'
phase=offline-airplane
ad shell cmd connectivity airplane-mode enable || die 'airplane-mode enable failed'
phase=offline-wifi
ad shell svc wifi disable || die 'Wi-Fi disable failed'
phase=offline-data
# svc data disable invokes cmd phone data disable on Android 15. Do not ignore
# a missing phone service on an image that declares telephony.
phone=$(probe shell service check phone) || phone='probe failed'
printf 'Initial phone service: %s\n' "$phone"
feature_state() {
  local out rc=0
  out=$(ad shell cmd package has-feature "$1" | tr -d '\r') || rc=$?
  case "$rc:$out" in
    0:true) echo true ;;
    1:false) echo false ;;
    *) printf 'Unrecognized package feature state for %s (rc=%s): %s\n' "$1" "$rc" "$out" >&2; return 2 ;;
  esac
}
data_state='disabled via svc'
if [[ $phone != 'Service phone: found' ]]; then
  telephony=$(feature_state android.hardware.telephony) || die 'cannot determine telephony feature'
  mobile=$(feature_state android.hardware.telephony.data) || die 'cannot determine telephony.data feature'
  printf 'PackageManager features: telephony=%s telephony.data=%s\n' "$telephony" "$mobile"
  if [[ $phone == 'Service phone: not found' && $telephony == false && $mobile == false ]]; then
    data_state='not applicable: PackageManager confirms no telephony or telephony.data feature'
  else
    wait_service phone
  fi
fi
if [[ $data_state == 'disabled via svc' ]]; then
  ad shell svc data disable || die 'mobile-data disable failed'
fi
phase=offline-verify
# Observe ConnectivityService, not a ping to an external machine. Airplane
# mode alone does not ensure Wi-Fi is down. No per-app packet accounting here.
offline() {
  local dump wireless
  [[ $(probe shell settings get global airplane_mode_on) == 1 ]] || return 1
  wireless=$(ad shell cmd wifi status | tr -d '\r') || return 1
  grep -Ei '^[[:space:]]*wi-?fi is disabled[[:space:]]*$' <<<"$wireless" >/dev/null || return 1
  dump=$(ad shell dumpsys connectivity | tr -d '\r') || return 1
  grep -E '^[[:space:]]*Active default network: none[[:space:]]*$' <<<"$dump" >/dev/null
}
end=$((SECONDS + 45)); while ! offline; do
  ((SECONDS < end)) || die 'airplane/Wi-Fi/default network state not confirmed'
  sleep 1
done
printf 'Offline verified: airplane=1, Wi-Fi disabled, no active default network; mobile data %s.\n' "$data_state"
for key in window_animation_scale transition_animation_scale animator_duration_scale; do
  ad shell settings put global "$key" 0
done
ad shell wm size 1080x2100
ad shell wm density 300

phase=install
install_result=$(bounded 70 "$ADB" -s "$ANDROID_SERIAL" install "$apk" | tr -d '\r')
grep -Fx Success <<<"$install_result" >/dev/null || die 'verified APK install did not return Success'
[[ $(probe shell pm path io.agentdesk.fx) == package:* ]] || die 'installed package not found'
launch=$(ad shell am start -W -n io.agentdesk.fx/.MainActivity | tr -d '\r')
grep -Eq '^Status: ok[[:space:]]*$' <<<"$launch" || die 'Activity Manager did not confirm launch'
printf '%s\n' "$launch"
phase=ui
bounded 360 python3 android/ui-smoke.py
offline || die 'network isolation state changed during UI smoke'
printf 'Android UI flows returned success; offline state rechecked.\n'
