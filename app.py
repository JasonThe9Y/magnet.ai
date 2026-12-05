#!/usr/bin/env python3
"""把仓库打成一个真正的 macOS app：/Applications/magnet.ai.app

打进去的是自包含副本，所以装完仓库可以删、可以挪，app 照样能开。
双击不会弹终端窗口，只在后台起服务，然后开浏览器。

    python3 app.py                 # 装到 /Applications（不可写就 ~/Applications）
    python3 app.py --launch        # 装完直接打开
    python3 app.py --uninstall
"""
import argparse
import os
import plistlib
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "magnet.ai"
BUNDLE = NAME + ".app"
VERSION = "0.1.0"
PORT = 8125

# 打进 app 里的东西（不含 setup.py / app.py 自己 / assets）
COPY = ["server.py", "ai.py", "search.py", "sources.py", "rules.py", "install.py",
        "catalog.py", "netdisk.py", "platforms.py", "providers.py", "detect.py",
        "index.html", "SKILL.md", "README.md", "LICENSE"]

LAUNCH = """#!/bin/bash
# magnet.ai 启动器：后台起服务，端口通了就开浏览器，不开终端窗口
APP_DIR="$(cd "$(dirname "$0")/../Resources/app" && pwd)"
HOMEDIR="$HOME"
DATA="$HOMEDIR/.radar"
URL="http://127.0.0.1:%(port)d/"
mkdir -p "$DATA"

alert() {
  /usr/bin/osascript -e "display alert \\"$1\\" message \\"$2\\"" >/dev/null 2>&1
}

# 已经在跑：直接开页面，不重复起
if /usr/bin/curl -s -m 1 -o /dev/null "$URL"; then
  /usr/bin/open "$URL"; exit 0
fi

PY=/usr/bin/python3
[ -x "$PY" ] || PY="$(command -v python3)"
if [ -z "$PY" ]; then
  alert "缺 python3" "先在「终端」里跑一次 xcode-select --install，再打开我。"
  exit 1
fi

cd "$APP_DIR" || { alert "magnet.ai 起不来" "app 内容缺失，重装一次。"; exit 1; }
nohup "$PY" server.py >> "$DATA/server.log" 2>&1 &

i=0
while [ $i -lt 60 ]; do
  if /usr/bin/curl -s -m 1 -o /dev/null "$URL"; then /usr/bin/open "$URL"; exit 0; fi
  i=$((i+1)); /bin/sleep 0.5
done

alert "magnet.ai 没起来" "看 ~/.radar/server.log 里的最后几行。"
exit 1
"""

INFO = {
    "CFBundleName": NAME,
    "CFBundleDisplayName": NAME,
    "CFBundleIdentifier": "local.magnet.ai",
    "CFBundleExecutable": "magnet",
    "CFBundleIconFile": "icon.icns",
    "CFBundlePackageType": "APPL",
    "CFBundleShortVersionString": VERSION,
    "CFBundleVersion": VERSION,
    "LSMinimumSystemVersion": "12.0",
    "LSUIElement": True,          # 不占 Dock，纯后台 + 浏览器
    "NSHighResolutionCapable": True,
}


def _dest(dest=None):
    if dest:
        return dest
    for d in ("/Applications", os.path.expanduser("~/Applications")):
        if os.access(d, os.W_OK):
            return d
    return os.path.expanduser("~/Applications")


def _icon(resources):
    """PNG → icns，靠 macOS 自带的 sips + iconutil。没有就跳过。"""
    src = os.path.join(HERE, "assets", "icon.png")
    sips, iconutil = shutil.which("sips"), shutil.which("iconutil")
    if not (src and sips and iconutil):
        return False
    iconset = os.path.join(resources, "icon.iconset")
    os.makedirs(iconset, exist_ok=True)
    for size in (16, 32, 64, 128, 256, 512, 1024):
        for scale, suffix in ((1, ""), (2, "@2x")):
            px = size * scale
            if px > 1024:
                continue
            out = os.path.join(iconset, "icon_%dx%d%s.png" % (size, size, suffix))
            subprocess.run([sips, "-z", str(px), str(px), src, "--out", out],
                           capture_output=True)
    r = subprocess.run([iconutil, "-c", "icns", iconset,
                        "-o", os.path.join(resources, "icon.icns")], capture_output=True)
    shutil.rmtree(iconset, ignore_errors=True)
    return r.returncode == 0


def build(dest=None):
    root = _dest(dest)
    app = os.path.join(root, BUNDLE)
    if os.path.isdir(app):
        shutil.rmtree(app)
    macos = os.path.join(app, "Contents", "MacOS")
    res = os.path.join(app, "Contents", "Resources")
    inner = os.path.join(res, "app")
    os.makedirs(macos, exist_ok=True)
    os.makedirs(inner, exist_ok=True)

    for f in COPY:
        s = os.path.join(HERE, f)
        if os.path.isfile(s):
            shutil.copy2(s, os.path.join(inner, f))
    if os.path.isdir(os.path.join(HERE, "icons")):
        shutil.copytree(os.path.join(HERE, "icons"), os.path.join(inner, "icons"))

    exe = os.path.join(macos, "magnet")
    with open(exe, "w", encoding="utf-8") as f:
        f.write(LAUNCH % {"port": PORT})
    os.chmod(exe, 0o755)

    with open(os.path.join(app, "Contents", "Info.plist"), "wb") as f:
        plistlib.dump(INFO, f)

    _icon(res)
    os.makedirs(os.path.expanduser("~/.radar"), exist_ok=True)
    return app


def uninstall():
    for d in ("/Applications", os.path.expanduser("~/Applications")):
        p = os.path.join(d, BUNDLE)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
            print("删掉了", p)
            return True
    print("没找到已安装的", BUNDLE)
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest")
    ap.add_argument("--launch", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    a = ap.parse_args()
    if a.uninstall:
        uninstall()
        return
    app = build(a.dest)
    print("装好了：", app)
    if shutil.which("iconutil") is None:
        print("（这台机器不是 macOS，图标没生成，app 结构是完整的）")
    if a.launch:
        subprocess.run(["open", app])


if __name__ == "__main__":
    main()