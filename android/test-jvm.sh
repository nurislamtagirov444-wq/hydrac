#!/usr/bin/env bash
set -euo pipefail
B=$(mktemp -d)
trap 'rm -rf -- "$B"' EXIT
base=android/app/src/main/java/io/agentdesk/fx
javac -encoding UTF-8 -d "$B" "$base/FxCommand.java" android/tests/FxCommandTest.java
java -cp "$B" io.agentdesk.fx.FxCommandTest
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:?Android SDK not found}}
platform="$sdk/platforms/android-35/android.jar"
javac -encoding UTF-8 -cp "$platform" -d "$B" "$base/FxClient.java"
# Compile the production class against the actual Android SDK, but do not run
# its Stub!-only JSON methods on a desktop JVM. The pinned checkout is test-only.
json_src=.ci/json-java/src/main/java/org/json
test -f "$json_src/JSONObject.java" || { echo 'Missing CI checkout stleary/JSON-java@24fafcffebf2f217fe7aa2d60438019893a0a509 in .ci/json-java' >&2; exit 1; }
mkdir -p "$B/json"
javac -encoding UTF-8 -d "$B/json" "$json_src"/*.java
javac -encoding UTF-8 -cp "$B:$B/json" -d "$B" android/tests/FxClientTest.java android/tests/FxProfilesTest.java
java -cp "$B:$B/json" io.agentdesk.fx.FxClientTest
java -cp "$B:$B/json" io.agentdesk.fx.FxProfilesTest
