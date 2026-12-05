#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""書いたコラムの「渡すもの」を1回で作る（確かめ・プレビュー・画像・投稿文）。

    python3 scripts/column_kit.py data/columns/2026-12-05.json

やること（今までの手順書 7章の 3〜4 と同じ。中身は既存のスクリプト）:
  1. check_column.py      … ❌は必ず直す。⚠️は必ず読む
  2. preview_column.py    … 本番と同じ見た目のプレビュー（/tmp/hayarige-preview-日付.html）
  3. make_card.py --png   … 手元の site/data.json の column に今のコラムを差し込んで画像と投稿文。
                            終わったら site/data.json は元に戻す（作業用の写しを汚さない。push はしない）
  4. 投稿文（site/tweet.txt）の中身と字数をそのまま出す（言い回しは変えない）

なぜ作ったか（2026-12-05 たろちんさん「使用量を減らす」）
------------------------------------------------------
毎朝、data.json への差し込みをその場で書いて、3本のスクリプトを順に回していた。
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(args):
    r = subprocess.run([sys.executable] + args, cwd=ROOT, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cpath = Path(sys.argv[1])
    day = cpath.stem
    print("■ 1. check_column")
    code, out = run(["scripts/check_column.py", str(cpath)])
    print(out)
    print("\n■ 2. プレビュー")
    code2, out2 = run(["scripts/preview_column.py", str(cpath)])
    print(out2)

    print("\n■ 3. 画像と投稿文（手元だけ）")
    sys.path.insert(0, str(ROOT / "scripts"))
    import io
    from contextlib import redirect_stdout
    with redirect_stdout(io.StringIO()):
        from build_site import enrich_column
    dpath = ROOT / "site/data.json"
    backup = dpath.with_suffix(".json.kitbak")
    shutil.copy2(dpath, backup)
    try:
        data = json.load(open(dpath, encoding="utf-8"))
        col = json.load(open(cpath, encoding="utf-8"))
        col.setdefault("date", day)
        enrich_column(col, data.get("ranking") or [])
        data["column"] = col
        json.dump(data, open(dpath, "w", encoding="utf-8"), ensure_ascii=False)
        import time
        t0 = time.time()
        code3, out3 = run(["scripts/make_card.py", "--png"])
        print(out3[-1500:])
        png = ROOT / "site/card.png"
        prev = ROOT / "site/card_preview.png"
        if png.exists() and png.stat().st_mtime >= t0:
            print(f"画像: {png}")
        elif prev.exists() and prev.stat().st_mtime >= t0:
            print(f"画像（仮）: {prev} … 配置を見るための仮の画像です。投稿用はコラムを反映したあと https://hayarige.com/card.png に出ます")
    finally:
        shutil.move(backup, dpath)

    print("\n■ 4. 投稿文（site/tweet.txt。このまま貼る）")
    tw = ROOT / "site/tweet.txt"
    if tw.exists():
        t = tw.read_text(encoding="utf-8")
        print(t)
        try:
            from make_card import x_weight
            w = x_weight(t)
            print(f"\n（Xの数え方で {w}/280" + ("　⚠️280を超えている。見出しを短くして作り直す" if w > 280 else "") + "）")
        except Exception:
            pass
    print("\n※ カードの中身（急上昇など）は前回の更新のときのものです")
    return 1 if code else 0


if __name__ == "__main__":
    sys.exit(main())
