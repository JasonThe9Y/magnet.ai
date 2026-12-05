"""Netdisk leg: search what is already indexed from 夸克 shares (4K影院 library)."""
import json
import os
import re

LIB = os.path.expanduser("~/OpenListCinema/library.json")
CACHE = {"mtime": 0.0, "items": []}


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


def search(queries, limit=8):
    """Match titles, original titles and file names against any query."""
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
    for it in list(seen.values())[:limit]:
        files = it.get("files") or []
        rows.append({
            "src": "夸克",
            "title": it.get("title") or "",
            "year": it.get("year"),
            "tags": (it.get("tags") or [])[:4],
            "rating": it.get("rating"),
            "size": it.get("total") or 0,
            "path": (files[0].get("path") if files else "") or "",
            "names": [f.get("name") or "" for f in files][:3],
        })
    rows.sort(key=lambda r: -(r.get("size") or 0))
    return rows
