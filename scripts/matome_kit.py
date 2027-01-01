#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""週まとめ・月まとめの「下ごしらえ」と「渡すもの」。

    python3 scripts/matome_kit.py week [2026-11-23]     # 先週（月曜の日付。省略すると先週）の材料
    python3 scripts/matome_kit.py month [2026-11]       # 先月（省略すると先月）の材料と、今日作るまとめの種類
    python3 scripts/matome_kit.py range 2026-07-01 2026-09-30   # 四半期など、好きな期間の材料
    python3 scripts/matome_kit.py preview data/columns/weekly/2026-11-23.json   # プレビュー（上に読みもの、下に記録の表）

材料に出すもの（今までの手順書の「データを集める」「主役の候補を探す」「記録」と同じ数え方）:
  ・記録: 各日の上位30（site/d/*/index.html）を足した、期間の上位10（延べ配信数・のべチャンネル数）。
          週は前週と比べて伸びた上位5。四半期以上は月ごとの上位3。何日ぶん集計したか。
          ※ 各日の記録には上位30しか残っていない。「0本」は30位以内に入らなかったという意味（注記もそのまま出す）
  ・候補探し (a): 期間の題で、別々のチャンネルが3件以上使ったハッシュタグ（多い順。一般語を除くのは窓）
  ・候補探し (b)(c)(d): 期間の上位のゲームの日ごとのチャンネル数（game_days.json）。
          「増え続けた／跳ねて消えた／戻ってきた」を読むのは窓（線は手順書に無いので、ここでは決めない）
  ・下地: 期間の毎日のコラム・週まとめ（主役・見出し・声の欄があるか）
  ・Steam の声: 上位のゲームのうち steam_reviews.json に在るもの
主役を選ぶ・裏を取る・書くのは窓。

なぜ作ったか（2026-12-05 たろちんさん「使用量を減らす」）
------------------------------------------------------
週・月の窓は毎回、同じ数え上げをその場で Python を書いて回していた。
"""
import datetime as dt
import glob
import html
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JST = dt.timezone(dt.timedelta(hours=9))
HASHTAG = re.compile(r"[#＃]([^\s#＃【】\[\]()（）「」『』/／|｜]+)")


def load(p, default=None):
    try:
        return json.load(open(ROOT / p, encoding="utf-8"))
    except Exception:
        return default


def day_ranking(day):
    p = ROOT / f"site/d/{day}/index.html"
    if not p.exists():
        return None
    h = p.read_text(encoding="utf-8")
    try:
        i = h.index("const DATA = ") + len("const DATA = ")
        d, _ = json.JSONDecoder().raw_decode(h[i:])
    except ValueError:
        return None
    return d.get("ranking") or []


def days_of(a, b):
    d = a
    while d <= b:
        yield d
        d += dt.timedelta(days=1)


def records(a, b):
    """期間の上位（各日の上位30を足したもの）。"""
    vids, chs, have = Counter(), Counter(), []
    for d in days_of(a, b):
        r = day_ranking(d)
        if r is None:
            continue
        have.append(d)
        for row in r:
            vids[row["game"]] += row.get("videos") or 0
            chs[row["game"]] += row.get("channels") or 0
    return vids, chs, have


def print_records(a, b, out, weekly):
    vids, chs, have = records(a, b)
    n = (b - a).days + 1
    out.append(f"## 記録（{a}〜{b}。{len(have)}日分を集計／期間は{n}日"
               + (f"。欠け: {', '.join(str(d) for d in days_of(a, b) if d not in have)}" if len(have) < n else "") + "）")
    out.append("※ 各日の記録には上位30ゲームしか残っていない。「0本」は「その日30位以内に入らなかった」という意味で、1本も無かったとは限らない")
    out.append("上位10（延べ配信数・のべチャンネル数。★各日の上位30だけを足した数。下の (b)(c)(d) の台帳の数とは合わない）:")
    for k, (g, v) in enumerate(vids.most_common(10), 1):
        out.append(f"  {k}. {g} … {v}本・のべ{chs[g]}ch")
    if weekly:
        pa, pb = a - dt.timedelta(days=7), a - dt.timedelta(days=1)
        pv, _pc, ph = records(pa, pb)
        grow = sorted(((v - pv.get(g, 0), g, pv.get(g, 0), v) for g, v in vids.items()), reverse=True)[:5]
        out.append(f"前週（{pa}〜{pb}、{len(ph)}日分）と比べて伸びた上位5（延べ配信数）:")
        for d_, g, p_, v in grow:
            out.append(f"  {g} … {p_}本 → {v}本（+{d_}）")
    elif n > 40:
        out.append("月ごとの上位3:")
        m = dt.date(a.year, a.month, 1)
        while m <= b:
            nm = (m.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
            mv, _, mh = records(max(m, a), min(nm - dt.timedelta(days=1), b))
            out.append(f"  {m:%Y-%m}（{len(mh)}日分）: " + "／".join(f"{g} {v}本" for g, v in mv.most_common(3)))
            m = nm
    return vids


def hashtags(a, b, out):
    """(a) 別々のチャンネルが3件以上使ったハッシュタグ。日別ファイルは直近30日ぶんだけ。"""
    tag_ch, names, seen = defaultdict(set), {}, set()
    days_have = set()
    for f in sorted(glob.glob(str(ROOT / "data/daily/*.json"))):
        dd = load(f[len(str(ROOT)) + 1:], {}) or {}
        for v in dd.get("videos") or []:
            if v["id"] in seen:
                continue
            seen.add(v["id"])
            p = v.get("published") or ""
            try:
                day = dt.datetime.fromisoformat(p.replace("Z", "+00:00")).astimezone(JST).date()
            except ValueError:
                continue
            if not (a <= day <= b):
                continue
            days_have.add(day)
            for m in HASHTAG.finditer(v.get("title") or ""):
                t = m.group(1)
                k = unicodedata.normalize("NFKC", t).lower()
                if k.isdigit():
                    continue  # 「#2」「#３」は回数の番号で、企画のタグではない（外す。2026-12-05 たろちんさん）
                names.setdefault(k, t)
                tag_ch[k].add(v.get("channel_id"))
    rows = sorted(((len(c), names[t]) for t, c in tag_ch.items() if len(c) >= 3), reverse=True)
    out.append(f"## 候補探し (a) 別々のチャンネルが3件以上使ったハッシュタグ（題が残っている{len(days_have)}日分。数字だけのタグは外した。#雑談 #参加型 #ホロライブ のような一般語を外すのは窓）")
    out.append("  " + "／".join(f"#{t} {n}ch" for n, t in rows[:80]) if rows else "  無し（日別ファイルが期間に残っていない）")


def series(a, b, vids, out):
    """(b)(c)(d) 上位のゲームの日ごとのチャンネル数（game_days.json＝全ゲーム）。"""
    gd = load("data/game_days.json", {}) or {}
    ds = [d for d in days_of(a, b)]
    tot = Counter()
    for d in ds:
        for g, x in (gd.get(str(d)) or {}).items():
            if isinstance(x, list) and len(x) > 1:
                tot[g] += x[1]
    names = [g for g, _ in tot.most_common(25)]
    out.append(f"## 候補探し (b)(c)(d) 日ごとのチャンネル数（{ds[0]:%m/%d}〜{ds[-1]:%m/%d}。増え続けた／跳ねて消えた／戻ってきた、を読むのは窓）")
    if len(ds) > 14:
        out.append("  （期間が長いので週ごとの合計。★台帳＝全ゲームから数えた数で、上の「上位10」とは単位が違う。本文では混ぜず、書くならどちらの数か書き分ける）")
    for g in names:
        vals = []
        for d in ds:
            x = (gd.get(str(d)) or {}).get(g)
            vals.append(x[1] if isinstance(x, list) and len(x) > 1 else 0)
        if len(ds) > 14:
            vals = [sum(vals[i:i + 7]) for i in range(0, len(vals), 7)]
        out.append(f"  {g}: " + " ".join(str(v) for v in vals))


def underlay(a, b, out):
    out.append("## 下地（期間の毎日のコラム・週まとめ）")
    for d in days_of(a, b):
        c = load(f"data/columns/{d}.json")
        if isinstance(c, dict):
            out.append(f"  {d:%m/%d} {c.get('game')}「{c.get('headline')}」" + ("［声あり］" if c.get("声") else ""))
    for f in sorted(glob.glob(str(ROOT / "data/columns/weekly/*.json"))):
        k = Path(f).stem
        try:
            kd = dt.date.fromisoformat(k)
        except ValueError:
            continue
        if a - dt.timedelta(days=6) <= kd <= b:
            c = load(f"data/columns/weekly/{k}.json", {}) or {}
            out.append(f"  週まとめ {k}「{c.get('title')}」")


def steam_voices(vids, out):
    sr = (load("data/steam_reviews.json", {}) or {}).get("games") or {}
    rows = []
    for g, _ in vids.most_common(15):
        s = sr.get(g)
        if s:
            ja = s.get("ja") or {}
            rows.append(f"  {g}: 全言語 {s.get('desc')}（{s.get('pct')}%・{s.get('total')}件）／日本語 {ja.get('desc')}（{ja.get('total')}件）／取得日 {s.get('取得日', '')}")
    out.append("## Steam の声（上位15のうち steam_reviews.json に在るもの。全言語と日本語を取り違えない）")
    out += rows or ["  無し"]


def kinds_for_month(today):
    """月まとめの手順書「今日どのまとめを作るか」と同じ。
    ★2027-01-01 たろちんさん: 四半期・下半期は作らない（月まとめ・年間と中身が重なる）。
      上半期・年間は1日には作らず、数日後に別の窓（年間・上半期まとめ）で作る"""
    k = ["先月のまとめ"]
    if today.month == 7:
        k.append("（上半期のまとめは今日ではなく、7月4日ごろに別の窓で作る）")
    if today.month == 1:
        k.append("（前年の年間まとめは今日ではなく、1月4日ごろに別の窓で作る）")
    return k


def materials(a, b, weekly, head):
    out = [head]
    vids = print_records(a, b, out, weekly)
    out.append("")
    hashtags(a, b, out)
    out.append("")
    series(a, b, vids, out)
    out.append("")
    underlay(a, b, out)
    out.append("")
    steam_voices(vids, out)
    print("\n".join(out))


def preview(path):
    p = Path(path)
    c = json.load(open(p, encoding="utf-8"))
    k = p.stem
    if p.parent.name == "weekly":
        a = dt.date.fromisoformat(k)
        b = a + dt.timedelta(days=6)
        weekly = True
    else:
        y, m = int(k[:4]), int(k[5:7])
        a = dt.date(y, m, 1)
        b = (a.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
        weekly = False
    lines = []
    print_records(a, b, lines, weekly)
    e = html.escape
    secs = "".join(
        (f"<h2>{e(s.get('h'))}</h2>" if s.get("h") else "")
        + "".join(f"<p>{e(x)}</p>" for x in str(s.get("body") or "").split("\n") if x.strip())
        for s in c.get("sections") or [])
    src = "".join(f'<li><a href="{e(s.get("u", ""))}" target="_blank" rel="noopener">{e(s.get("t", ""))}</a></li>'
                  for s in c.get("sources") or [])
    rec = "".join(f"<li>{e(x.strip())}</li>" for x in lines[1:])
    doc = f"""<!doctype html><meta charset="utf-8"><title>{e(c.get('title', ''))}</title>
<style>body{{font-family:sans-serif;max-width:760px;margin:2em auto;line-height:1.8;padding:0 1em}}
h1{{font-size:1.5em}}.lead{{color:#555}}.rec{{background:#f5f5f5;padding:1em 1.5em;border-radius:8px;font-size:.9em}}</style>
<p style="color:#c00">プレビュー（{e(k)}）。サイトの見た目とは違います</p>
<h1>{e(c.get('title', ''))}</h1><p class="lead">{e(c.get('lead') or '')}</p>{secs}
<h2>出典</h2><ul>{src}</ul><h2>記録</h2><div class="rec"><p>{e(lines[0][3:])}</p><ul>{rec}</ul></div>"""
    out = Path(f"/tmp/hayarige-matome-preview-{k}.html")
    out.write_text(doc, encoding="utf-8")
    print(f"プレビュー: {out}")
    # サイトを作るときと同じ確かめ。ここで引っかかると、その週・月のまとめは
    # サイトに載らない（Bluesky の投稿だけ出てしまう。2026-12-14）
    from build_site import check_special
    for x in check_special(c):
        print(f"⚠️ このままではサイトに載りません: {x}")


def main():
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    today = dt.datetime.now(JST).date()
    if a[0] == "week":
        mon = dt.date.fromisoformat(a[1]) if len(a) > 1 else today - dt.timedelta(days=today.weekday() + 7)
        materials(mon, mon + dt.timedelta(days=6), True, f"# 週まとめの材料 {mon}〜{mon + dt.timedelta(days=6)}（ファイル名 data/columns/weekly/{mon}.json）")
    elif a[0] == "month":
        if len(a) > 1:
            y, m = int(a[1][:4]), int(a[1][5:7])
        else:
            last = today.replace(day=1) - dt.timedelta(days=1)
            y, m = last.year, last.month
        s = dt.date(y, m, 1)
        e = (s.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
        head = f"# 月まとめの材料 {s:%Y-%m}（ファイル名 data/columns/monthly/{s:%Y-%m}.json）\n今日（{today}）作るもの: " + "・".join(kinds_for_month(today))
        materials(s, e, False, head)
    elif a[0] == "range":
        s, e = dt.date.fromisoformat(a[1]), dt.date.fromisoformat(a[2])
        materials(s, e, False, f"# まとめの材料 {s}〜{e}")
    elif a[0] == "preview":
        preview(a[1])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
