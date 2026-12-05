#!/usr/bin/env python3
"""额外的种子源 —— 直连公开 API/页面，绕开 jackettless 那套插件。

本机实测能通的只有这几个（其余如 1337x / YTS / EZTV / nyaa 在这张网里直接连不上）：
  TPB    apibay.org       JSON
  CSV    torrents-csv.com JSON（开放数据集，量极大，部分较旧）
  RarBg  therarbg.to      HTML
"""
import json
import re
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/18.0 Safari/605.1.15")
TIMEOUT = 9


def _get(url, raw=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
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


def tpb(q):
    url = "https://apibay.org/q.php?q=" + urllib.parse.quote(q) + "&cat=0"
    out = []
    for it in json.loads(_get(url) or "[]"):
        r = _mk(it.get("name", ""), it.get("info_hash"), it.get("size"),
                it.get("seeders"), it.get("leechers"), "TPB")
        if r:
            out.append(r)
    return out


def csv(q):
    url = ("https://torrents-csv.com/service/search?q=" + urllib.parse.quote(q) + "&size=40")
    data = json.loads(_get(url) or "{}")
    out = []
    for it in data.get("torrents", []):
        r = _mk(it.get("name", ""), it.get("infohash"), it.get("size_bytes"),
                it.get("seeders"), it.get("leechers"), "CSV")
        if r:
            out.append(r)
    return out


def rarbg(q):
    url = ("https://therarbg.to/get-posts/keywords:" + urllib.parse.quote(q) + ":nsfw:no/")
    html = _get(url)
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


SOURCES = [("TPB", tpb), ("CSV", csv), ("RarBg", rarbg)]


def fetch(queries, deadline=10):
    """并发抓所有源，任一失败只是少几条，不抛出。"""
    import concurrent.futures as cf
    jobs = [(n, f, q) for q in queries for n, f in SOURCES]
    out = []
    with cf.ThreadPoolExecutor(max_workers=min(8, len(jobs) or 1)) as ex:
        futs = {ex.submit(f, q): n for n, f, q in jobs}
        for fu in cf.as_completed(futs, timeout=deadline + 4):
            try:
                out.extend(fu.result() or [])
            except Exception:  # noqa: BLE001
                pass
    return out
