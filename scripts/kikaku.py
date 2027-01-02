#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""いま盛り上がっている企画（2027-01-02 試作）。

なぜ作ったか
------------
> 年末年始の企画的な盛り上がりも拾いたいのだけど、それはゲームとして拾うのではなく
> 企画として拾う形にするとかできるといいのかな？例えばハッシュタグなど。
> RTAinJAPANとかは複数のゲームタイトルをリレーしていく企画だからゲーム名だと
> 盛り上がりを拾えないけど、企画を別軸で拾う形にすれば拾えるか？（たろちんさん）

ゲームの数え方とは別に、配信タイトルの **ハッシュタグ** と、data/企画.json に書いた
**企画の名前**（ハッシュタグを使わない大会・イベント）を数える。

  ・ハッシュタグ … 今日それを使ったチャンネル数が、前の7日の平均の何倍か（ゲームの急上昇と同じ考え方）
  ・企画の名前   … 公式チャンネルが1つで何十本も出すもの（RTA in Japan）は、チャンネル数では
                   測れないので、本数と再生数も見る

ゲーム名そのもののタグ（#スプラトゥーン3 など）はゲームのほうで数えているので外す。
「#雑談」「#初見歓迎」のような毎日使われるタグは、倍率が上がらないので自然に落ちる。
挨拶のタグ（#あけおめ）は data/企画.json の "外すタグ" で外す。

    python3 scripts/kikaku.py            今日の分を表示
    python3 scripts/kikaku.py --json     サイト用に JSON で
"""
import argparse
import glob
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, read_json  # noqa: E402
import match as M  # noqa: E402

TAG = re.compile(r"[#＃]([^\s#＃【】\[\]()（）「」『』〚〛、。,!！?？|｜/／:：]+)")
DAYS = 8            # 今日＋前の7日
MIN_CH = 4          # ハッシュタグは今日これだけのチャンネルが使っていること
MIN_GROWTH = 2.0    # ふだんの何倍から
SHOW = 6


def conf():
    c = read_json(DATA / "企画.json", {}) or {}
    names = []
    for n, v in (c.get("企画") or {}).items():
        pats = v.get("探す") or [n]
        names.append((n, re.compile("|".join(re.escape(p) for p in pats), re.I), v))
    skip = {M.compact(t) for t in (c.get("外すタグ") or [])}
    return names, skip


def tally(files=None):
    files = files or sorted(glob.glob(str(DATA / "daily" / "*.json")))[-DAYS:]
    names, skip = conf()
    idx = M.build_index()
    days = []
    for f in files:
        d = json.loads(Path(f).read_text(encoding="utf-8"))
        tag_ch, tag_v, tag_views, tag_ex = defaultdict(set), defaultdict(int), defaultdict(int), {}
        ev = defaultdict(lambda: {"ch": set(), "v": 0, "views": 0, "games": defaultdict(int), "ex": ""})
        for v in d.get("videos") or []:
            t = v.get("title") or ""
            views = int(v.get("views") or 0)
            for raw in {m.group(1) for m in TAG.finditer(t)}:
                k = M.compact(raw)
                if len(k) < 3 or k in skip:
                    continue
                tag_ch[k].add(v.get("channel_id"))
                tag_v[k] += 1
                tag_views[k] += views
                tag_ex.setdefault(k, (raw, t))
            for n, pat, _c in names:
                if pat.search(t):
                    e = ev[n]
                    e["ch"].add(v.get("channel_id"))
                    e["v"] += 1
                    e["views"] += views
                    e["ex"] = e["ex"] or t
                    g, _h = M.extract(t, idx, fallback=False)
                    if g:
                        e["games"][g] += 1
        days.append({"date": Path(f).stem, "tag_ch": tag_ch, "tag_v": tag_v,
                     "tag_views": tag_views, "tag_ex": tag_ex, "ev": ev})
    return days, idx, names


def today_list(days, idx, names):
    if not days:
        return []
    today, past = days[-1], days[:-1]
    out = []
    # 企画の名前（data/企画.json）
    for n, _pat, c in names:
        e = today["ev"].get(n)
        if not e or not e["v"]:
            continue
        base_v = sum(p["ev"][n]["v"] if n in p["ev"] else 0 for p in past) / max(1, len(past))
        out.append({"kind": "企画", "name": n, "ch": len(e["ch"]), "v": e["v"], "views": e["views"],
                    "growth": round((e["v"] + 1) / (base_v + 1), 1), "ex": e["ex"],
                    "games": sorted(e["games"], key=lambda g: -e["games"][g])[:6],
                    "what": c.get("説明", ""), "url": c.get("url", "")})
    # ハッシュタグ
    for k, chs in today["tag_ch"].items():
        n = len(chs)
        if n < MIN_CH or k in idx.exact:
            continue            # ゲーム名のタグはゲームのほうで数える
        base = sum(len(p["tag_ch"].get(k, ())) for p in past) / max(1, len(past))
        g = (n + 1) / (base + 1)
        if g < MIN_GROWTH:
            continue
        raw, ex = today["tag_ex"][k]
        games = defaultdict(int)
        for v_t in [ex]:
            pass
        out.append({"kind": "タグ", "name": "#" + raw, "ch": n, "_chs": set(chs), "v": today["tag_v"][k],
                    "views": today["tag_views"][k], "growth": round(g, 1), "ex": ex,
                    "games": [], "base": round(base, 1)})
    out.sort(key=lambda r: (-(r["kind"] == "企画" and r["views"] >= 100000),
                            -r["ch"] * min(r["growth"], 10)))
    # ★同じ配信に付いたタグは1つにまとめる（2027-01-02。#福ぶいカスタム2027 と #キズナアイ10周年、
    #   #年越し配信 と #年越し）。使った人の7割以上が重なれば、先に出たほうだけ残す
    kept = []
    for r in out:
        cs = r.get("_chs")
        if cs and any(k.get("_chs") and len(cs & k["_chs"]) >= 0.7 * min(len(cs), len(k["_chs"]))
                      for k in kept):
            continue
        kept.append(r)
    for r in kept:
        r.pop("_chs", None)
    return kept[:SHOW]


def games_for_tags(days, idx, items):
    """タグの企画で遊ばれたゲーム（タイトルから読めるもの）。"""
    f = sorted(glob.glob(str(DATA / "daily" / "*.json")))[-1]
    vs = json.loads(Path(f).read_text(encoding="utf-8")).get("videos") or []
    for it in items:
        if it["kind"] != "タグ":
            continue
        k = M.compact(it["name"][1:])
        cnt = defaultdict(int)
        for v in vs:
            t = v.get("title") or ""
            if any(M.compact(m.group(1)) == k for m in TAG.finditer(t)):
                g, _h = M.extract(t, idx, fallback=False)
                if g:
                    cnt[g] += 1
        it["games"] = sorted(cnt, key=lambda g: -cnt[g])[:4]
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    o = ap.parse_args()
    days, idx, names = tally()
    items = games_for_tags(days, idx, today_list(days, idx, names))
    if o.json:
        print(json.dumps(items, ensure_ascii=False, indent=1))
        return
    for r in items:
        print(f'{r["kind"]} {r["name"]}  {r["ch"]}ch {r["v"]}本 {r["views"]:,}回  {r["growth"]}倍  '
              f'{"／".join(r["games"])}\n    例: {r["ex"][:80]}')


if __name__ == "__main__":
    main()
