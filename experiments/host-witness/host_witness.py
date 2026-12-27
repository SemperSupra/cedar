"""Inert, standalone synthetic host witness. No application/credential access."""
import hashlib, io, json, os, platform, shutil, struct, subprocess, sys, tempfile, wave
from pathlib import Path

def sha(b):
    return hashlib.sha256(b).hexdigest()

def run(argv, data=None, timeout=30):
    try:
        p = subprocess.run(argv, input=data, capture_output=True, timeout=timeout, check=False)
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return None, b""

def main(out):
    evidence = {"schema": 1, "scope": "synthetic-host-witness-not-app-or-device-qualification",
                "system": platform.system(), "machine": platform.machine(),
                "python": platform.python_version(), "required": {}, "optional": {},
                "mobile": {}, "notQualified": ["graphical-app", "physical-audio", "mobile-app",
                    "hardware-input", "production-admission", "cross-incarnation-continuity"]}
    checks = evidence["required"]
    sample = "Cedar • Deutsch • ภาษาไทย".encode("utf-8")
    with tempfile.TemporaryDirectory(prefix="synthetic-witness-") as dirname:
        root = Path(dirname)
        a, b = root / "initial", root / "replaced"
        a.write_bytes(sample)
        b.write_bytes(b"old")
        os.replace(a, b)
        checks["tempFileAtomicReplaceReadback"] = b.read_bytes() == sample and not a.exists()
        code, stdout = run([sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"], sample)
        checks["nativeChildProcessByteRoundtrip"] = code == 0 and stdout == sample
    checks["tempCleanup"] = not root.exists()
    pcm = struct.pack("<8h", 0, 100, -100, 200, -200, 300, -300, 0)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        w.writeframes(pcm)
    with wave.open(io.BytesIO(buf.getvalue()), "rb") as w:
        checks["pcmWavDigitalRoundtrip"] = (w.getframerate(), w.getnchannels(), w.getsampwidth(), w.readframes(8)) == (22050, 1, 2, pcm)
    evidence["semanticHash"] = sha(sample)
    evidence["pcmHash"] = sha(pcm)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        frame = bytes(range(12))
        args = [ffmpeg, "-nostdin", "-v", "error", "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", "2x2", "-i", "pipe:0",
                "-vf", "hflip", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
        code, output = run(args, frame)
        expected = frame[3:6] + frame[:3] + frame[9:12] + frame[6:9]
        evidence["optional"]["ffmpegOfflineFrame"] = {"status": "PASS" if code == 0 and output == expected else "FAIL",
                                                        "outputHash": sha(output), "expectedHash": sha(expected)}
    else:
        evidence["optional"]["ffmpegOfflineFrame"] = {"status": "UNAVAILABLE"}
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    evidence["mobile"]["androidSdkDirectory"] = bool(sdk and Path(sdk).is_dir())
    evidence["mobile"]["androidPlatformJarCount"] = len(list(Path(sdk).glob("platforms/android-*/android.jar"))) if sdk else 0
    evidence["mobile"]["adbAvailable"] = bool(shutil.which("adb"))
    emu = shutil.which("emulator")
    if not emu and sdk:
        p = Path(sdk)/"emulator"/("emulator.exe" if os.name == "nt" else "emulator")
        emu = str(p) if p.is_file() else None
    evidence["mobile"]["androidEmulatorAvailable"] = bool(emu)
    if emu:
        rc, data = run([emu, "-list-avds"])
        evidence["mobile"]["configuredAvdCount"] = len([x for x in data.splitlines() if x.strip()]) if rc == 0 else None
    else:
        evidence["mobile"]["configuredAvdCount"] = None
    evidence["mobile"]["linuxKvmDevicePresent"] = Path("/dev/kvm").exists() if platform.system() == "Linux" else None
    evidence["mobile"]["iosSimulatorAvailable"] = None
    if platform.system() == "Darwin" and shutil.which("xcrun"):
        rc, data = run(["xcrun", "simctl", "list", "devices", "available", "-j"], timeout=45)
        if rc == 0:
            try:
                devices = json.loads(data)["devices"]
                evidence["mobile"]["iosSimulatorAvailable"] = sum(1 for k, values in devices.items() if "iOS" in k for v in values if v.get("isAvailable"))
            except (ValueError, KeyError, TypeError):
                pass
    evidence["status"] = "PASS" if all(checks.values()) else "FAIL"
    Path(out).write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(evidence, sort_keys=True))
    return 0 if evidence["status"] == "PASS" else 1

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
