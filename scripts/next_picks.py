#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""「次に流行るかもしれないゲーム」をサイトに出すための読み出し（2026-12-23）。

> 最近ちょくちょくやっているツイート施策の「次に流行るかもしれないゲーム」を
> サイト上にも載せたい。今はツイートだけでやっているけどサイトにもアーカイブ的に
> ストックしておきたい。（2026-12-23 たろちんさん）

記録は data/紹介ツイート.json（朝の窓が、たろちんさんが投稿したものを書き足す）。
    {"2026-12-20": ["アビスの宝石職人"]}                         … 名前だけ（2026-12-22 まで）
    {"2026-12-24": [{"g": "表示名", "文": "ツイートの2段目"}]}     … 紹介文つき（2026-12-23〜）
どちらの形も読む。

出すところ（build_site.py）:
  トップ … 直近3本／毎日のコラムのページの下 … その日に紹介したもの
  /next/ … これまで全部／ゲーム別ページ … 紹介した日
「その後」は answer_check.py と同じ物差し（紹介した日に10ch未満 → 3〜21日後に8ch以上・割合3倍）。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, read_json  # noqa: E402
import answer_check as A  # noqa: E402


def load():
    """新しい順の [{"date", "game", "text"}]。"""
    raw = read_json(DATA / "紹介ツイート.json", {}) or {}
    out = []
    for d, items in raw.items():
        if not str(d)[:1].isdigit():
            continue
        for it in items or []:
            if isinstance(it, dict):
                g, t = str(it.get("g") or "").strip(), str(it.get("文") or "").strip()
                u = str(it.get("url") or "").strip()
            else:
                g, t, u = str(it).strip(), "", ""
            if g:
                out.append({"date": str(d), "game": g, "text": t, "url": u})
    out.sort(key=lambda x: x["date"], reverse=True)
    _site_names(out)
    return out


def _site_names(picks):
    """記録の名前（ツイートで書いた名前）を、サイトのゲーム名にそろえる（2026-12-27）。
    例: 記録「ドパガキファイナルフラッシュ」→ サイト「Dopagaki Final Flash」。
    そろえないとゲーム別ページとつながらない。記録そのものは書き換えない
    （Bluesky の投稿済みの鍵が記録の名前なので、書き換えると同じものをもう一度投稿してしまう）。"""
    slugs = read_json(DATA / "game_slugs.json", {}) or {}
    todo = [p for p in picks if p["game"] not in slugs]
    if not todo:
        return
    try:
        import match as M
        idx, disp = M.build_index(), M.load_display()
    except Exception:  # noqa: BLE001
        return
    for p in todo:
        g = M.extract(f"【{p['game']}】", idx, fallback=False)
        g = g[0] if isinstance(g, tuple) else g
        if g:
            name = disp.get(g, g)
            if name != p["game"]:
                p["record"] = p["game"]
                p["game"] = name


def with_after(picks=None):
    """各項目に "after"（伸びた日・チャンネル数・何日後）を足して返す。伸びていなければ None。"""
    picks = load() if picks is None else picks
    gd = read_json(DATA / "game_days.json", {}) or {}
    tot = {str(e.get("date")): int(e.get("channels") or 0)
           for e in (read_json(DATA / "archive_index.json", []) or [])}
    dn, inv = A._names()
    days = sorted(gd)
    for p in picks:
        p["after"] = None
        c0 = A._channels(gd, p["date"], p["game"], dn, inv)
        t0 = tot.get(p["date"]) or 0
        if c0 >= A.PICK_MAX_CH or not t0:
            continue
        hit = A.grew(p["game"], p["date"], max(c0, 1) / t0, gd, tot, days, dn, inv)
        if hit:
            p["after"] = {"日": hit[0], "チャンネル数": hit[1], "何日後": hit[3]}
    return picks


if __name__ == "__main__":
    for p in with_after():
        print(p["date"], p["game"], "|", p["text"][:30], "|", p["after"])
