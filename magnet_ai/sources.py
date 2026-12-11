#!/usr/bin/env python3
"""额外的种子源 —— 直连公开 API/页面，绕开 jackettless 那套插件。

设计决定：
- 每个源配多个镜像域名，运行时自动选第一个能通的；本地网络不通不代表源死了。
- 健康检查跑一次轻量请求（1 秒超时），结果缓存 5 分钟，别每次搜索都重新探测。
- 统一的 _mk() 构造返回格式，每个解析器只管从自己的响应里抠出原始字段。
- SOURCES 和 fetch() 公开接口保持不变，search.py 零改动。

注册的源（15 个）：TPB / CSV / RarBg / 1337x / YTS / EZTV / Nyaa / LimeTorrents
/ SubsPlease / FitGirl / BitSearch / RuTracker / TorLock / Zooqle / Torrends
"""
import json
import re
import time
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/18.0 Safari/605.1.15")
TIMEOUT = 3            # 主请求 3 秒 — 快失败比卡死好
DETAIL_TIMEOUT = 1.5   # 详情页更短，因为多了一层
MAX_DETAILS = 6        # 每个源最多进多少个详情页（重！）
HEALTH_TIMEOUT = 1.0
HEALTH_TTL = 300       # 5 分钟缓存


def _get(url, raw=False, timeout=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout or TIMEOUT) as r:
        data = r.read()
    return data if raw else data.decode("utf-8", "ignore")


def _mk(name, ih, size, seeds, leech, engine):
    ih = (ih or "").upper()
    if not re.fullmatch(r"[0-9A-F]{40}", ih):
        return None
    magnet = (f"magnet:?xt=urn:btih:{ih}&dn={urllib.parse.quote(name)}"
              f"&tr=udp%3A%2F%2Ftracker.opentrackr.org%3A1337%2Fannounce"
              f"&tr=udp%3A%2F%2Fopen.stealth.si%3A80%2Fannounce")
    return {"name": name, "link": magnet, "size": int(size or 0),
            "seeds": int(seeds or 0), "peers": int(leech or 0), "engine": engine}


def _try_mirrors(mirrors, search_url_builder, timeout=None):
    """遍历镜像，第一个能通的就用。返回 (url, body) 或抛异常。"""
    last_err = None
    for mirror in mirrors:
        try:
            url = search_url_builder(mirror)
            body = _get(url, timeout=timeout)
            return mirror, body
        except Exception as e:  # noqa: BLE001
            last_err = e
            continue
    raise last_err or RuntimeError("all mirrors failed")


# ------------------------------------------------------------------- 健康检查缓存
_health_cache = {}


def _check_health(mirrors):
    """对镜像列表做一次 HEAD/轻量 GET，看哪个能通。返回第一个能通的镜像或 None。"""
    import concurrent.futures as cf
    def _ping(m):
        try:
            url = m.rstrip("/") + "/"
            _get(url, timeout=HEALTH_TIMEOUT)
            return m
        except Exception:  # noqa: BLE001
            return None
    with cf.ThreadPoolExecutor(max_workers=min(3, len(mirrors))) as ex:
        results = list(ex.map(_ping, mirrors))
    for r in results:
        if r:
            return r
    return None


def _mirror_for(source_id, mirrors):
    """带缓存的健康检查，返回该源当前可用的镜像或 None。"""
    now = time.time()
    cached = _health_cache.get(source_id)
    if cached and (now - cached["ts"]) < HEALTH_TTL:
        return cached["mirror"]
    m = _check_health(mirrors)
    _health_cache[source_id] = {"mirror": m, "ts": now}
    return m


def _parse_size(s):
    m = re.match(r"([\d.]+)\s*(GB|MB|KB)", s.strip())
    if not m:
        return 0
    v = float(m.group(1))
    u = m.group(2)
    if u == "GB":
        return int(v * 1024 ** 3)
    if u == "MB":
        return int(v * 1024 ** 2)
    return int(v * 1024)


def _fetch_detail_ih(detail_url):
    """进详情页抠 magnet info_hash。超时快，失败直接 None。"""
    try:
        detail = _get(detail_url, timeout=DETAIL_TIMEOUT)
        m = re.search(r"btih:([0-9a-fA-F]{40})", detail)
        return m.group(1) if m else None
    except Exception:  # noqa: BLE001
        return None


# ============================================================================
# 下面是每个源的搜索函数。签名都一样：f(query) -> list[dict]
# 每个函数内部决定自己的镜像、URL 和解析逻辑。
# ============================================================================

# --- TPB (The Pirate Bay) ----------------------------------------------
def tpb(q):
    mirrors = ["https://apibay.org", "https://piratebayproxy.org",
               "https://thepiratebay10.org", "https://thepiratebay.org"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/q.php?q=" + urllib.parse.quote(q) + "&cat=0")
    out = []
    for it in json.loads(body or "[]"):
        r = _mk(it.get("name", ""), it.get("info_hash"), it.get("size"),
                it.get("seeders"), it.get("leechers"), "TPB")
        if r:
            out.append(r)
    return out


# --- torrents-csv (开放数据集) ----------------------------------------
def csv(q):
    mirrors = ["https://torrents-csv.com", "https://torrents-csv.nyan.sh"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/service/search?q=" + urllib.parse.quote(q) + "&size=40")
    data = json.loads(body or "{}")
    out = []
    for it in data.get("torrents", []):
        r = _mk(it.get("name", ""), it.get("infohash"), it.get("size_bytes"),
                it.get("seeders"), it.get("leechers"), "CSV")
        if r:
            out.append(r)
    return out


# --- RarBg -------------------------------------------------------------
def rarbg(q):
    mirrors = ["https://therarbg.to", "https://rarbg.to",
               "https://rarbgprx.org", "https://rarbgproxy.is"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/get-posts/keywords:" + urllib.parse.quote(q) + ":nsfw:no/")
    html = body
    out = []
    ih = r"([0-9a-fA-F]{40})"
    for m in re.finditer(r"<h5><a[^>]*>(?P<name>[^<]+)</a>", html):
        seg = html[m.end():m.end() + 3000]
        h = re.search(r"btih:" + ih, seg)
        s = re.search(r"([\d.]+)\s*(GB|MB)", seg)
        if not h:
            continue
        size = 0
        if s:
            size = float(s.group(1)) * (1024 ** 3 if s.group(2) == "GB" else 1024 ** 2)
        r = _mk(m.group("name").strip(), h.group(1), size, 0, 0, "RarBg")
        if r:
            out.append(r)
    return out


# --- 1337x -------------------------------------------------------------
def thirteen37x(q):
    mirrors = ["https://1337x.la", "https://1337x.to", "https://1337x.st",
               "https://1337xx.to", "https://x1337x.to"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/search/" + urllib.parse.quote(q) + "/1/")
    html = body
    out = []
    rows = re.findall(r"<td class=\"name\">.*?href=\"(/torrent/[^\"]+)\"[^>]*>([^<]+).*?</td>\s*<td class=\"seeds\">(\d+)</td>\s*<td class=\"leeches\">(\d+)</td>\s*<td class=\"size\">([^<]+)</td>", html, re.DOTALL)
    for path, name, seeds, leeches, size_str in rows[:MAX_DETAILS]:
        ih = _fetch_detail_ih(mirror + path)
        if not ih:
            continue
        r = _mk(name.strip(), ih, _parse_size(size_str), seeds, leeches, "1337x")
        if r:
            out.append(r)
    return out[:30]


# --- YTS (YIFY) — JSON API -------------------------------------------
def yts(q):
    mirrors = ["https://yts.mx", "https://yts.lt", "https://yts.am",
               "https://yts-proxy.now.sh"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/api/v2/list_movies.json?query_term=" + urllib.parse.quote(q) + "&limit=20")
    data = json.loads(body or "{}")
    out = []
    for movie in (data.get("data") or {}).get("movies", []) or []:
        for t in movie.get("torrents", []) or []:
            ih = t.get("hash", "")
            name = movie.get("title_long") or movie.get("title") or ""
            size = int(t.get("size_bytes") or 0)
            seeds = int(t.get("seeds") or 0)
            peers = int(t.get("peers") or 0)
            r = _mk(f"{name} [{t.get('quality', '')}]", ih, size, seeds, peers, "YTS")
            if r:
                out.append(r)
    return out


# --- EZTV — JSON API --------------------------------------------------
def eztv(q):
    mirrors = ["https://eztvx.to", "https://eztv.re", "https://eztv.ch"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/api/get-torrents?limit=30&page=1&Keywords=" + urllib.parse.quote(q))
    data = json.loads(body or "{}")
    out = []
    for t in (data.get("torrents") or []):
        ih = t.get("hash", "")
        name = t.get("filename") or t.get("title") or ""
        if len(ih) < 40:
            continue
        r = _mk(name, ih, int(t.get("size_bytes") or 0),
                int(t.get("seeders") or 0), int(t.get("leechers") or 0), "EZTV")
        if r:
            out.append(r)
    return out


# --- Nyaa.si — HTML 搜索 + 列表页直接有 magnet ------------------------
def nyaa(q):
    mirrors = ["https://nyaa.si", "https://nyaa.nyaacritical.art",
               "https://nyaa.pantsu.cat"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/?q=" + urllib.parse.quote(q) + "&f=0&c=0_0&s=seeders&o=desc", timeout=5)
    html = body
    out = []
    # nyaa 列表里 magnet 直接在 <a href="magnet:..."> 里
    rows = re.findall(r'<td class="tname">.*?href="(magnet:[^"]+)"[^>]*>.*?</td>\s*<td[^>]*>(\d+)</td>\s*<td[^>]*>(\d+)</td>\s*<td[^>]*>([^<]+)</td>', html, re.DOTALL)
    for magnet_part, seeds, leeches, size_str in rows:
        ih_m = re.search(r"btih:([0-9a-fA-F]{40})", magnet_part)
        if not ih_m:
            continue
        r = _mk("", ih_m.group(1), _parse_size(size_str), seeds, leeches, "Nyaa")
        if r:
            out.append(r)
    # 补名字（从表格 title 抠）
    detail_links = re.findall(r'<td class="tname"><a href="(/view/\d+)"[^>]*>([^<]+)</a>', html)
    for (path, name), rec in zip(detail_links, out[:len(detail_links)]):
        if not rec["name"]:
            rec["name"] = name.strip()
    return out[:30]


# --- LimeTorrents — HTML + 详情页 ------------------------------------
def limetorrents(q):
    mirrors = ["https://www.limetorrents.pro", "https://www.limetorrents.xyz",
               "https://limetor.link"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/search/all/" + urllib.parse.quote(q) + "/seeders/1/", timeout=5)
    html = body
    out = []
    rows = re.findall(r'<div class="tt"><a[^>]+href="(/torrent/[^"]+)"[^>]*>([^<]+)</a>.*?'
                       r'<div class="thdd">([^<]+)</div>.*?'
                       r'<div class="tdl_seeders">(\d+)</div>.*?'
                       r'<div class="tdl_leechers">(\d+)</div>', html, re.DOTALL)
    for path, name, size_str, seeds, leeches in rows[:MAX_DETAILS]:
        ih = _fetch_detail_ih(mirror + path)
        if not ih:
            continue
        r = _mk(name.strip(), ih, _parse_size(size_str), seeds, leeches, "Lime")
        if r:
            out.append(r)
    return out[:30]


# --- SubsPlease — JSON API (动漫专用) ----------------------------------
def subsplease(q):
    mirrors = ["https://subsplease.org"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/api/?f=search&tz=$&s=" + urllib.parse.quote(q), timeout=5)
    data = json.loads(body or "{}")
    out = []
    items = data.get("data") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    for t in items:
        if not isinstance(t, dict):
            continue
        ih = t.get("hash", "")
        name = t.get("name") or t.get("title") or ""
        r = _mk(name, ih, int(t.get("size_bytes") or 0),
                int(t.get("seeders") or 0), int(t.get("leechers") or 0), "SubsPlease")
        if r:
            out.append(r)
    return out


# --- FitGirl Repacks — RSS feed + 详情页 (游戏重打包) ------------------
def fitgirl(q):
    mirrors = ["https://fitgirl-repacks.site"]
    from xml.etree import ElementTree
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/feed/", timeout=5)
    try:
        root = ElementTree.fromstring(body)
    except Exception:  # noqa: BLE001
        return []
    out = []
    q_norm = q.lower()
    detail_count = 0
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        if not q_norm or q_norm not in title.lower():
            continue
        if detail_count >= MAX_DETAILS:
            break
        detail_count += 1
        link = item.findtext("link") or ""
        ih = _fetch_detail_ih(link)
        if not ih:
            continue
        r = _mk(title, ih, 0, 0, 0, "FitGirl")
        if r:
            out.append(r)
    return out[:20]


# --- BitSearch — HTML，列表页直接出 magnet ----------------------------
def bitsearch(q):
    mirrors = ["https://bitsearch.to"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/search?q=" + urllib.parse.quote(q) + "&category=all", timeout=5)
    html = body
    out = []
    rows = re.findall(r'<a class="result-title"[^>]*>([^<]+)</a>.*?'
                       r'href="(magnet:[^"]*)"', html, re.DOTALL)
    for name, magnet in rows:
        m_ih = re.search(r"btih:([0-9a-fA-F]{40})", magnet)
        if not m_ih:
            continue
        r = _mk(name.strip(), m_ih.group(1), 0, 0, 0, "BitSearch")
        if r:
            out.append(r)
    return out[:25]


# --- RuTracker (俄区大站) — HTML + 详情页 ----------------------------
def rutracker(q):
    mirrors = ["https://rutracker.org", "https://rutracker.net",
               "https://rutracker.ru"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/forum/search.php?search_name=" + urllib.parse.quote(q), timeout=5)
    html = body
    out = []
    rows = re.findall(r'<a class="forumlink"[^>]+href="(/forum/viewtopic\.php\?t=\d+)"[^>]*>([^<]+)</a>', html)
    for path, name in rows[:MAX_DETAILS]:
        detail_url = mirror + path
        ih = _fetch_detail_ih(detail_url)
        if not ih:
            continue
        try:
            detail = _get(detail_url, timeout=DETAIL_TIMEOUT)
            size_m = re.search(r"<dt>\s*Размер:\s*</dt>\s*<dd>([^<]+)</dd>", detail)
            size = _parse_size(size_m.group(1)) if size_m else 0
        except Exception:  # noqa: BLE001
            size = 0
        r = _mk(name.strip(), ih, size, 0, 0, "RuTracker")
        if r:
            out.append(r)
    return out[:20]


# --- TorLock — HTML，列表页直接出 magnet -------------------------------
def torlock(q):
    mirrors = ["https://torlock2.com", "https://torlock.cc",
               "https://torlock.xyz"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/all/torrents/" + urllib.parse.quote(q) + ".html", timeout=5)
    html = body
    out = []
    rows = re.findall(r'<a[^>]+href="(magnet:[^"]+)"[^>]*>([^<]+)</a>', html)
    for magnet, name in rows:
        m_ih = re.search(r"btih:([0-9a-fA-F]{40})", magnet)
        if not m_ih:
            continue
        r = _mk(name.strip(), m_ih.group(1), 0, 0, 0, "TorLock")
        if r:
            out.append(r)
    return out[:25]


# --- Zooqle — HTML，列表页直接出 magnet --------------------------------
def zooqle(q):
    mirrors = ["https://zooqle.com", "https://zooqle.me",
               "https://zooqle.pw"]
    mirror, body = _try_mirrors(mirrors, lambda m: m + "/search?pg=r&q=" + urllib.parse.quote(q), timeout=5)
    html = body
    out = []
    rows = re.findall(r'<a[^>]+href="(magnet:[^"]+)"[^>]*>([^<]+)</a>', html)
    for magnet, name in rows:
        m_ih = re.search(r"btih:([0-9a-fA-F]{40})", magnet)
        if not m_ih:
            continue
        r = _mk(name.strip(), m_ih.group(1), 0, 0, 0, "Zooqle")
        if r:
            out.append(r)
    return out[:25]


# --- Torrends.to (多源聚合反代) — 保守接入 -----------------------------
def torrends(q):
    mirrors = ["https://torrends.to"]
    try:
        mirror, body = _try_mirrors(mirrors, lambda m: m + "/api?query=" + urllib.parse.quote(q), timeout=5)
    except Exception:  # noqa: BLE001
        return []
    out = []
    try:
        data = json.loads(body or "[]")
        items = data if isinstance(data, list) else (data.get("results") or [])
        for it in items:
            magnet = it.get("magnet") or it.get("link") or ""
            m_ih = re.search(r"btih:([0-9a-fA-F]{40})", magnet)
            if not m_ih:
                continue
            r = _mk(it.get("name", ""), m_ih.group(1),
                    int(it.get("size") or 0),
                    int(it.get("seeds") or 0),
                    int(it.get("peers") or it.get("leechers") or 0),
                    "Torrends")
            if r:
                out.append(r)
    except Exception:  # noqa: BLE001
        return []
    return out[:25]


# ============================================================================
# SOURCES: 保持 (name, callable) 格式不变，search.py 零改动
# 顺序 = 直连可达性优先级 + 数据质量
# ============================================================================
SOURCES = [
    ("TPB",         tpb),
    ("CSV",         csv),
    ("RarBg",       rarbg),
    ("1337x",       thirteen37x),
    ("YTS",         yts),
    ("EZTV",        eztv),
    ("Nyaa",        nyaa),
    ("Lime",        limetorrents),
    ("SubsPlease",  subsplease),
    ("FitGirl",     fitgirl),
    ("BitSearch",   bitsearch),
    ("RuTracker",   rutracker),
    ("TorLock",     torlock),
    ("Zooqle",      zooqle),
    ("Torrends",    torrends),
]


def source_count():
    """注册了多少个源（公开 API，前端可以显示"搜索源数量"）。"""
    return len(SOURCES)


def source_list():
    """返回所有源的 id 列表。"""
    return [n for n, _ in SOURCES]


def fetch(queries, deadline=20):
    """并发抓所有源，任一失败只是少几条，不抛出。

    deadline 默认 20 秒 — 多了 12 个源但每个源内部镜像切换超时很短，
    实际不会全部跑完才返回；不通的源 3 秒快失败直接跳过。
    """
    import concurrent.futures as cf
    jobs = [(n, f, q) for q in queries for n, f in SOURCES]
    out = []
    workers = min(12, len(jobs) or 1)
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(f, q): n for n, f, q in jobs}
        for fu in cf.as_completed(futs, timeout=deadline + 4):
            try:
                out.extend(fu.result() or [])
            except Exception:  # noqa: BLE001
                pass
    return out
