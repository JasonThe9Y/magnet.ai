"""Netdisk leg: 夸克网盘公开分享搜索。

两路并发，任一命中就行：
  1. PanSou docker（http://127.0.0.1:8085/api/search）——聚合 40+ 插件和 TG 频道，
     是主力源；容器起不来就跳过。
  2. 本地 OpenListCinema 库（~/OpenListCinema/library.json）——自己攒的 4K 影院，
     先查它，命中的结果和 PanSou 一起返回。

结果 schema 和 torrent rows 完全对齐（加 url/cloud 字段），前端和 judge
都不用单独处理：
    {ih, name, url, password, size, seeds, leech, magnet, engine, date,
     note, cloud: "quark", verdict: "quark", ...}
"""
import concurrent.futures as cf
import json
import os
import re
import time
import urllib.parse
import urllib.request

LIB = os.path.expanduser("~/OpenListCinema/library.json")
PANSOU_URL = "http://127.0.0.1:8085"
PANSOU_TIMEOUT = 22
CACHE = {"mtime": 0.0, "items": []}
_URL_RE = re.compile(r"pan\.quark\.cn/s/([a-f0-9]+)")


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
    """Match titles / original_title / filenames against any query."""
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
            "seeds": 50, "leech": 0,
            "magnet": "",
            "engine": "夸克库",
            "date": "",
            "cloud": "quark", "verdict": "quark",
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


def _pansou_search(q, limit=20):
    try:
        url = ("%s/api/search?kw=%s&cloud_types=quark&limit=%d"
               % (PANSOU_URL, urllib.parse.quote(q), limit))
        with urllib.request.urlopen(url, timeout=PANSOU_TIMEOUT) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
    except (OSError, urllib.error.URLError, ValueError):
        return []
    if data.get("code") != 0:
        return []
    merged = (data.get("data") or {}).get("merged_by_type") or {}
    quark = merged.get("quark") or []
    rows = []
    for it in quark:
        url = it.get("url") or ""
        ih_m = _URL_RE.search(url)
        ih = ih_m.group(1) if ih_m else ("q-" + str(hash(url))[:10])
        name = (it.get("note") or url)[:120]
        # PanSou 给的 datetime 是源平台发布日期，不是爬取日期，
        # 不能用它算"新鲜度"。改用标题判断：
        #   正片（含 Season/全集/S01-Sxx/全x集）→ 种子分 80
        #   非正片（原声带/花絮/壁纸）→ 种子分 20
        n = name.lower()
        if any(k in n for k in ["season", "s0", "s1", "s2", "s3", "s4", "全集", "全"]):
            seeds = 80       # 正片：让 agent 觉得"靠谱、值得考虑"
        elif any(k in n for k in ["soundtrack", "原声带", "ost", "花絮", "壁纸", "flac", "mp3"]):
            seeds = 20       # 非正片：低种子，agent 自动跳过
        else:
            seeds = 60       # 其他：中等
        rows.append({
            "ih": ih,
            "name": (it.get("note") or url)[:120],
            "url": url,
            "password": it.get("password") or "",
            "size": 0,
            "seeds": seeds,
            "leech": 0,
            "magnet": "",
            "engine": "夸克",
            "date": it.get("datetime") or "",
            "cloud": "quark", "verdict": "quark",
            "note": (it.get("note") or "")[:120],
            "images": it.get("images") or [],
            "source": it.get("source") or "",
        })
    return rows


# ------------------------------------------------------------------ 汇总 ------------------------------------------------------------------

def _dedup(rows):
    """按夸克分享 ID 去重（同一条分享会被多个插件爬回来）。"""
    seen, out = {}, []
    for r in rows:
        k = r.get("ih") or r.get("url") or r.get("name")
        if k and k not in seen:
            seen[k] = r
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
        # 纯年份：agent 常把作品首播年份当成独立 query
        if re.match(r"^\d{4}$", q):
            continue
        # 太长句：agent 的 want 描述不是搜索词
        if len(q) > 25:
            continue
        # 短 query：如果含中文就放行（中文短词有效），纯英文/数字 <3 字跳过
        if len(q) < 3:
            if not re.search(r"[\u4e00-\u9fff]", q):
                continue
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
        # 英文按空格切 token，中文按整词匹配
        if " " in nq:
            tokens = nq.split()
            if any(t in nt for t in tokens if len(t) >= 2):
                return True
        else:
            if nq in nt:
                return True
    return False


def search(queries, limit=15):
    """两路并发查夸克，合并去重后返回最多 limit 条。

    返回 schema 完全对齐 torrent rows（多 url/password/cloud 字段），
    server.py 的 judge 管线和前端 rcard() 都能直接用。
    """
    raw = [q.strip() for q in (queries or []) if q and q.strip()]
    qs = _filter_queries(raw)
    if not qs:
        return []

    pansou_ok = _pansou_alive()

    with cf.ThreadPoolExecutor(max_workers=2) as ex:
        fut_local = ex.submit(_local_rows, qs)
        fut_pan = ex.submit(
            lambda: [r for sub in (_pansou_search(q, limit=8) for q in qs) for r in sub]
            if pansou_ok else [])
        local = fut_local.result()
        pan_rows = fut_pan.result()

    # 结果级过滤：标题和有效 query 至少沾边，否则是 PanSou 的噪音
    pan_rows = [r for r in pan_rows if _title_match(r.get("name", ""), qs)]

    out = _dedup(pan_rows + local)
    out.sort(key=lambda r: -r.get("seeds", 0))
    return out[:limit]
