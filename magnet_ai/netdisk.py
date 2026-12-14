"""Netdisk leg: 多网盘公开分享搜索。

两路并发，任一命中就行：
  1. PanSou docker（http://127.0.0.1:8085/api/search）——聚合 111 个频道和 TG 频道，
     是主力源；支持 quark / baidu / aliyun / 115 / weiyun / xunlei / lanzou 等 10+ 网盘，
     默认全开，可以用 sources.netdisk.clouds 配置裁剪。容器起不来就跳过。
  2. 本地 OpenListCinema 库（~/OpenListCinema/library.json）——自己攒的 4K 影院，
     先查它，命中的结果和 PanSou 一起返回。

结果 schema 和 torrent rows 完全对齐（加 url/cloud 字段），前端和 judge
都不用单独处理：
    {ih, name, url, password, size, seeds, leech, magnet, engine, date,
     cloud, verdict="disk", note, images, source, ...}
seeds 重新定义为可信度分：80=正片可用 / 60=普通 / 20=非正片（OST/花絮），
judge_disk prompt 明确说明不能和 BT seeds 直接比。
"""
import concurrent.futures as cf
import json
import os
import re
import time
import urllib.parse
import urllib.request

# ------------------------------------------------------------------ 配置 ------------------------------------------------------------------

# PanSou 已知支持的所有网盘类型（可按需裁剪，GitHub 版默认全开）
ALL_CLOUDS = [
    "quark",        # 夸克
    "baidu",        # 百度
    "aliyun",       # 阿里
    "115",          # 115
    "weiyun",       # 腾讯微云
    "xunlei",       # 迅雷
    "lanzou",       # 蓝奏云
    "uc",           # UC
    "ctpano",       # 天翼
    "jianguoyun",   # 坚果云
    "migu",         # 移动咪咕
    "yundian",      # 联通沃云
    "xiaomi",       # 小米云
    "thunder",      # 迅雷云盘
]
# cloud → 中文名（前端标签/engine 字段用）
CLOUD_CN = {
    "quark": "夸克", "baidu": "百度", "aliyun": "阿里", "115": "115",
    "weiyun": "微云", "xunlei": "迅雷", "lanzou": "蓝奏", "uc": "UC",
    "ctpano": "天翼", "jianguoyun": "坚果", "migu": "咪咕",
    "yundian": "沃云", "xiaomi": "小米", "thunder": "迅雷云",
}
# cloud → URL 域名正则（用来从分享链接提取 ih / 做快速识别）
_CLOUD_URL_RES = {
    "quark":  re.compile(r"pan\.quark\.cn"),
    "baidu":  re.compile(r"(?:pan|disk)\.baidu\.com|yun\.baidu\.com"),
    "aliyun": re.compile(r"(?:alipan|pan)\.com|drive\.alipan\.com"),
    "115":    re.compile(r"(?:115|115cdn)\.com"),
    "weiyun": re.compile(r"pan\.weiyun\.com"),
    "xunlei": re.compile(r"pan\.xunlei\.com"),
    "lanzou": re.compile(r"lanzou[A-Za-z]*\.com"),
    "uc":     re.compile(r"pan\.uc\.cn"),
    "ctpano": re.compile(r"pan\.ctyun\.cn"),
    "jianguoyun": re.compile(r"pan\.jianguoyun\.com"),
    "migu":   re.compile(r"pan\.migucloud\.com"),
    "yundian": re.compile(r"pan\.woyun\.com"),
    "xiaomi": re.compile(r"pan\.mi\.com"),
    "thunder": re.compile(r"pan\.thunder\.com"),
}

LIB = os.path.expanduser("~/OpenListCinema/library.json")
PANSOU_URL = "http://127.0.0.1:8085"
PANSOU_TIMEOUT = 22
CACHE = {"mtime": 0.0, "items": []}


def enabled_clouds(cfg=None):
    """从 config 取允许的网盘类型，默认全开。

    config 示例: {"sources": {"netdisk": {"clouds": ["quark","baidu","aliyun"]}}}
    """
    clouds = (((cfg or {}).get("sources") or {}).get("netdisk") or {}).get("clouds")
    if clouds:
        # 用户配置了 → 只保留 PanSou 能识别的类型
        return [c for c in clouds if c in ALL_CLOUDS]
    return list(ALL_CLOUDS)


# ------------------------------------------------------------------ 本地库 ------------------------------------------------------------------

def items():
    try:
        m = os.path.getmtime(LIB)
    except OSError:
        return []
    if m != CACHE["mtime"]:
        try:
            with open(LIB, encoding="utf-8") as f:
                CACHE["items"] = json.load(f).get("items") or []
            CACHE["mtime"] = m
        except (OSError, ValueError):
            return CACHE["items"]
    return CACHE["items"]


def _norm(s):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (s or "").lower())


def _local_rows(queries):
    """本地 OpenListCinema 库只有夸克源（自己攒的），保留 cloud=quark 即可。"""
    its = items()
    if not its:
        return []
    hits = []
    for q in queries:
        nq = _norm(q)
        if len(nq) < 3:
            continue
        for it in its:
            hay = " ".join([it.get("title") or "", it.get("original_title") or "",
                            it.get("raw_title") or ""] +
                           [f.get("name") or "" for f in it.get("files") or []])
            if nq in _norm(hay):
                hits.append(it)
    seen = {}
    for it in hits:
        seen.setdefault(_norm(it.get("title") or ""), it)
    rows = []
    for it in list(seen.values()):
        title = it.get("title") or it.get("raw_title") or ""
        ih = "local-" + re.sub(r"[^a-z0-9]", "", _norm(title))[:32] or "local"
        files = it.get("files") or []
        path = (files[0].get("path") if files else "") or ""
        rows.append({
            "ih": ih,
            "name": title,
            "url": "", "password": "",
            "size": it.get("total") or 0,
            "seeds": 80, "leech": 0,
            "magnet": "",
            "engine": CLOUD_CN.get("quark", "夸克") + "库",
            "date": "",
            "cloud": "quark", "verdict": "disk",
            "year": it.get("year"),
            "tags": (it.get("tags") or [])[:4],
            "rating": it.get("rating"),
            "note": path[:80],
            "images": [],
            "source": "local",
        })
    return rows


# ------------------------------------------------------------------ PanSou ------------------------------------------------------------------

def _pansou_alive():
    """容器活着就返回 True；起不来就别浪费时间查。"""
    try:
        with urllib.request.urlopen(PANSOU_URL + "/api/health", timeout=3) as r:
            return r.status == 200
    except (OSError, urllib.error.URLError, ValueError):
        return False


def _classify_seeds(name):
    """从标题判断可信度分：80=正片 / 60=普通 / 20=非正片（OST/花絮/壁纸）。"""
    n = name.lower()
    if any(k in n for k in ["season", "全集", "全集", "全x集", "全季", "complete",
                            "season 1", "season 2", "s01", "s02", "s03", "s04"]):
        return 80
    if any(k in n for k in ["soundtrack", "ost", "原声带", "花絮", "bts", "壁纸",
                            "wallpaper", "flac", "mp3", "m4a"]):
        return 20
    return 60


def _guess_cloud(url):
    """从分享链接识别网盘类型，识别不出来返回 'unknown'。"""
    if not url:
        return "unknown"
    for cloud, rx in _CLOUD_URL_RES.items():
        if rx.search(url):
            return cloud
    return "unknown"


def _pansou_search(q, clouds, limit=30):
    try:
        ct = ",".join(clouds)
        url = ("%s/api/search?kw=%s&cloud_types=%s&limit=%d"
               % (PANSOU_URL, urllib.parse.quote(q), urllib.parse.quote(ct), limit))
        with urllib.request.urlopen(url, timeout=PANSOU_TIMEOUT) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
    except (OSError, urllib.error.URLError, ValueError):
        return []
    if data.get("code") != 0:
        return []
    merged = (data.get("data") or {}).get("merged_by_type") or {}
    rows = []
    # merged_by_type 的 key 就是 cloud 类型（quark / baidu / aliyun ...）
    for cloud_key, items in merged.items():
        if clouds and cloud_key not in clouds:
            continue
        cloud = cloud_key if cloud_key in ALL_CLOUDS else _guess_cloud((items or [{}])[0].get("url", ""))
        cn = CLOUD_CN.get(cloud, cloud)
        for it in items:
            u = it.get("url") or ""
            ih_src = u or it.get("note") or it.get("password") or it.get("source") or ""
            ih = str(hash(ih_src))[:16] if ih_src else (cloud + "-unknown")
            name = (it.get("note") or u)[:120]
            rows.append({
                "ih": ih,
                "name": name,
                "url": u,
                "password": it.get("password") or "",
                "size": 0,
                "seeds": _classify_seeds(name),
                "leech": 0,
                "magnet": "",
                "engine": cn,
                "date": it.get("datetime") or "",
                "cloud": cloud, "verdict": "disk",
                "note": (it.get("note") or "")[:120],
                "images": it.get("images") or [],
                "source": it.get("source") or "",
            })
    return rows


# ------------------------------------------------------------------ 汇总 ------------------------------------------------------------------

def _dedup(rows):
    """按 (cloud, url) 去重（同一条分享会被多个插件爬回来）。"""
    seen, out = {}, []
    for r in rows:
        key = (r.get("cloud"), r.get("url"), r.get("name", "")[:40])
        if key not in seen:
            seen[key] = True
            out.append(r)
    return out


def _filter_queries(qs):
    """过滤 agent plan 里的垃圾 query：纯年份、太长句。

    注意中文短词（如"亢奋"2字、"庆余年"3字）全是有效搜索词，
    只过滤纯英文/数字的短 query。
    """
    out = []
    for q in qs:
        q = q.strip()
        if not q:
            continue
        if re.match(r"^\d{4}$", q):
            continue                       # 纯年份（agent 常把首播年份当独立 query）
        if len(q) > 25:
            continue                       # 太长句（agent 的 want 描述）
        if len(q) < 3 and not re.search(r"[\u4e00-\u9fff]", q):
            continue                       # 英文/数字 <3 字跳过
        out.append(q)
    return out


def _title_match(title, queries):
    """标题里至少包含任意一个有效 query 的核心 token，否则大概率是噪音。"""
    if not title:
        return False
    nt = _norm(title)
    if not nt:
        return False
    for q in queries:
        nq = _norm(q)
        if len(nq) < 2:
            continue
        if " " in nq:
            tokens = nq.split()
            if any(t in nt for t in tokens if len(t) >= 2):
                return True
        elif nq in nt:
            return True
    return False


def search(queries, limit=30, cfg=None):
    """两路并发查所有网盘，合并去重后返回最多 limit 条。

    返回 schema 完全对齐 torrent rows（多 url/password/cloud/verdict="disk"），
    server.py 的 judge 管线和前端都能直接用。
    clouds 参数可以裁剪启用哪些网盘类型，默认全开。
    """
    raw = [q.strip() for q in (queries or []) if q and q.strip()]
    qs = _filter_queries(raw)
    if not qs:
        return []

    clouds = enabled_clouds(cfg)
    pansou_ok = _pansou_alive()

    with cf.ThreadPoolExecutor(max_workers=2) as ex:
        fut_local = ex.submit(_local_rows, qs)
        fut_pan = ex.submit(
            lambda: [r for sub in (_pansou_search(q, clouds, limit=10) for q in qs) for r in sub]
            if pansou_ok else [])
        local = fut_local.result()
        pan_rows = fut_pan.result()

    pan_rows = [r for r in pan_rows if _title_match(r.get("name", ""), qs)]

    out = _dedup(pan_rows + local)
    out.sort(key=lambda r: (-r.get("seeds", 0), r.get("cloud", "")))
    return out[:limit]
