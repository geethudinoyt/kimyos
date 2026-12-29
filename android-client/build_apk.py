"""Build Kimyos.apk with the installed Android SDK (no Gradle required).

Uses aapt2 + javac + d8 + zipalign + apksigner from:
  C:\\Users\\<user>\\AppData\\Local\\Android\\Sdk
"""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SDK = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME") or os.path.join(
    os.path.expanduser("~"), "AppData", "Local", "Android", "Sdk"
)
BUILD_TOOLS = os.path.join(SDK, "build-tools", "34.0.0")
PLATFORM = os.path.join(SDK, "platforms", "android-34", "android.jar")
AAPT2 = os.path.join(BUILD_TOOLS, "aapt2.exe")
D8 = os.path.join(SDK, "cmdline-tools", "latest", "bin", "d8.bat")
if not os.path.exists(D8):
    D8 = os.path.join(BUILD_TOOLS, "d8.bat")
ZIPALIGN = os.path.join(BUILD_TOOLS, "zipalign.exe")
APKSIGNER = os.path.join(BUILD_TOOLS, "apksigner.bat")
KEYTOOL = os.path.join(os.environ.get("JAVA_HOME", r"C:\Program Files\Eclipse Adoptium\jdk-21.0.13.10002-hotspot"), "bin", "keytool.exe")
if not os.path.exists(KEYTOOL):
    KEYTOOL = shutil.which("keytool") or "keytool"
JAVAC = shutil.which("javac") or "javac"

BUILD = os.path.join(HERE, "build")
DIST = os.path.join(ROOT, "dist")
APK_OUT = os.path.join(DIST, "Kimyos.apk")
ZXING_JAR = os.path.join(HERE, "libs", "core-3.5.3.jar")
KEYSTORE = os.path.join(HERE, "keystore", "bedcontrol.keystore")


def run(cmd, cwd=HERE, label=None):
    printable = " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd)
    print(f"\n>>> {label or printable}")
    p = subprocess.run(cmd, cwd=cwd)
    if p.returncode != 0:
        raise SystemExit(f"Command failed ({p.returncode}): {printable}")


def main():
    for path in (AAPT2, D8, ZIPALIGN, APKSIGNER, PLATFORM):
        if not os.path.exists(path):
            raise SystemExit(f"Missing required build tool: {path}")

    os.makedirs(BUILD, exist_ok=True)
    os.makedirs(DIST, exist_ok=True)
    os.makedirs(os.path.dirname(KEYSTORE), exist_ok=True)

    # clean generated dirs (keep keystore)
    for name in ("gen", "classes", "dex", "res.zip", "unsigned.apk", "unaligned.apk", "aligned.apk"):
        p = os.path.join(BUILD, name)
        if os.path.isdir(p):
            shutil.rmtree(p)
        elif os.path.exists(p):
            os.remove(p)

    # 1. keystore (stable key so future builds install as updates)
    if not os.path.exists(KEYSTORE):
        run([
            KEYTOOL, "-genkeypair", "-v", "-keystore", KEYSTORE,
            "-storepass", "bedcontrol", "-keypass", "bedcontrol",
            "-alias", "bedcontrol", "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
            "-dname", "CN=BedControl, OU=Remote, O=BedControl, L=Local, S=Local, C=IN",
        ], label="keytool generate keystore")

    # 2. compile resources (includes assets dir in link below)
    res_zip = os.path.join(BUILD, "res.zip")
    run([AAPT2, "compile", "--dir", "res", "-o", res_zip])

    # 3. link manifest + resources + assets -> unsigned APK + R.java
    gen = os.path.join(BUILD, "gen")
    unsigned = os.path.join(BUILD, "unsigned.apk")
    run([
        AAPT2, "link", "-o", unsigned,
        "-I", PLATFORM,
        "--manifest", "AndroidManifest.xml",
        "-R", res_zip,
        "-A", "assets",
        "--java", gen,
        "--min-sdk-version", "24", "--target-sdk-version", "34",
        "--version-code", "14", "--version-name", "2.6.1",
        "--auto-add-overlay",
    ])

    # 4. compile Java
    classes = os.path.join(BUILD, "classes")
    os.makedirs(classes, exist_ok=True)
    sources = [os.path.join(gen, "com", "bedcontrol", "remote", "R.java")]
    src_dir = os.path.join(HERE, "src", "com", "bedcontrol", "remote")
    for name in sorted(os.listdir(src_dir)):
        if name.endswith(".java"):
            sources.append(os.path.join(src_dir, name))
    run([
        JAVAC, "-encoding", "UTF-8", "-source", "8", "-target", "8",
        "-bootclasspath", PLATFORM, "-classpath", ZXING_JAR, "-d", classes,
    ] + sources)

    # 5. dex
    dex_dir = os.path.join(BUILD, "dex")
    os.makedirs(dex_dir, exist_ok=True)
    class_files = glob.glob(os.path.join(classes, "com", "bedcontrol", "remote", "*.class"))
    run(["cmd", "/c", D8, "--release", "--min-api", "24", "--lib", PLATFORM, "--output", dex_dir] + class_files + [ZXING_JAR])

    # 6. add classes.dex into the APK zip
    unaligned = os.path.join(BUILD, "unaligned.apk")
    with zipfile.ZipFile(unsigned, "r") as zin, zipfile.ZipFile(unaligned, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            zout.writestr(item, data)
        zout.write(os.path.join(dex_dir, "classes.dex"), "classes.dex")

    # 7. align + sign
    aligned = os.path.join(BUILD, "aligned.apk")
    run([ZIPALIGN, "-f", "-p", "4", unaligned, aligned])
    run([
        "cmd", "/c", APKSIGNER, "sign",
        "--ks", KEYSTORE, "--ks-key-alias", "bedcontrol",
        "--ks-pass", "pass:bedcontrol", "--key-pass", "pass:bedcontrol",
        "--out", APK_OUT, aligned,
    ], label="apksigner sign")
    run(["cmd", "/c", APKSIGNER, "verify", "--verbose", "--print-certs", APK_OUT], label="apksigner verify")
    print(f"\nAPK ready: {APK_OUT} ({os.path.getsize(APK_OUT)} bytes)")


if __name__ == "__main__":
    main()
