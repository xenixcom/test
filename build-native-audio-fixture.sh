#!/usr/bin/env bash
# Build the existing public synthetic audio probes without the historical V8 zip.
# This is a different APK build fixture, not a byte-for-byte rebuild of V8.
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
cd "$root"
sdk="${ANDROID_SDK_ROOT:-${ANDROID_HOME:?Android SDK not configured}}"
platform="$sdk/platforms/android-33/android.jar"
tools="$sdk/build-tools/35.0.0"
test -f "$platform"
for tool in aapt2 d8 zipalign apksigner; do test -x "$tools/$tool"; done
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
out="$root/source/Echo/android/app/build/outputs/apk/debug"
mkdir -p "$out"
# Use one ephemeral debug key for both APKs, so install -r is valid in this job.
keytool -genkeypair -keystore "$work/debug.jks" -storepass android -keypass android \
  -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 3650 \
  -dname 'CN=Echo Synthetic Test,O=Echo,C=US' >/dev/null
cat > "$work/AndroidManifest.xml" <<'EOF'
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="io.ionic.echo" android:versionCode="1" android:versionName="1.0">
    <uses-sdk android:minSdkVersion="23" android:targetSdkVersion="33"/>
    <uses-permission android:name="android.permission.RECORD_AUDIO"/>
    <application android:label="Echo Synthetic Audio" android:debuggable="true"
        android:allowBackup="false">
        <activity android:name=".MainActivity" android:exported="true"/>
    </application>
</manifest>
EOF
build() {
  local source="$1" name="$2" stage="$work/$2"
  mkdir -p "$stage/classes" "$stage/dex"
  cp "$root/$source" "$stage/MainActivity.java"
  # Use JDK Java 8 platform symbols for lambda compilation; D8 handles Android desugaring.
  javac --release 8 -classpath "$platform" -d "$stage/classes" "$stage/MainActivity.java"
  jar cf "$stage/classes.jar" -C "$stage/classes" .
  "$tools/d8" --min-api 23 --lib "$platform" --output "$stage/dex" "$stage/classes.jar"
  "$tools/aapt2" link -I "$platform" --manifest "$work/AndroidManifest.xml" -o "$stage/unsigned.apk"
  (cd "$stage/dex"; test -f classes.dex; zip -q "$stage/unsigned.apk" classes*.dex)
  "$tools/zipalign" -f 4 "$stage/unsigned.apk" "$stage/aligned.apk"
  "$tools/apksigner" sign --ks "$work/debug.jks" --ks-pass pass:android \
    --key-pass pass:android --ks-key-alias androiddebugkey --out "$out/$name.apk" "$stage/aligned.apk"
  "$tools/apksigner" verify --verbose --print-certs "$out/$name.apk"
  "$tools/aapt2" dump badging "$out/$name.apk"
}
build EchoMicActivity.java app-debug
build "${ECHO_LIFECYCLE_SOURCE:-EchoWarmupActivity.java}" app-lifecycle
sha256sum "$out/app-debug.apk" "$out/app-lifecycle.apk"
# Fail closed if the two distinct APKs do not share a certificate.
cert() { "$tools/apksigner" verify --print-certs "$1" | sed -n 's/^Signer #1 certificate SHA-256 digest: //p'; }
a="$(cert "$out/app-debug.apk")"
b="$(cert "$out/app-lifecycle.apk")"
test -n "$a" && test "$a" = "$b"
test "$(sha256sum "$out/app-debug.apk" | cut -d' ' -f1)" != "$(sha256sum "$out/app-lifecycle.apk" | cut -d' ' -f1)"
echo "NATIVE_FIXTURE_BUILD_PASS certificate_sha256=$a"
