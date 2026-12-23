#!/usr/bin/env bash
set -euo pipefail
B=$(mktemp -d)
trap 'rm -rf -- "$B"' EXIT
javac -encoding UTF-8 -d "$B" android/app/src/main/java/io/agentdesk/fx/FxCommand.java android/tests/FxCommandTest.java
java -cp "$B" io.agentdesk.fx.FxCommandTest
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:?Android SDK not found}}
platform="$sdk/platforms/android-35/android.jar"
javac -encoding UTF-8 -cp "$platform" -d "$B" android/app/src/main/java/io/agentdesk/fx/FxClient.java android/tests/FxClientTest.java
java -cp "$B:$platform" io.agentdesk.fx.FxClientTest
