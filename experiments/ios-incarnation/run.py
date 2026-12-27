"""Standalone synthetic simulator app lifecycle; no private source/data."""
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

OUT = Path(sys.argv[1]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
SRC = Path(__file__).with_name("main.m")
BUNDLE = "org.example.cedar.syntheticwitness"
receipt = {
    "scope": "native iOS Simulator synthetic application; not real hardware or release",
    "host": {"system": platform.system(), "machine": platform.machine()},
    "source_sha256": hashlib.sha256(SRC.read_bytes()).hexdigest(),
    "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    "controls": {}, "commands": [], "cleanup": {}, "errors": []
}
device = None
installed = False
def save():
    (OUT / "receipt.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n")

def cmd(args, timeout=60, check=True, retain=True):
    try:
        p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        receipt["commands"].append({"args":args, "timeout":timeout})
        save()
        raise
    record = {"args": args, "exit": p.returncode}
    if retain:
        record.update(stdout=p.stdout[-5000:], stderr=p.stderr[-5000:])
    receipt["commands"].append(record)
    save()
    if check and p.returncode:
        raise RuntimeError(f"{args[0:3]} returned {p.returncode}")
    return p

def sim(*args, **kwargs):
    return cmd(["xcrun","simctl",*args], **kwargs)

def wait_state(path, expected, name):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if path.is_file():
            observed = path.read_bytes()
            if observed == expected: break
        time.sleep(0.25)
    else:
        if path.is_file():
            (OUT / (name+"-unexpected.bin")).write_bytes(path.read_bytes())
        raise RuntimeError(f"Incorrect or missing {name} state")
    (OUT/(name+".json")).write_bytes(observed)
    receipt["controls"][name] = {
        "exact": True,
        "sha256": hashlib.sha256(observed).hexdigest(),
        "bytes": len(observed)
    }
    save()

def launch():
    p = sim("launch", device, BUNDLE)
    match = re.search(re.escape(BUNDLE)+r":\s*(\d+)", p.stdout)
    if not match:
        raise RuntimeError("Cannot establish launched process identity")
    return int(match.group(1))

try:
    if platform.system() != "Darwin":
        raise RuntimeError("Darwin runner required")
    with tempfile.TemporaryDirectory(prefix="cedar-ios-witness-") as work:
        app = Path(work)/"Witness.app"
        app.mkdir()
        info = {
            "CFBundleIdentifier": BUNDLE, "CFBundleExecutable": "Witness",
            "CFBundlePackageType": "APPL", "CFBundleName": "SyntheticWitness",
            "CFBundleDisplayName": "Synthetic Witness", "CFBundleVersion": "1",
            "CFBundleShortVersionString": "1.0", "MinimumOSVersion": "15.0",
            "CFBundleSupportedPlatforms": ["iPhoneSimulator"], "DTPlatformName":"iphonesimulator",
            "UIDeviceFamily": [1,2], "UILaunchScreen": {},
        }
        (app/"Info.plist").write_bytes(plistlib.dumps(info))
        cmd(["xcodebuild","-version"])
        sdk = cmd(["xcrun","--sdk","iphonesimulator","--show-sdk-path"]).stdout.strip()
        arch = platform.machine()
        if arch not in ("arm64","x86_64"):
            raise RuntimeError("Unexpected simulator host architecture")
        cmd(["xcrun","--sdk","iphonesimulator","clang","-target",f"{arch}-apple-ios15.0-simulator",
            "-isysroot",sdk,"-fobjc-arc","-framework","UIKit","-framework","Foundation",
            str(SRC),"-o",str(app/"Witness")], timeout=120)
        cmd(["codesign","--force","--sign","-",str(app)])
        cmd(["codesign","--verify","--strict",str(app)])
        receipt["controls"]["native_app_built"] = {"binary_sha256":hashlib.sha256((app/"Witness").read_bytes()).hexdigest(),"architecture":arch}
        devices = json.loads(sim("list","devices","available","-j",retain=False,timeout=180).stdout)["devices"]
        candidates = []
        for runtime, entries in devices.items():
            if ".iOS-" not in runtime: continue
            for d in entries:
                if d.get("isAvailable") and d.get("name","").startswith("iPhone") and d.get("deviceTypeIdentifier"):
                    candidates.append((tuple(map(int, re.findall(r"\d+", runtime.rsplit(".iOS-",1)[1]))),runtime,d["deviceTypeIdentifier"]))
        if not candidates:
            raise RuntimeError("No compatible available iPhone simulator configuration")
        _, runtime, dtype = sorted(candidates, reverse=True)[0]
        receipt["host"].update(ios_runtime=runtime,device_type=dtype)
        device = sim("create","Cedar-Synthetic-E2",dtype,runtime,timeout=120).stdout.strip()
        if not re.fullmatch(r"[0-9A-Fa-f-]{36}",device):
            raise RuntimeError("Invalid simulator identity")
        sim("boot",device,timeout=90)
        sim("bootstatus",device,"-b",timeout=240)
        state = json.loads(sim("list","devices","-j",retain=False).stdout)["devices"]
        if not any(d.get("udid")==device and d.get("state")=="Booted" for ds in state.values() for d in ds):
            raise RuntimeError("Simulator boot state not witnessed")
        receipt["controls"]["booted"] = True
        sim("install",device,str(app),timeout=120)
        installed = True
        receipt["controls"]["installed"] = True
        first = launch()
        base = Path(sim("get_app_container",device,BUNDLE,"data").stdout.strip())
        file = base/"Documents"/"state.json"
        wait_state(file,b'{"schema":1,"counter":1,"mission":"synthetic"}\n',"first")
        screenshot = sim("io",device,"screenshot",str(OUT/"first.png"),check=False,timeout=45)
        receipt["controls"]["first_screenshot"] = screenshot.returncode==0
        sim("terminate",device,BUNDLE)
        receipt["controls"]["terminated"] = True
        second = launch()
        if first==second:
            raise RuntimeError("Second activation did not have distinct process identity")
        if Path(sim("get_app_container",device,BUNDLE,"data").stdout.strip())!=base:
            raise RuntimeError("App sandbox changed between activations")
        wait_state(file,b'{"schema":1,"counter":2,"mission":"synthetic"}\n',"second")
        receipt["controls"]["relaunch"] = {"different_pid":True,"same_sandbox":True}
        screenshot = sim("io",device,"screenshot",str(OUT/"second.png"),check=False,timeout=45)
        receipt["controls"]["second_screenshot"] = screenshot.returncode==0
        sim("terminate",device,BUNDLE)
except Exception as e:
    receipt["errors"].append(type(e).__name__+": "+str(e))
finally:
    if device and re.fullmatch(r"[0-9A-Fa-f-]{36}",device):
        if installed:
            try:
                result = sim("uninstall",device,BUNDLE,check=False)
                missing = sim("get_app_container",device,BUNDLE,"data",check=False)
                receipt["cleanup"]["uninstall"] = result.returncode==0 and missing.returncode!=0
            except Exception as e: receipt["errors"].append("uninstall: "+str(e))
        try:
            s = sim("shutdown",device,check=False,timeout=90)
            receipt["cleanup"]["shutdown_exit"] = s.returncode
            d = sim("delete",device,check=False,timeout=90)
            state = json.loads(sim("list","devices","-j",retain=False).stdout)["devices"]
            receipt["cleanup"]["delete_verified"] = d.returncode==0 and not any(x.get("udid")==device for v in state.values() for x in v)
        except Exception as e: receipt["errors"].append("delete: "+str(e))
    required = ("native_app_built","booted","installed","first","terminated","second","relaunch")
    receipt["status"] = "PASS" if (not receipt["errors"] and all(receipt["controls"].get(x) for x in required)
        and receipt["cleanup"].get("uninstall") and receipt["cleanup"].get("delete_verified")) else "FAIL"
    save()
    print(json.dumps({k:v for k,v in receipt.items() if k != "commands"}, indent=2))
    sys.exit(0 if receipt["status"]=="PASS" else 1)
