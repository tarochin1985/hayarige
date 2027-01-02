#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""トップの「いま伸びてるゲーム」（2027-01-02〜）。

なぜ作ったか
------------
ハヤリゲーの看板は「次に流行るゲーム」なのに、トップで目に入るのはマイクラ・Apex が並ぶ
「みんなが遊んでるゲーム」だった（ブィレーダーとの比べ、Muse の読み）。そこで主役を
「いま伸びてるゲーム」に替え、ランキングは「いつもの顔ぶれ」として下に回した。

たろちんさん（2027-01-02）:
> 新作ウォッチにいるNowloadingが終わらないとか最後のエレベーターみたいなのが体感としては
> ここ数週間じわじわ流行ってるなあと感じる。…毎日色んな配信者がかわるがわる遊んでいく
> 単発ゲームみたいなのはもっと拾いたい
> 古いゲームがじわじわに入ってくるのは避けたいかも。それはどっちかというと「再び注目」みたいな枠

札は4つ:
  new   新作・発売○日   … 発売から60日以内（増えている／発売14日以内で減っていない）
  soon  発売前           … 発売前なのに配信がある
  jiwa  じわじわ         … 毎日ちがう人が遊んで広がっている、新しいゲーム（下の JIWA_*）
  back  再び注目         … 古いゲームが跳ねた
  up    急上昇           … 発売日が分からず、このサイトに出て14日以内（新しいとも古いとも言わない）

「じわじわ」は日ごとの「ゲーム→配信したチャンネル」（data/game_ch/YYYY-MM-DD.json）から
14日間で**初めて遊んだ人**を数える。倍率は毎日「ふだんと同じ」なので急上昇では拾えないが、
新しい人が入り続けているゲーム（恐応研式・NowLoading・最後のエレベーター）が浮く。
定番（マイクラ・GTA5）は新顔の割合が1割を切るので自然に落ちる。
"""
import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GAME_CH = ROOT / "data" / "game_ch"
KEEP_DAYS = 40            # これより古いチャンネルの記録は消す（data/daily と同じく30日＋余裕）

SLOTS = 9                 # 並べる枚数（1枚目は大きいカード。3列で 2+1 / 3 / 3 にそろう）
JIWA_SLOTS = 3
JIWA_WIN = 14             # 見る日数
JIWA_MIN_DAYS = 10        # そのうち出ていた日
JIWA_MIN_FRESH = 20       # 14日で初めて遊んだ人
JIWA_MIN_FRESH7 = 10      # 直近7日で初めて遊んだ人（終わりかけを外す）
JIWA_MIN_RATIO = 0.2      # のべ人数のうち新しい人の割合
JIWA_NEW_DAYS = 120       # 「新しいゲーム」＝発売から120日以内
JIWA_FIRST_DAYS = 60      # 発売日が分からなければ、このサイトに初めて出てから60日以内
NEW_DAYS = 60
BOOST = {"new": 1.6, "soon": 1.6, "up": 1.3, "back": 0.8}


def short(cid):
    return str(cid or "")[-8:]


def save_game_ch(day, games):
    """その日のゲーム別チャンネル（tally の結果）を残す。名前は辞書の正式名。"""
    GAME_CH.mkdir(parents=True, exist_ok=True)
    out = {g: sorted({short(c) for c in e["channels"] if c}) for g, e in games.items()
           if e.get("channels")}
    (GAME_CH / f"{day}.json").write_text(
        json.dumps({"date": day, "games": out}, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8")
    # 古いものを消す
    lim = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    for f in GAME_CH.glob("*.json"):
        if f.stem < lim:
            f.unlink()


def has_game_ch(day):
    return (GAME_CH / f"{day}.json").exists()


def jiwa_stats(today_str):
    """ゲームの正式名 → {fresh, fresh7, days, daily, ratio}。記録が足りなければ空。"""
    files = sorted(f for f in GAME_CH.glob("*.json") if f.stem <= today_str)
    if len(files) < JIWA_WIN:
        return {}
    win, before = files[-JIWA_WIN:], files[:-JIWA_WIN]
    seen = {}
    for f in before:
        for g, chs in json.loads(f.read_text(encoding="utf-8"))["games"].items():
            seen.setdefault(g, set()).update(chs)
    fresh, fresh7, act, tot = {}, {}, {}, {}
    for i, f in enumerate(win):
        for g, chs in json.loads(f.read_text(encoding="utf-8"))["games"].items():
            chs = set(chs)
            s = seen.setdefault(g, set())
            nf = len(chs - s)
            s |= chs
            fresh[g] = fresh.get(g, 0) + nf
            if i >= JIWA_WIN - 7:
                fresh7[g] = fresh7.get(g, 0) + nf
            act[g] = act.get(g, 0) + 1
            tot[g] = tot.get(g, 0) + len(chs)
    out = {}
    for g, n in fresh.items():
        if act[g] < JIWA_MIN_DAYS or n < JIWA_MIN_FRESH or fresh7.get(g, 0) < JIWA_MIN_FRESH7:
            continue
        ratio = n / max(1, tot[g])
        if ratio < JIWA_MIN_RATIO:
            continue
        out[g] = {"fresh": n, "fresh7": fresh7.get(g, 0), "days": act[g],
                  "daily": round(tot[g] / act[g]), "ratio": round(ratio, 2)}
    return out


def _date(s):
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def pick(rows, rising, today_str, first, release):
    """いま伸びてるゲーム。rows・rising は build_site の行（そのまま札を足して返す）。
    first: 表示名/正式名 → このサイトに初めて出た日。release: 正式名/表示名 → 発売日。"""
    today = _date(today_str)

    def rel(r):
        v = release.get(r.get("canonical") or "") or release.get(r.get("game") or "")
        if not v:
            return None
        if str(v).startswith("未発売"):
            return "soon"
        return _date(v)

    def first_of(r):
        return _date(first.get(r.get("game") or "") or first.get(r.get("canonical") or "") or "")

    def kind(r):
        d = rel(r)
        if d == "soon" or (isinstance(d, date) and d > today):
            return "soon", "発売前"
        if isinstance(d, date) and (today - d).days <= NEW_DAYS:
            n = (today - d).days
            return "new", (f"新作・発売{n}日" if n else "新作・今日発売")
        if d is None:
            f = first_of(r)
            if f and (today - f).days <= 14:
                return "up", "急上昇"
        return "back", "再び注目"

    def newish(r):
        d = rel(r)
        if isinstance(d, date):
            return (today - d).days <= JIWA_NEW_DAYS
        if d == "soon":
            return True
        f = first_of(r)
        return bool(f) and (today - f).days <= JIWA_FIRST_DAYS

    cand = {}
    for r in rising or []:
        cand[r["game"]] = r
    for r in rows:
        d = rel(r)
        g = r.get("growth") or 0
        ch = r.get("channels") or 0
        if isinstance(d, date) and 0 <= (today - d).days <= NEW_DAYS and ch >= 5 and (
                g >= 1.2 or ((today - d).days <= 14 and g >= 0.9)):
            cand.setdefault(r["game"], r)
        elif d == "soon" and ch >= 3:
            cand.setdefault(r["game"], r)

    def score(r):
        k = kind(r)[0]
        return math.log2(1 + (r.get("channels") or 0)) * max(1.5, min(r.get("growth") or 1, 8)) * BOOST[k]

    js = jiwa_stats(today_str)
    jw = []
    for r in rows:
        j = js.get(r.get("canonical") or r["game"]) or js.get(r["game"])
        if not j or r["game"] in cand or not newish(r):
            continue
        jw.append(dict(r, jiwa=j))
    jw.sort(key=lambda r: -r["jiwa"]["fresh7"] / max(1, r["jiwa"]["daily"]))
    jw = jw[:JIWA_SLOTS]

    hot = sorted(cand.values(), key=lambda r: -score(r))[:SLOTS - len(jw)]
    hot = [dict(r, kind=kind(r)[0], label=kind(r)[1]) for r in hot]
    for i, r in enumerate(jw):       # 2・5・8枚目に差し込む（かたまらないように）
        hot.insert(min(len(hot), 1 + i * 3), dict(r, kind="jiwa", label="じわじわ"))
    return hot


def label_for(game, hot, rows, today_str, first, release):
    """コラムの札（PICK UP のかわり）。いま伸びてるゲームにあればその札、無ければ同じ決め方で。"""
    for r in hot:
        if r["game"] == game or r.get("canonical") == game:
            return r["kind"], r["label"]
    for r in rows:
        if r["game"] == game or r.get("canonical") == game:
            one = pick([r], [r], today_str, first, release)
            if one:
                return one[0]["kind"], one[0]["label"]
    return None
