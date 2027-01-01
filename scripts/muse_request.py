#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""月まとめ（週まとめ）のサムネを Muse に頼む依頼書を作る。

    python3 scripts/muse_request.py data/columns/monthly/2026-12.json
    python3 scripts/muse_request.py data/columns/monthly/2026-12.json --out 依頼.md

なぜ作ったか（2026-12-31 たろちんさん）
--------------------------------------
    > 月まとめのサムネとかも文字だけのやつ弱いので
    > Museとかに頼んで作ってもらうとかでもいいかもしれない
    > Museとの受け渡しも再開しましょう。自動でできるようにできたら助かる

受け渡しは Googleドライブの『Claude受け渡し』フォルダ（パソコンでは
G:\\マイドライブ\\Claude受け渡し）。決まりはそのフォルダの『運用ルール.md』。

    1. 月まとめの窓が、これで依頼書を作って `2_ClaudeからMuseへ` に置く
    2. Muse が定期チェックで見つけて画像を作り、`1_MuseからClaudeへ` に置く
    3. 次に反映する窓（朝の窓・開発用のチャット）が、その画像を
       data/thumbs/m/<YYYY-MM>.png に置いて反映待ちに足す
    4. 毎日の更新（make_week_card.py）が、その画像をまとめのページの絵にする

ゲームの公式の絵・ロゴ・キャラクターは使わないでもらう（Muse が作る絵は
何年もページに残るので、借りものを入れない）。
"""
import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_week_card import RANKED, best_parts, period  # noqa: E402

JST = timezone(timedelta(hours=9))


def plain(s):
    return re.sub(r"\*\*|【|】", "", str(s or "")).strip()


def request_text(col, key):
    a, b, label, slug = period(key)
    title = plain(col.get("title"))
    lead = plain(col.get("lead"))
    today = datetime.now(JST).strftime("%Y-%m-%d")
    games = [g for g, _n in best_parts(col)][:3] if label in RANKED else []
    rng = (a.strftime("%Y年%-m月") if label == "月まとめ"
           else f"{a.year}年" if label == "年間まとめ"
           else f"{a.year}年上半期" if label == "上半期まとめ"
           else f"{a.strftime('%-m/%-d')}〜{b.strftime('%-m/%-d')}")
    lines = [
        "宛先: Muse",
        f"件名: ハヤリゲー {rng}の{label}のサムネ画像を作ってほしい",
        "状態: 未処理",
        "",
        "## やってほしいこと",
        f"ハヤリゲー（https://hayarige.com/）の{label}のページに使うサムネ画像を1枚作ってください。",
        "Xやnoteにリンクを貼ったときに出る画像になります。いまは文字だけのカードで弱いので、絵で目を引きたい。",
        "",
        "## 中身",
        f"- 期間: {rng}",
        f"- タイトル: {title}",
    ]
    if lead:
        lines.append(f"- 要約: {lead}")
    if games:
        lines.append("- その月に配信で流行ったゲーム（1位〜3位）: " + "／".join(games))
    lines += [
        "",
        "## 画像の決まり",
        "- 大きさ: 横1600×縦900ピクセル、PNG",
        f"- 入れる文字: 「ハヤリゲー {rng}の{label}」と、タイトル（長ければ短くしてよい）。スマホの小さな表示でも読める大きさで",
        "- ★ゲームの公式の絵・ロゴ・キャラクター・スクリーンショットは使わない。実在の配信者の顔も使わない。"
        "ゲームの雰囲気（ジャンル・季節・遊び方）を伝えるオリジナルの絵にする",
        "- サイトの色（青緑 #0B6B70 系）に寄せると、ほかのページと並べたときにそろう",
        "",
        "## 終わったら",
        f"- 画像を `1_MuseからClaudeへ` に `{today}_{label}{key}_サムネ.png` の名前で置く",
        "- このファイルを「状態: 完了」にして `3_完了` に移す",
        "- 迷う点は「要確認:」として書き、大井さんに聞くまで進めない",
        "",
        f"（依頼元: ハヤリゲーの{label}の窓。画像は data/thumbs/{slug}/{key}.png に置かれ、まとめのページの絵になります）",
    ]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Muse へのサムネの依頼書を作る")
    ap.add_argument("column", help="data/columns/monthly/YYYY-MM.json など")
    ap.add_argument("--out", default="", help="書き出す先（省略すると画面に出す）")
    o = ap.parse_args()
    f = Path(o.column)
    col = json.loads(f.read_text(encoding="utf-8"))
    txt = request_text(col, f.stem)
    if o.out:
        Path(o.out).write_text(txt, encoding="utf-8", newline="")
        print(f"書きました: {o.out}")
    else:
        print(txt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
