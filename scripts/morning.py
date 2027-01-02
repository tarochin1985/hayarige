#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""朝の窓の「下ごしらえ」。機械でできるところを全部やって、1枚にまとめて出す。

    python3 scripts/morning.py                 # いつもの朝（これだけ読めばよい）
    python3 scripts/morning.py --grok 表示名    # Grokに貼る質問文の下書き（［どんなゲームか］だけ窓が書く）
    python3 scripts/morning.py --word 語        # 辞書の穴を1語だけ数え直す（朝のブロックと同じ数え方）
    python3 scripts/morning.py --first 表示名   # 「初めて」と書く前に、全期間で何日出ているか数える

なぜ作ったか（2026-12-05 たろちんさん）
--------------------------------------
朝の窓は毎朝、同じ確かめ（データの古さ・チャンネル数・辞書の穴の数え直し・
紹介ツイートの材料集め）をその場で Python を書いて回していた。往復が多く、
使用量の大半がここだった。決まった確かめは全部ここに移し、窓は
「判断が要るところ」（裏取り・選ぶ・書く）だけをやる。

**数え方・線は手順書（data/朝のリマインドの手順.md）と同じ。新しく決めたことは無い。**
このスクリプトは読むだけで、どのファイルも書き換えない。
"""
import argparse
import datetime as dt
import glob
import io
import json
import re
import sys
import warnings
from collections import defaultdict
from contextlib import redirect_stdout
from pathlib import Path

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import match as M  # noqa: E402

JST = dt.timezone(dt.timedelta(hours=9))


def load(p, default=None):
    try:
        return json.load(open(ROOT / p, encoding="utf-8"))
    except Exception:
        return default


def today_jst():
    return dt.datetime.now(JST).date()


# ---------------------------------------------------------------- 配信の全期間
_ALL = None


def all_videos():
    """data/daily/*.json の配信を、id で重複を除いて全部。"""
    global _ALL
    if _ALL is None:
        seen = {}
        for f in sorted(glob.glob(str(ROOT / "data/daily/*.json"))):
            for v in (load(f[len(str(ROOT)) + 1:], {}) or {}).get("videos") or []:
                seen.setdefault(v["id"], v)
        _ALL = list(seen.values())
    return _ALL


_IDX = None


def index():
    global _IDX
    if _IDX is None:
        _IDX = M.build_index()
    return _IDX


_TAGGED = None


def tagged_ids():
    """サイトと同じ「企画タグで引き継ぎ」（build_site.tag_games）で拾われている配信の id。日ごと。"""
    global _TAGGED
    if _TAGGED is None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            import build_site as B
        ids = set()
        for _day, vids in B.by_calendar_day(all_videos()).items():
            with redirect_stdout(buf):
                by_tag, _ = B.tag_games(vids, index())
            ids |= set(by_tag)
        _TAGGED = (ids, B)
    return _TAGGED


def recount(word):
    """辞書の穴の数え直し（手順書 2-3 の (1)）。タイトル全文・fallback=False・タグの引き継ぎ込み。"""
    idx = index()
    ids, B = tagged_ids()
    w = word.lower().lstrip("#＃")
    hit = []
    for v in all_videos():
        t = v.get("title") or ""
        if w and w in t.lower():
            g, _how = M.extract(t, idx, fallback=False)
            hit.append((g, v))
    total = len(hit)
    chs = {v.get("channel_id") for _, v in hit}
    caught = [v for g, v in hit if g]
    by_tag = [v for g, v in hit if not g and v["id"] in ids]
    fall = [v for g, v in hit if not g and v["id"] not in ids]
    days_fall = defaultdict(set)
    per_day_fall = B.by_calendar_day(fall) if fall else {}
    for d, vs in per_day_fall.items():
        days_fall[d] = {v.get("channel_id") for v in vs}
    first = min((v.get("published") or "")[:10] for _, v in hit) if hit else ""
    return {
        "word": word, "total": total, "channels": len(chs),
        "caught": len(caught), "by_tag": len(by_tag), "fall": len(fall),
        "fall_channels": len({v.get("channel_id") for v in fall}),
        "fall_days": {d: len(c) for d, c in sorted(days_fall.items())},
        "max_day_fall": max((len(c) for c in days_fall.values()), default=0),
        "first": first,
        "examples": [v.get("title") for v in (fall or [v for _, v in hit])[:2]],
        "caught_as": sorted({g for g, _ in hit if g}),
    }


def catalogue_lookup(word):
    """辞書に在るか（idx.exact）と、aliases.json のキー・別名に在るか。"""
    idx = index()
    got = idx.exact.get(M.compact(word))
    al = load("data/aliases.json", {}) or {}
    c = M.compact(word)
    in_alias = [k for k, vs in al.items() if M.compact(k) == c or any(M.compact(a) == c for a in vs)]
    return got, in_alias


def blocked(word):
    mb = load("data/miss_blocklist.json", []) or []
    words = []
    if isinstance(mb, dict):
        words = list(mb.get("語") or mb.get("words") or [])
    elif isinstance(mb, list):
        words = mb
    c = M.compact(word)
    return any(M.compact(str(x).lstrip("=")) == c for x in words if isinstance(x, str))


def in_stock(word):
    p = ROOT / "data/辞書の穴.md"
    if not p.exists():
        return False
    s = p.read_text(encoding="utf-8")
    # 頭の # はあってもなくても同じ語として見る（2026-12-29『#波乱水世界』と「波乱水世界」が別に見えた）
    for w in {word, word.lstrip("#＃"), "#" + word.lstrip("#＃")}:
        if f"『{w}』" in s or f"`{w}`" in s or f"語: {w}" in s:
            return True
    return False


# ---------------------------------------------------------------- 1. 状態
def section_status(out, data, today):
    lf = load("data/last_fetch.json")
    if lf and lf.get("最後に取り込んだ時刻"):
        t = dt.datetime.fromisoformat(lf["最後に取り込んだ時刻"].replace("Z", "+00:00")).astimezone(JST)
        ok = t.date() == today and t.hour >= 3
        if ok:
            out.append(f"- データ: OK（最後の取り込み {t:%m/%d %H:%M}）")
        else:
            out.append(f"- ⚠️ データ: まだ（最後の取り込み {t:%-m月%-d日%-H時%-M分}）"
                       + ("／24時間以上前＝止まっている" if (dt.datetime.now(JST) - t).total_seconds() > 86400 else ""))
    else:
        out.append("- ⚠️ データ: last_fetch.json が無い")

    col = data.get("column") or {}
    colfile = ROOT / f"data/columns/{today}.json"
    out.append(f"- site/data.json の date: {data.get('date')}／column の date: {col.get('date') or '（無し）'}"
               f"／data/columns/{today}.json: {'在る' if colfile.exists() else '無い'}")

    ce = load("data/channels_enriched.json", {}) or {}
    rows = ce.get("channels", ce) if isinstance(ce, dict) else ce
    n = 0
    if isinstance(rows, dict):
        rows = list(rows.values())
    for r in rows or []:
        if isinstance(r, dict) and not str(r.get("auto", "")).startswith("外す"):
            n += 1
    top = re.search(r'DAILY_TOP\s*=\s*int\(os\.environ\.get\("DAILY_TOP",\s*"(\d+)"', (ROOT / "scripts/fetch_daily.py").read_text(encoding="utf-8"))
    out.append(f"- 毎日見に行くチャンネル: {n:,}（上限 DAILY_TOP={top.group(1) if top else '?'}）")

    im = load("data/igdb_meta.json", {}) or {}
    b = str(im.get("built", ""))[:10]
    if b:
        age = (today - dt.date.fromisoformat(b)).days
        out.append(f"- ゲーム辞書の作成日: {b}（{age}日前）" + ("　⚠️30日以上" if age >= 30 else ""))

    dd = load(f"data/daily/{today}.json", {}) or {}
    if dd:
        out.append(f"- 今日の取り込み: 配信 {len(dd.get('videos') or []):,}本／quota_used {dd.get('quota_used')}")
    else:
        out.append(f"- 今日の取り込み: data/daily/{today}.json が無い")

    if col.get("date") == str(today):
        out.append("- 画像と投稿文: 今日のぶんが出ている（site/card.png・site/tweet.txt）")
    else:
        out.append("- 画像と投稿文: 今日のコラムはまだ反映されていない")


def section_moves(out, data, today):
    """前日の順位との比較（手順書 2-2）。どれを書くかは窓が決める。"""
    y = today - dt.timedelta(days=1)
    p = ROOT / f"site/d/{y}/index.html"
    if not p.exists():
        out.append(f"- 前日（{y}）のページが無いので比べられない")
        return
    h = p.read_text(encoding="utf-8")
    i = h.index("const DATA = ") + len("const DATA = ")
    prev, _ = json.JSONDecoder().raw_decode(h[i:])
    pr = {r["game"]: k + 1 for k, r in enumerate(prev.get("ranking") or [])}
    now = {r["game"]: k + 1 for k, r in enumerate(data.get("ranking") or [])}
    moves = []
    for g, r in now.items():
        if g not in pr:
            moves.append((99, f"{g}: 圏外→{r}位"))
        elif abs(pr[g] - r) >= 5:
            moves.append((abs(pr[g] - r), f"{g}: {pr[g]}位→{r}位"))
    for g, r in pr.items():
        if g not in now and r <= 15:
            moves.append((50, f"{g}: {r}位→圏外"))
    moves.sort(key=lambda x: -x[0])
    # 線は「±5位以上と圏内外の出入り」（2026-12-05 たろちんさん「それでよい」）
    out.append("- 前日から大きく動いたもの（±5位以上・圏内外）: "
               + ("／".join(m for _, m in moves[:8]) if moves else "無し"))


# ---------------------------------------------------------------- 2. 辞書の穴
def section_misses(out, leads, data, today):
    misses = leads.get("misses") or []
    rank = data.get("ranking") or []
    line30 = rank[-1]["channels"] if rank else 0
    out.append(f"その日の30位のチャンネル数: {line30}（急ぎの条件2の線）")
    if not misses:
        out.append("見落とし候補（leads.json の misses）: 無し")
        return
    for m in misses:
        w = m["word"]
        if blocked(w):
            out.append(f"\n▼ 『{w}』… miss_blocklist に在る（決まっているので上げない）")
            continue
        r = recount(w)
        got, in_alias = catalogue_lookup(w)
        stock = in_stock(w)
        cond2 = r["max_day_fall"] >= line30 and line30 > 0
        if stock:
            out.append(f"\n▼ 『{w}』… 辞書の穴.md に載っている（今の数: 落ちている{r['fall']}本/{r['fall_channels']}ch・1日最大{r['max_day_fall']}ch"
                       + ("・条件2に当たる" if cond2 else "") + "。数が大きく変わったときだけ書き換える）")
            continue
        out.append(f"\n▼ 『{w}』（kind={m.get('kind')}）")
        out.append(f"  数: 全期間{r['total']}本/{r['channels']}ch。拾えている{r['caught']}本"
                   f"（{', '.join(r['caught_as'][:3]) or '—'}）・タグで引き継ぎ{r['by_tag']}本・"
                   f"落ちている{r['fall']}本/{r['fall_channels']}ch。落ちている1日の最大{r['max_day_fall']}ch"
                   + ("　→ 条件2に当たる" if cond2 else ""))
        if r["fall_days"]:
            out.append("  落ちている日: " + "、".join(f"{d[5:]} {n}ch" for d, n in list(r["fall_days"].items())[-7:]))
        out.append(f"  題に初めて出た日: {r['first']}")
        out.append(f"  カタログ: idx.exact → {got}／aliases.json → {in_alias or '無し'}"
                   + (f"／leads の候補 {m.get('suggest')}" if m.get("suggest") else ""))
        for t in r["examples"]:
            out.append(f"  例: 「{t}」")


def section_rising_check(out, data):
    """急ぎの条件1の材料。急上昇の英語名の行と、例の題（手順書 2-2）。"""
    rows = []
    for k in ("rising",):
        for r in data.get(k) or []:
            name = r["game"]
            if not re.fullmatch(r"[\x20-\x7e]+", name):
                continue  # 知らない英語の行だけ見る（手順書のとおり）
            titles = [s.get("t") for s in (r.get("streams") or [])[:2]]
            rows.append(f"  {k} {r['game']}（{r.get('channels')}ch）例: " + " ／ ".join(f"「{t[:45]}」" for t in titles))
    if rows:
        out.append("急上昇の英語名の行（別名が一般名詞で誤爆していないか読む。合っていれば何もしない）:")
        out += rows[:15]


# 拾いすぎの見張り（2026-12-17）。辞書の穴は「拾えていない」しか見ないので、
# ふつうの言葉がゲーム名として当たる間違い（12-16『おかえり』＝雑談枠の挨拶）は
# たろちんさんが目で見つけるしかなかった。題の中身から怪しいものだけ出す。
_CHAT = re.compile(r"雑談|歌枠|朝活|作業|ASMR|凸待ち|お知らせ|おしゃべり|晩酌|Free ?Chat|freetalk|フリートーク|初見さん歓迎", re.I)
_OPEN, _CLOSE = "【『「[〖〔（(《", "】』」]〗〕）)》"


def _in_brackets(name, title):
    """ゲーム名が【】『』などの括弧の中にあるか（ふつうはゲーム名を括弧に入れる）。"""
    c = M.compact(name)
    for seg in re.findall(f"[{re.escape(_OPEN)}]([^{re.escape(_CLOSE)}]*)[{re.escape(_CLOSE)}]", title):
        if c and c in M.compact(seg):
            return True
    return False


def section_overmatch(out, data):
    """急上昇・広がり・ランキングで「拾いすぎかも」を出す。
    ・題の半分以上が雑談・歌枠などで、ゲーム名が括弧に入っている題が半分未満
    ・ゲーム名がひらがな・カタカナだけの短い言葉（2〜6字）で、括弧に入っている題が3割未満
    11/15〜12/16 の data.json で試して、出たのは『おかえり』と数件だけ。"""
    rows = []
    for k in ("rising", "spread", "ranking"):
        for r in data.get(k) or []:
            name = r["game"]
            ts = [s.get("t") or "" for s in (r.get("streams") or [])]
            if len(ts) < 2:
                continue
            chat = sum(bool(_CHAT.search(t)) for t in ts) / len(ts)
            br = sum(_in_brackets(name, t) for t in ts) / len(ts)
            kana = bool(re.fullmatch(r"[ぁ-んァ-ンー]{2,6}", M.compact(name)))
            if (chat >= 0.5 and br < 0.5) or (kana and br < 0.3):
                rows.append(f"  {k} {name}（{len(ts)}本中 雑談など{chat:.0%}・括弧に名前{br:.0%}）例: "
                            + " ／ ".join(f"「{t[:45]}」" for t in ts[:2]))
    if rows:
        out.append("⚠️拾いすぎかも（ふつうの言葉がゲーム名として当たっていないか読む。ゲームの配信なら何もしない）:")
        out += rows[:10]


# ---------------------------------------------------------------- 3. 紹介ツイートの材料
def voices(name, leads):
    st = (leads.get("steam") or {}).get(name)
    sr = ((load("data/steam_reviews.json", {}) or {}).get("games") or {}).get(name)
    src = st or sr
    if not src:
        return "声なし"
    ja = src.get("ja") or {}
    rec = [x.get("t", "")[:40] for x in (src.get("recent") or [])[:1]]
    return f"Steam {src.get('desc')}（{src.get('pct')}%・{src.get('total')}件、日本語 {ja.get('total', '?')}件）" + (
        " 例: " + " ／ ".join(f"「{x}…」" for x in rec) if rec else "")


def section_tweet(out, data, leads, today):
    sm = load("data/steam_media.json", {}) or {}
    ids = (load("data/steam_ids.json", {}) or {}).get("id") or {}
    main = (data.get("column") or {}).get("game")
    seen = set()
    cands = []
    for r in data.get("rising") or []:
        cands.append(("急上昇", r["game"], f"{r.get('channels')}ch・{r.get('growth')}倍"))
    for k in ("発売後", "発売前"):
        for r in (leads.get("新作ウォッチ") or {}).get(k) or []:
            cands.append((f"新作ウォッチ（{k}）", r["game"], f"{r.get('channels')}ch・発売日{r.get('発売日')}"))
    for r in (leads.get("leads") or {}).get("newcomers") or []:
        cands.append(("新顔", r.get("game"), f"{r.get('channels')}ch"))
    # もう紹介したもの（data/紹介ツイート.json）。表記の揺れ（Scrapscrap／SCRAPSCRAP）は M.compact でならす
    # 2026-12-07: 紹介済みの2本を候補に出してしまった（朝の窓の報告）ので、印を付けて最後に回す
    done = {}
    for d, names in (load("data/紹介ツイート.json", {}) or {}).items():
        if d[:1].isdigit():
            for n in names:
                n = n.get("g", "") if isinstance(n, dict) else n   # 2026-12-23〜 紹介文つきの形もある
                done[M.compact(n)] = d
    # 記録の名前（ツイートで書いた名前）とサイトのゲーム名が違うときも紹介済みと分かるように
    # （2026-12-29: 記録「ドパガキファイナルフラッシュ」／サイト「Dopagaki Final Flash」を見落とした）
    try:
        import next_picks
        for p in next_picks.load():
            done.setdefault(M.compact(p["game"]), p["date"])
    except Exception:  # noqa: BLE001
        pass
    # 過去の毎日のコラムの主役（data/columns/YYYY-MM-DD.json の game）。2026-12-09 たろちんさん:
    # 紹介ツイートは「毎日のコラムで拾い切れなかったゲームを拾う枠」なので、コラムで取り上げたものは
    # 基本出さない。ただし人気が再燃して急上昇に入った・再度取り上げる理由があるときは候補にしてよい
    # （急上昇から来たものだけ、印を付けて候補に残す。ほかの理由は窓が判断する）
    col_done = {}
    for f in sorted(glob.glob(str(ROOT / "data/columns/20*.json"))):
        c = load(f[len(str(ROOT)) + 1:], {}) or {}
        if isinstance(c, dict) and c.get("game"):
            col_done[M.compact(c["game"])] = Path(f).stem
    rows, later, col_later = [], [], []
    for src, g, num in cands:
        if not g or g in seen or g == main:
            continue
        seen.add(g)
        cd = col_done.get(M.compact(g))
        if cd and src != "急上昇":
            col_later.append(f"- コラム済み（{cd[5:]}）{g}［{src}・{num}］")
            continue
        mark = done.get(M.compact(g))
        m = sm.get(g) if isinstance(sm.get(g), dict) else None
        appid = (m or {}).get("appid") or (ids.get(g) if isinstance(ids.get(g), int) else None)
        xs = (m or {}).get("公式X") or []
        x = "／".join(f"@{a.get('id') or a.get('handle') or a}（{a.get('どこから', '')}）" if isinstance(a, dict) else str(a) for a in xs) or "無し"
        link = (f"画像 https://hayarige.com/admin/media.html#app{appid}" if appid else "Steam無し")
        if mark:
            later.append(f"- ★紹介済み（{mark[5:]}）{g}［{src}・{num}］")
            continue
        again = f"★コラム済み（{cd[5:]}）だが急上昇に再び入った／" if cd else ""
        rows.append(f"- {again}{g}［{src}・{num}］ 公式X: {x}／{link}／{voices(g, leads)}")
    out += rows
    if col_later:
        out.append("前にコラムで取り上げたもの（候補にしない。再び取り上げる理由があるときだけ窓の判断で）:")
        out += col_later
    if later:
        out.append("もう紹介したもの（data/紹介ツイート.json。候補にしない）:")
        out += later


# ---------------------------------------------------------------- 4. コラムの材料
def section_column(out, leads, data, today):
    rc = leads.get("recent_columns") or []
    out.append("直近のコラム: " + "／".join(f"{c.get('date', '')[5:]} {c.get('game')}" for c in rc[:7]))
    # ★コラムの候補（2027-01-02 たろちんさん「いま伸びてるゲームかいま盛り上がってる企画から選ぶ。
    #   場合によってはツギクルゲームの候補のものをコラムにするのもあり」）
    hot = data.get("hot2") or []
    if hot:
        out.append("いま伸びてるゲーム（コラムの候補。新作・じわじわを優先）: " + "／".join(
            f"[{h.get('label')}] {h.get('game')}"
            + (f" 新顔{h['jiwa']['fresh']}人" if h.get("jiwa") else f" ×{h.get('growth')}・{h.get('channels')}人")
            for h in hot))
    kk = data.get("kikaku") or []
    if kk:
        out.append("いま盛り上がってる企画（コラムの候補）: " + "／".join(
            f"{k.get('name')}（{k.get('ch')}人・{k.get('v')}本" + (f"・{'／'.join(k.get('games') or [])}" if k.get("games") else "") + "）"
            for k in kk))
    try:
        import next_picks
        picked = {p.get("game") for p in next_picks.load()}
        back = [h.get("game") for h in hot if h.get("game") in picked]
        if back:
            out.append("★ツギクルゲームで紹介したものが、いま伸びてるゲームに入っている（コラムの候補）: " + "／".join(back))
    except Exception:
        pass
    for h in leads.get("hot_facts") or []:
        out.append(f"- {h.get('game')}: {h.get('channels')}ch・{h.get('videos')}本・ふだんの{h.get('growth')}倍"
                   + (f"（{', '.join(h.get('genres') or [])} {h.get('year') or ''}）" if h.get('genres') or h.get('year') else ""))
    ev = (leads.get("leads") or {}).get("events") or []
    for e in ev[:5]:
        out.append(f"- タグ {e.get('tag')}: {len(e.get('channels') or [])}ch")
    ac = leads.get("答え合わせ") or []
    out.append("答え合わせの候補: " + (json.dumps(ac, ensure_ascii=False)[:400] if ac else "無し"))


# ---------------------------------------------------------------- 個別のコマンド
def cmd_grok(name, leads, today):
    al = load("data/aliases.json", {}) or {}
    disp = load("data/display_names.json", {}) or {}
    canon = next((k for k, v in disp.items() if v == name), name)
    alts = [a for a in al.get(canon, []) + al.get(name, []) if a != name][:4]
    tags = sorted({m.group(0) for t in ((leads.get("all_titles") or {}).get(name) or [])
                   for m in re.finditer(r"[#＃][^\s#＃【】\[\]()（）]+", t)})[:4]
    start = today - dt.timedelta(days=3)  # 「今日の3日前〜今日」（2026-12-05 たろちんさん）
    print(f"""次のゲームについて、Xの投稿を調べて教えてください。記事を書くための材料集めです。

ゲーム: 『{name}』（別の書き方: {'・'.join(alts + tags) or '［無ければ消す］'}）
どんなゲームか: ［1文。hot_facts の genres・year と、公式ストアで確かめたことだけ］
調べる期間: {start.month}月{start.day}日〜{today.month}月{today.day}日の投稿（日本語の投稿を中心に）
いま起きていること: YouTubeのゲーム配信で急に増えている

知りたいのは「どこが、どんな風にウケているのか」です。
次の見出しのとおりに、日本語で答えてください。

【ひとことで】何がウケているのかを1〜2文で。
【ウケているところ】多い順に3〜5個。それぞれ「どこが」「どんな風に」を具体的に。
  場面・キャラクター・セリフ・仕組みの名前が投稿に出ていれば、それも。
【配信への反応】このゲームの配信や切り抜きを見た人が、何に反応しているか。
  特定の場面や配信者の名前が挙がっていれば、それも。
【不満・批判】あれば具体的に。無ければ「見当たらない」と書く。
【賛否の割合】ざっくりで。例: 好意的8割・否定的1割・その他1割。
【そのままの言葉】投稿で実際に使われている、印象に残る言い回しを5〜10個。
  必ず原文のまま（言い換えない・つなげない）。それぞれ投稿のURLを付ける。
【読んだ量】読んだ投稿のだいたいの数。少なかったらそう書く。

守ってほしいこと:
・実際の投稿に書かれていることだけを答える。推測には「推測ですが」と断る。
・投稿が少なくて傾向が言えないときは、無理にまとめず「少なくて分からない」と書く。
・発売日・売上・アップデートなどの事実は、確かめられなければ「未確認」と付ける。
・記事の文章は書かなくてよい。材料だけでよい。""")
    print("\n# 窓が直すところ: ［どんなゲームか］。期間は基本「今日の3日前〜今日」（発売1週間以内ならその日から）。"
          "企画・大会の回は「いま起きていること」に企画名を入れ、別の書き方はその日の題の綴りから選び直す。"
          "YouTubeから取ったもの（配信タイトル・チャンネル名・本数）は書かない。")


def cmd_first(name):
    """「初めて」と書く前の数え上げ（コラム 7章の 2）。上位30（site/d）と全ゲーム（game_days）。"""
    top = []
    for p in sorted(glob.glob(str(ROOT / "site/d/*/index.html"))):
        h = open(p, encoding="utf-8").read()
        try:
            i = h.index("const DATA = ") + len("const DATA = ")
            d, _ = json.JSONDecoder().raw_decode(h[i:])
        except ValueError:
            continue
        if any(r.get("game") == name for r in d.get("ranking") or []):
            top.append(Path(p).parent.name)
    gd = load("data/game_days.json", {}) or {}
    days = sorted(d for d, g in gd.items() if isinstance(g, dict) and name in g)
    print(f"『{name}』上位30に入った日: {len(top)}日 {top[:3]}…{top[-3:]}")
    print(f"『{name}』game_days に出た日: {len(days)}日（最初 {days[0] if days else '—'}／最後 {days[-1] if days else '—'}）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--grok")
    ap.add_argument("--word")
    ap.add_argument("--first")
    ap.add_argument("--today", help="試すとき用 YYYY-MM-DD")
    a = ap.parse_args()
    today = dt.date.fromisoformat(a.today) if a.today else today_jst()
    data = load("site/data.json", {}) or {}
    leads = load("site/leads.json", {}) or {}
    if a.grok:
        return cmd_grok(a.grok, leads, today)
    if a.first:
        return cmd_first(a.first)
    if a.word:
        r = recount(a.word)
        got, in_alias = catalogue_lookup(a.word)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        print("カタログ:", got, "／aliases.json:", in_alias or "無し", "／miss_blocklist:", blocked(a.word))
        return

    out = [f"# 朝の下ごしらえ {today}（scripts/morning.py）", "", "## 1. 状態"]
    section_status(out, data, today)
    section_moves(out, data, today)
    out += ["", "## 2. 辞書の穴（数え直し済み。裏取り・急ぎの判断は窓）"]
    section_misses(out, leads, data, today)
    out.append("")
    section_rising_check(out, data)
    section_overmatch(out, data)
    out += ["", "## 3. 紹介ツイートの材料（今日のコラムの主役は除いた。大作・常連を外すのは窓）"]
    section_tweet(out, data, leads, today)
    out += ["", "## 4. コラムの材料"]
    section_column(out, leads, data, today)
    print("\n".join(out))


if __name__ == "__main__":
    main()
