#!/usr/bin/env python3
"""One-shot setup. Meant to be run by an agent, not typed by a person.

    python3 setup.py                    # 只体检，不写任何东西
    python3 setup.py --apply             # 写配置 + 建推荐墙
    python3 setup.py --apply --install-downloader   # 顺带 brew 装一个下载器
    python3 setup.py --apply --test-ai    # 顺便验证那个 CLI 真的能回话

三件事，每件都能单独跳过：
  downloader  找一个下载器；一个都没有就（经同意）装 qBittorrent
  ai          找一个本机 agent CLI，写进 ai.cmd
  catalog     搜一批 macOS 原生软件，把推荐墙填上
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai       # noqa: E402
import detect   # noqa: E402
import providers  # noqa: E402

# 能非交互回一句话的 CLI：(命令名, 模板, 说明)
AGENT_CLIS = [
    ("claude", "{bin} -p {prompt}", "Claude Code"),
    ("codex", "{bin} exec {prompt}", "Codex CLI"),
    ("gemini", "{bin} -p {prompt}", "Gemini CLI"),
    ("opencode", "{bin} run {prompt}", "opencode"),
    ("cursor-agent", "{bin} -p {prompt}", "Cursor agent"),
    ("hermes", "", "hermes（内置支持）"),
]

EXTRA_BIN = [
    os.path.expanduser("~/.local/bin"),
    os.path.expanduser("~/.npm-global/bin"),
    os.path.expanduser("~/.bun/bin"),
    os.path.expanduser("~/.cargo/bin"),
    "/opt/homebrew/bin",
    "/usr/local/bin",
]
BREW = ["/opt/homebrew/bin/brew", "/usr/local/bin/brew"]


def _say(msg):
    print(msg, flush=True)


def _which(name):
    p = shutil.which(name)
    if p:
        return p
    for d in EXTRA_BIN:
        c = os.path.join(d, name)
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def _brew():
    for b in BREW:
        if os.path.isfile(b):
            return b
    return shutil.which("brew")


def step_downloader(apply, install):
    dl = providers.downloaders()
    if dl:
        _say("下载器：找到 %s（%s）" % (dl[0]["name"], dl[0]["id"]))
        return True
    _say("下载器：一个都没有")
    b = _brew()
    if not install:
        if b:
            _say("        授权的话可以装：%s install --cask qbittorrent" % b)
        else:
            _say("        这台机器没有 Homebrew，只能手动装一个（qBittorrent / Transmission 都行）")
        return False
    if not b:
        _say("        没有 Homebrew，装不了，跳过")
        return False
    _say("        正在装 qBittorrent……（可能要几十秒）")
    try:
        p = subprocess.run([b, "install", "--cask", "qbittorrent"],
                           capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.SubprocessError) as e:
        _say("        装失败了：%s" % e)
        return False
    if p.returncode != 0:
        tail = ((p.stderr or "") + (p.stdout or "")).strip().splitlines()[-3:]
        _say("        装失败了：" + " / ".join(tail))
        return False
    dl = providers.downloaders()
    if dl:
        _say("        装好了：%s" % dl[0]["name"])
        return True
    _say("        装完但没探到（mdfind 有时会慢一拍，重启页面再看）")
    return False


def step_ai(apply, cfg, test=False):
    cur = (cfg["ai"].get("cmd") or "").strip()
    if cur:
        _say("AI：已经指向 %s" % cur.split()[0])
        return True
    found = None
    for name, tmpl, pretty in AGENT_CLIS:
        p = _which(name)
        if not p:
            continue
        if not tmpl:
            _say("AI：找到 %s（内置支持，用默认调用）" % pretty)
            found = ("", pretty, p)
        else:
            _say("AI：找到 %s → %s" % (pretty, p))
            found = (tmpl.format(bin=p, prompt="{prompt}"), pretty, p)
        break
    if not found:
        _say("AI：本机没有能非交互运行的 agent CLI（claude / codex / gemini / opencode 都没有）")
        _say("     那就先关着：搜索按原词走，安装按固定套路。想开就在设置页填个 key")
        return False

    cmd, pretty, path = found
    if test and path:
        try:
            p = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=20)
            ver = ((p.stdout or "") + (p.stderr or "")).strip().splitlines()
            _say("     版本：%s" % (ver[0][:60] if ver else "未知"))
        except (OSError, subprocess.SubprocessError):
            pass
    if not apply:
        _say("     （--apply 时会把它写进 ai.cmd）")
        return True
    cfg["ai"]["mode"] = "agent"
    cfg["ai"]["cmd"] = cmd
    _say("     已写入 ai.cmd")
    return True


def step_catalog(apply, cfg, max_per_cat=4):
    if not apply:
        _say("推荐墙：--apply 时会去搜一批 macOS 原生软件（约 2–4 分钟）")
        return
    _say("推荐墙：开始搜 %d 个 App……" % (max_per_cat * 6))
    import catalog
    fast = {"ai": {"mode": "none"}}  # 首轮不逐条问模型，按做种数取，快
    total = catalog.build(max_per_cat=max_per_cat, cfg=fast)
    if total:
        _say("推荐墙：装好了 %d 个" % total)
    else:
        _say("推荐墙：一条都没搜到。八成是这台机器连不上那几个直连源，"
             "或者还没有索引器插件（设置页可以指定引擎目录）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真的写配置")
    ap.add_argument("--install-downloader", action="store_true", help="经同意后装 qBittorrent")
    ap.add_argument("--test-ai", action="store_true")
    ap.add_argument("--no-catalog", action="store_true")
    ap.add_argument("--max", type=int, default=4, dest="max_per_cat")
    ap.add_argument("--install-app", action="store_true",
                    help="打成 /Applications/magnet.ai.app（双击就开，不弹终端）")
    a = ap.parse_args()

    _say("== 这台机器 ==")
    m = detect.save()
    import platforms
    _say("   " + platforms.machine_line(m))
    _say("   已写入 %s" % detect.PATH)

    cfg = ai.load_cfg()
    _say("== 下载器 / AI / 推荐墙 ==")
    step_downloader(a.apply, a.install_downloader)
    step_ai(a.apply, cfg, a.test_ai)

    if a.apply:
        ai.save_cfg(cfg)
        _say("   设置已写入 %s" % ai.CFG)
    if not a.no_catalog:
        step_catalog(a.apply, cfg, a.max_per_cat)

    if a.install_app:
        _say("== 装成 app ==")
        import app as appmod
        path = appmod.build()
        _say("   %s" % path)

    _say("")
    if a.apply:
        _say("好了。下一步：./radar   （或者双击 start.command）")
    else:
        _say("这只是体检，什么都没改。确认之后跑：python3 setup.py --apply")


if __name__ == "__main__":
    main()