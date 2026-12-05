#!/usr/bin/env python3
"""Build the download-station catalogue: AI-picked release per title, grouped by category.

For each title: search BT -> annotate with hard rules -> ask the AI to pick the best release
-> keep the AI's top pick (falling back to max-seed). Writes ~/Radar/catalog.json.
"""
import concurrent.futures
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai      # noqa: E402
import rules   # noqa: E402
import search  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "catalog.json")

CATALOG = {
    "建筑": [
        ("AutoCAD 2026", "autocad 2026"),
        ("Revit 2026", "revit 2026"),
        ("SketchUp 2026", "sketchup 2026"),
        ("Rhino 8", "rhino 8"),
        ("ArchiCAD", "archicad"),
        ("Vectorworks", "vectorworks"),
        ("Twinmotion", "twinmotion"),
        ("Lumion", "lumion"),
        ("Enscape", "enscape"),
        ("3ds Max", "3ds max"),
        ("V-Ray", "v-ray"),
    ],
    "创意": [
        ("Photoshop 2026", "adobe photoshop 2026"),
        ("Illustrator 2026", "adobe illustrator 2026"),
        ("Premiere Pro 2026", "adobe premiere pro 2026"),
        ("After Effects 2026", "adobe after effects 2026"),
        ("Lightroom Classic", "adobe lightroom classic"),
        ("DaVinci Resolve Studio", "davinci resolve studio"),
        ("Final Cut Pro", "final cut pro"),
        ("Logic Pro", "logic pro"),
        ("Cinema 4D", "cinema 4d"),
        ("Affinity Photo", "affinity photo"),
        ("Capture One", "capture one"),
    ],
    "开发": [
        ("IntelliJ IDEA", "intellij idea"),
        ("PyCharm", "pycharm professional"),
        ("WebStorm", "webstorm"),
        ("Navicat Premium", "navicat premium"),
        ("Postman", "postman"),
        ("Sublime Text", "sublime text"),
        ("JetBrains 全家桶", "jetbrains all products"),
    ],
    "系统": [
        ("Windows 11", "windows 11 iso"),
        ("Parallels Desktop", "parallels desktop"),
        ("VMware Fusion", "vmware fusion"),
        ("CleanMyMac", "cleanmymac"),
        ("Little Snitch", "little snitch"),
        ("iStat Menus", "istat menus"),
        ("Alfred", "alfred powerpack"),
        ("Downie", "downie"),
        ("Keka", "keka"),
    ],
    "办公": [
        ("Office 2024", "microsoft office 2024"),
        ("Office 2021", "microsoft office 2021"),
        ("Acrobat Pro", "adobe acrobat pro"),
        ("PDF Expert", "pdf expert"),
        ("WPS Office", "wps office"),
    ],
    "音频": [
        ("Ableton Live", "ableton live"),
        ("FL Studio", "fl studio"),
        ("Komplete", "native instruments komplete"),
        ("Serum", "xfer serum"),
    ],
    "游戏": [
        ("赛博朋克 2077", "cyberpunk 2077"),
        ("艾尔登法环", "elden ring"),
        ("博德之门 3", "baldurs gate 3"),
        ("黑神话 悟空", "black myth wukong"),
        ("荒野大镖客 2", "red dead redemption 2"),
        ("巫师 3", "witcher 3"),
        ("GTA V", "grand theft auto v"),
        ("只狼", "sekiro"),
        ("霍格沃茨之遗", "hogwarts legacy"),
        ("极限竞速 地平线 5", "forza horizon 5"),
    ],
    "插件": [
        ("Nik Collection", "nik collection"),
        ("Topaz Photo AI", "topaz photo ai"),
        ("Luminar Neo", "luminar neo"),
        ("Neat Video", "neat video"),
        ("Element 3D", "element 3d"),
        ("Trapcode Suite", "trapcode suite"),
    ],
}


CAT_OF = {"建筑": "software", "创意": "software", "开发": "software", "系统": "software",
          "办公": "software", "音频": "software", "游戏": "games", "插件": "software"}

# releases we must not feature, even when they have the most seeds
BAN = {
    "GTA V": r"enhanced",          # Enhanced needs D3DMetal 4 + M4 Pro class; Legacy runs here
}


def pick_one(label, q, cat_hint, cfg):
    try:
        rows = search.search([q], cat_hint, limit=24)
    except Exception:
        rows = []
    ban = BAN.get(label)
    if ban:
        rows = [r for r in rows if not re.search(ban, r["name"], re.I)]
    rows = [r for r in rows if (r.get("size") or 0) > 100 * 1024 * 1024]
    if not rows:
        return None
    rules.annotate(rows)
    rows.sort(key=lambda r: -r["seeds"])
    cand = [r for r in rows if r.get("verdict") != "no"][:6] or rows[:6]
    best = None
    try:
        out = ai.judge("要 %s 这个软件/游戏最好的一份" % label, cand, cfg)
        picks = out.get("picks") or []
        order = {p["ih"]: i for i, p in enumerate(picks)}
        for p in picks:
            if p.get("v") == "no":
                continue
            for r in cand:
                if r["ih"] == p["ih"]:
                    r["ai_reason"] = p.get("r") or ""
                    best = r
                    break
            if best:
                break
    except Exception:
        pass
    if best is None:
        best = cand[0]
    return {
        "label": label, "q": q, "name": best["name"], "size": best["size"],
        "seeds": best["seeds"], "leech": best["leech"], "engine": best.get("engine") or "",
        "magnet": best["magnet"], "desc": best.get("desc") or "",
        "verdict": best.get("verdict"), "ai": best.get("ai_reason") or "",
        "tags": [t[0] for t in (best.get("tags") or [])][:3],
    }


def main():
    cfg = ai.load_cfg()
    jobs = [(cat, label, q) for cat, items in CATALOG.items() for label, q in items]
    print("titles:", len(jobs), flush=True)
    result = {c: [] for c in CATALOG}
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        futs = {ex.submit(pick_one, label, q, CAT_OF.get(cat, "software"), cfg): (cat, label)
                for cat, label, q in jobs}
        for f in concurrent.futures.as_completed(futs):
            cat, label = futs[f]
            try:
                r = f.result()
            except Exception as e:
                r = None
                print("  !", label, e, flush=True)
            if r:
                result[cat].append(r)
            done += 1
            print("  %d/%d %s %s" % (done, len(jobs), label, "ok" if r else "miss"), flush=True)
    for c in result:
        result[c].sort(key=lambda r: -r["seeds"])
    payload = {"built": time.strftime("%Y-%m-%d %H:%M"), "cats": result}
    # attach "can this Mac run it" + icons before saving
    try:
        import platforms
        icons = {}
        try:
            with open(os.path.join(os.path.dirname(OUT), "icons.json"), encoding="utf-8") as f:
                icons = json.load(f)
        except (OSError, ValueError):
            pass
        for c, items in payload["cats"].items():
            keep = []
            for it in items:
                plat, run, why = platforms.verdict(it["label"], c)
                it.update(plat=plat, run=run, why=why, badge=platforms.BADGE[run],
                          icon=(icons.get(it["label"]) or {}).get("src", ""))
                if run != "no":
                    keep.append(it)
            payload["cats"][c] = keep
    except Exception as e:
        print("postprocess skipped:", e, flush=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    total = sum(len(v) for v in result.values())
    print("saved", OUT, total, "items across", len(result), "cats", flush=True)


if __name__ == "__main__":
    main()
