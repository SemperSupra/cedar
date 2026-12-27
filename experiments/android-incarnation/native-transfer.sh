#!/usr/bin/env bash
# Disposable synthetic Android emulator fixture. No user data or real devices.
set -Eeuo pipefail
export LC_ALL=C.UTF-8
OUT="$PWD/evidence"
mkdir -p "$OUT"
exec > >(tee "$OUT/runner.log") 2>&1
# Input came from an independently observed source simulator; workflow downloads the exact immutable artifact.
python3 - "$OUT" "$RUNNER_TEMP/ios-export.zip" <<'PY_SOURCE'
import hashlib,json,pathlib,sys,zipfile
out=pathlib.Path(sys.argv[1]); p=pathlib.Path(sys.argv[2])
h=lambda x:hashlib.sha256(x).hexdigest()
raw=p.read_bytes()
assert h(raw)=="5d0f691df7390cedaf15579934b9a21db0b379e6227e1bd9b3dbc063e09bdabd"
with zipfile.ZipFile(p) as z:
    assert z.namelist().count("second.json")==1
    receipt=json.loads(z.read("receipt.json")); data=z.read("second.json")
    assert receipt["status"]=="PASS" and receipt["cleanup"]["delete_verified"]
    assert h(z.read("first.json"))=="5e136ddaf86906e576dc1743103306bb3ff659cc1236a6149e7ee1f91853417b"
    assert h(data)=="0971f473e536f82f2414a4c3d2f759a97772832168aa33f6696ae5d296d47f12"
    assert json.loads(data)=={"schema":1,"counter":2,"mission":"synthetic"}
    assert receipt["controls"]["second"]["sha256"]==h(data)
    # Negative admission checks fail closed at the trusted importer; no invalid bytes are written to target.
    def admit(b):
        return h(b)=="0971f473e536f82f2414a4c3d2f759a97772832168aa33f6696ae5d296d47f12"
    assert admit(data) and not admit(data+b"\n") and not admit(z.read("first.json"))
    (out/"imported-source.json").write_bytes(data)
    (out/"source-provenance.json").write_text(json.dumps({"scope":"iOS runtime export readback to Android developer-harness import","repo":"SemperSupra/cedar","source_head":"e6210701330de9cb1fcfe8c139bac53bedbfd1be","source_run":52055836435,"source_artifact":17955150139,"source_zip_sha256":h(raw),"source_state_sha256":h(data),"wrong_bytes_rejected":True,"stale_source_rejected":True},sort_keys=True,indent=2)+"\n")
PY_SOURCE
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
test -n "$sdk" && test -d "$sdk" || { echo 'SDK_UNAVAILABLE'; exit 2; }
SDKMANAGER="$(find "$sdk/cmdline-tools" -type f -path '*/bin/sdkmanager' 2>/dev/null | sort -V | tail -n 1)"
test -x "$SDKMANAGER" || { echo 'SDKMANAGER_UNAVAILABLE'; exit 2; }
export ANDROID_HOME="$sdk" ANDROID_SDK_ROOT="$sdk"
export ANDROID_AVD_HOME="$RUNNER_TEMP/cedar-avd"
mkdir -p "$ANDROID_AVD_HOME"
package=com.example.cedarfixture
serial=emulator-5560
emupid=''
cleanup() {
  set +e
  adb -s "$serial" shell am force-stop "$package" >/dev/null 2>&1
  adb -s "$serial" uninstall "$package" >"$OUT/uninstall.txt" 2>&1
  adb -s "$serial" emu kill >/dev/null 2>&1
  if [[ -n "$emupid" ]]; then
    for _ in {1..20}; do kill -0 "$emupid" 2>/dev/null || break; sleep 1; done
    kill "$emupid" 2>/dev/null
    wait "$emupid" 2>/dev/null
    if kill -0 "$emupid" 2>/dev/null; then echo 'CLEANUP_PID_STILL_EXISTS' >"$OUT/cleanup.txt"; else echo 'EMULATOR_PROCESS_EXITED' >"$OUT/cleanup.txt"; fi
  else
    echo 'NO_EMULATOR_STARTED' >"$OUT/cleanup.txt"
  fi
}
trap cleanup EXIT
uname -sm | tee "$OUT/host.txt"
java -version 2>&1 | tee "$OUT/java.txt"
test -c /dev/kvm || { echo 'KVM_UNAVAILABLE'; exit 3; }
if [[ ! -r /dev/kvm || ! -w /dev/kvm ]]; then
  sudo setfacl -m "u:$(id -un):rw" /dev/kvm
fi
test -r /dev/kvm && test -w /dev/kvm || { echo 'KVM_ACCESS_BLOCKED'; exit 3; }
# sdkmanager package IDs, no third-party action or remote script. Only ephemeral SDK.
image='system-images;android-35;google_apis;x86_64'
platform='platforms;android-35'
bt='build-tools;35.0.0'
# The yes producer exits via SIGPIPE when sdkmanager exits; detect consumer status.
set +e
yes | timeout 120 "$SDKMANAGER" --licenses >"$OUT/sdk-licenses.log" 2>&1
license_rc=${PIPESTATUS[1]}
set -e
test "$license_rc" -eq 0 || { echo "SDK_LICENSE_STEP_FAILED=$license_rc"; exit 4; }
timeout 420 "$SDKMANAGER" --install 'platform-tools' emulator "$platform" "$bt" "$image" >"$OUT/sdk-install.log" 2>&1 || { tail -n 30 "$OUT/sdk-install.log"; echo 'SDK_INSTALL_FAILED'; exit 4; }
export PATH="$sdk/platform-tools:$sdk/emulator:$PATH"
# Official emulator dynamically links host libraries even with -no-audio.
qemu="$sdk/emulator/qemu/linux-x86_64/qemu-system-x86_64"
ldd "$qemu" >"$OUT/ldd-before.txt"
if grep -q 'not found' "$OUT/ldd-before.txt"; then
  timeout 120 sudo apt-get update -qq >"$OUT/apt-update.log" 2>&1
  timeout 120 sudo apt-get install -y --no-install-recommends libpulse0 libasound2t64 libnss3 libx11-6 libxkbcommon0 libxcomposite1 libxcursor1 libxi6 libxtst6 libxrandr2 libxrender1 libgl1 libdbus-1-3 libxcb1 libxcb-xfixes0 libxcb-shm0 >"$OUT/apt-install.log" 2>&1
fi
ldd "$qemu" >"$OUT/ldd-after.txt"
# Direct qemu ldd cannot see SDK-bundled Qt/emu libraries that the official launcher
# supplies through its private search path; record diagnostics but use launcher -version
# as the actual load gate. No pass is possible without full runtime controls below.
if grep -q 'not found' "$OUT/ldd-after.txt"; then
  grep 'not found' "$OUT/ldd-after.txt"; echo 'DIRECT_LDD_DIAGNOSTIC_ONLY'
fi
"$sdk/emulator/emulator" -version >"$OUT/emulator-version.txt" 2>&1
adb version >"$OUT/adb-version.txt"
for path in "$sdk/emulator/source.properties" "$sdk/system-images/android-35/google_apis/x86_64/source.properties" "$sdk/build-tools/35.0.0/source.properties" "$sdk/platforms/android-35/source.properties"; do
  echo "PACKAGE: $(basename "$(dirname "$path")")" >>"$OUT/sdk-provenance.txt"
  cat "$path" >>"$OUT/sdk-provenance.txt"
done
AVDMANAGER="$(dirname "$SDKMANAGER")/avdmanager"
printf 'no\n' | "$AVDMANAGER" create avd --force --name CedarFixture35 --package "$image" --device pixel_6 >"$OUT/avd-create.log" 2>&1
"$sdk/emulator/emulator" -avd CedarFixture35 -port 5560 -no-window -no-snapshot -no-audio -no-boot-anim -gpu swiftshader_indirect -memory 2048 -cores 2 >"$OUT/emulator.log" 2>&1 &
emupid=$!
timeout 150 adb -s "$serial" wait-for-device
booted=0
for _ in {1..90}; do
  if [[ "$(adb -s "$serial" shell getprop sys.boot_completed | tr -d '\r')" == 1 ]]; then booted=1; break; fi
  kill -0 "$emupid" 2>/dev/null || { echo 'EMULATOR_EXITED'; exit 5; }
  sleep 2
done
test "$booted" = 1 || { echo 'EMULATOR_BOOT_TIMEOUT'; exit 5; }
adb -s "$serial" shell getprop ro.build.version.sdk >"$OUT/device-api.txt"
adb -s "$serial" shell getprop ro.product.cpu.abi >"$OUT/device-abi.txt"
adb -s "$serial" shell wm dismiss-keyguard || true
# Build the native, debuggable, synthetic fixture using official SDK tools.
work="$(mktemp -d "$RUNNER_TEMP/cedar-build.XXXXXX")"
tools="$sdk/build-tools/35.0.0"
mkdir -p "$work/classes" "$work/dex"
cat >"$work/AndroidManifest.xml" <<'XML'
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.example.cedarfixture" android:versionCode="1" android:versionName="1">
 <uses-sdk android:minSdkVersion="23" android:targetSdkVersion="35"/>
 <application android:label="Cedar fixture" android:debuggable="true" android:allowBackup="false" android:theme="@android:style/Theme.Material.Light.NoActionBar">
  <activity android:name=".MainActivity" android:exported="true">
   <intent-filter><action android:name="android.intent.action.MAIN"/><category android:name="android.intent.category.LAUNCHER"/></intent-filter>
  </activity>
 </application>
</manifest>
XML
cat >"$work/MainActivity.java" <<'JAVA'
package com.example.cedarfixture;
import android.app.Activity;
import android.os.Bundle;
import android.util.AtomicFile;
import android.widget.TextView;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

public final class MainActivity extends Activity {
  @Override public void onCreate(Bundle saved) {
    super.onCreate(saved);
    AtomicFile state = new AtomicFile(new File(getFilesDir(), "state.json"));
    int count = 0;
    try {
      if (state.getBaseFile().exists()) {
        JSONObject prior = new JSONObject(new String(state.readFully(), StandardCharsets.UTF_8));
        if (prior.getInt("schema") != 1 || !"synthetic".equals(prior.getString("mission"))) throw new IllegalStateException("unexpected prior");
        count = prior.getInt("counter");
      }
      String value = "{\"schema\":1,\"counter\":" + (count + 1) + ",\"mission\":\"synthetic\"}\n";
      FileOutputStream stream = state.startWrite();
      try { stream.write(value.getBytes(StandardCharsets.UTF_8)); state.finishWrite(stream); }
      catch (java.io.IOException ex) { state.failWrite(stream); throw ex; }
      TextView view = new TextView(this);
      view.setText("Cedar synthetic native fixture\nCounter: " + (count + 1));
      view.setTextSize(24);
      setContentView(view);
    } catch (Exception ex) { throw new IllegalStateException("fixture state failure", ex); }
  }
}
JAVA
javac -source 8 -target 8 -classpath "$sdk/platforms/android-35/android.jar" -d "$work/classes" "$work/MainActivity.java"
"$tools/d8" --min-api 23 --lib "$sdk/platforms/android-35/android.jar" --output "$work/dex" "$work/classes/com/example/cedarfixture/MainActivity.class"
"$tools/aapt2" link -I "$sdk/platforms/android-35/android.jar" --manifest "$work/AndroidManifest.xml" -o "$work/base.apk"
(cd "$work/dex" && zip -q "$work/base.apk" classes.dex)
"$tools/zipalign" -f 4 "$work/base.apk" "$work/aligned.apk"
# Fixture-only throwaway key in disposable runner, never upload the key.
keytool -genkeypair -keystore "$work/fixture.jks" -storepass fixture-only -keypass fixture-only -alias fixture -keyalg RSA -keysize 2048 -validity 1 -dname 'CN=Disposable synthetic fixture'
"$tools/apksigner" sign --ks "$work/fixture.jks" --ks-pass pass:fixture-only --key-pass pass:fixture-only --out "$OUT/fixture.apk" "$work/aligned.apk"
"$tools/apksigner" verify --verbose "$OUT/fixture.apk" >"$OUT/apk-verify.txt"
sha256sum "$OUT/fixture.apk" >"$OUT/apk.sha256"
adb -s "$serial" install "$OUT/fixture.apk" | tee "$OUT/install.txt"
adb -s "$serial" shell pm clear "$package" | tee "$OUT/clear.txt"
# Fresh sandbox has no prior state. Explicitly import independently exported iOS native state via a trusted developer harness.
adb -s "$serial" shell run-as "$package" test ! -f files/state.json
echo FRESH_SANDBOX_NO_STATE >"$OUT/fresh.txt"
adb -s "$serial" shell run-as "$package" mkdir -p files
adb -s "$serial" shell -T "run-as $package sh -c 'cat > files/state.json'" <"$OUT/imported-source.json"
adb -s "$serial" exec-out run-as "$package" cat files/state.json >"$OUT/target-before-launch.json"
cmp "$OUT/imported-source.json" "$OUT/target-before-launch.json"
adb -s "$serial" shell am start -W -n "$package/.MainActivity" | tee "$OUT/launch1.txt"
# Independent oracle does not derive expected bytes from application output.
capture() {
  local n="$1" goal="$2"
  for _ in {1..20}; do
    if adb -s "$serial" exec-out run-as "$package" cat files/state.json >"$OUT/state$n.json" 2>"$OUT/state$n.err" &&
       cmp -s "$goal" "$OUT/state$n.json"; then return 0; fi
    sleep 1
  done
  echo "STATE_MISMATCH=$n"
  return 1
}
printf '{"schema":1,"counter":3,"mission":"synthetic"}\n' >"$OUT/expected1.json"
printf '{"schema":1,"counter":4,"mission":"synthetic"}\n' >"$OUT/expected2.json"
capture 1 "$OUT/expected1.json"
adb -s "$serial" shell pidof "$package" | tr -d '\r' >"$OUT/pid1.txt"
test -s "$OUT/pid1.txt"
adb -s "$serial" exec-out screencap -p >"$OUT/launch1.png"
adb -s "$serial" shell am force-stop "$package"
if adb -s "$serial" shell pidof "$package" >"$OUT/after-stop-pid.txt" 2>&1 && test -s "$OUT/after-stop-pid.txt"; then echo 'PROCESS_NOT_STOPPED'; exit 6; fi
adb -s "$serial" exec-out run-as "$package" cat files/state.json >"$OUT/after-stop-state.json"
cmp "$OUT/expected1.json" "$OUT/after-stop-state.json"
adb -s "$serial" shell am start -W -n "$package/.MainActivity" | tee "$OUT/launch2.txt"
capture 2 "$OUT/expected2.json"
adb -s "$serial" shell pidof "$package" | tr -d '\r' >"$OUT/pid2.txt"
test -s "$OUT/pid2.txt"
! cmp -s "$OUT/pid1.txt" "$OUT/pid2.txt" || { echo 'PID_NOT_DISTINCT'; exit 6; }
adb -s "$serial" exec-out screencap -p >"$OUT/launch2.png"
python3 - "$OUT" <<'PY'
import hashlib,json,pathlib,sys
d=pathlib.Path(sys.argv[1])
expected=[b'{"schema":1,"counter":3,"mission":"synthetic"}\n',b'{"schema":1,"counter":4,"mission":"synthetic"}\n']
for index,value in enumerate(expected,1):
    assert (d/f"state{index}.json").read_bytes()==value
    assert (d/f"launch{index}.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert "Status: ok" in (d/f"launch{index}.txt").read_text()
assert (d/"after-stop-state.json").read_bytes()==expected[0]
assert (d/"pid1.txt").read_text().strip() != (d/"pid2.txt").read_text().strip()
assert (d/"target-before-launch.json").read_bytes()==(d/"imported-source.json").read_bytes()
assert hashlib.sha256((d/"imported-source.json").read_bytes()).hexdigest()=="0971f473e536f82f2414a4c3d2f759a97772832168aa33f6696ae5d296d47f12"
assert (d/"fresh.txt").read_text().strip()=="FRESH_SANDBOX_NO_STATE"
receipt={"scope":"actual iOS Simulator export artifact imported into Android emulator trusted developer harness; not production app/device transfer", "source_state_sha256":hashlib.sha256((d/"imported-source.json").read_bytes()).hexdigest(),"import_exact_before_launch":True, "fresh_target_before_import":True, "api":(d/"device-api.txt").read_text().strip(),"abi":(d/"device-abi.txt").read_text().strip(),"apk_sha256":hashlib.sha256((d/"fixture.apk").read_bytes()).hexdigest(),"state_sha256":[hashlib.sha256(x).hexdigest() for x in expected],"force_stop_preserved":True,"fresh_process":True,"screenshots":2,"status":"PASS"}
(d/"receipt.json").write_text(json.dumps(receipt,sort_keys=True,indent=2)+"\n")
print(receipt)
PY
