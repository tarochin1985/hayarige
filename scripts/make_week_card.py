#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""週まとめ・月まとめのコラムから、Xに貼る画像（1600×900）と投稿文を作る。

    python3 scripts/make_week_card.py data/columns/weekly/2026-09-14.json --png
    python3 scripts/make_week_card.py data/columns/monthly/2026-09.json --png

**週と月のどちらでも同じこれを使う**（2026-10-01に月も通した）。
ファイル名で見分ける。`2026-09-14` なら週、`2026-09` なら月。
中身の形も、出す3行も、両方いっしょ。名前は week のままだが、
片方だけ別のプログラムにすると見た目がすぐ食い違うので1本にしてある。

なぜ毎日のカード（make_card.py）と別なのか（2026-09-28 たろちんさん）
--------------------------------------------------------------------
週まとめは400〜700字ある。毎日のコラムと同じ型で作ると、本文が小さくなって
タイムラインでは読めない。たろちんさんの指示:

> 週まとめコラムは文章量が多いので全てをカードにすることはしない。
> 毎日サイトにのせている3行サマリーのようなものでよい。
> メインのトピックスを強調しつつ、スペースがあれば1行程度で説明。
> 下部に「こんなこともありました」として、その他の出来事を2行ほど。

なので**3行しか載せない。**
  見出し … いちばん大きく、色も変える
  その説明 … 50〜100字。何が起きたのかは、ここを読めば分かるようにする
  「こんなこともありました」 … その他の出来事を2行

配信のサムネイルは**2026-10-14に入れた**（たろちんさん）。ただし置き場所を
2つに分けてある。**ここを崩さないこと。**

    site/w/<key>/card.png   … アーカイブ。**サムネイル無し。** 何年も残る
    site/card_w.png         … 投稿用。**サムネイル入り。** いちばん新しい週まとめ
    site/card_m.png         … 同じく、いちばん新しい月まとめ

分けた理由は、YouTubeの開発者ポリシー III.E.4d が「YouTubeから取ったものを
30日を超えて持たない」と定めていること。アーカイブのカードに焼き込むと、
その画像が何年も残る。2026-10-14のコンプライアンス審査で
「YouTubeから取ったものは30日で全部消している」と回答した直後でもある。
投稿用の2枚は build_site.py が30日で消し、**30日を過ぎた期間のぶんは
作り直さない**ので、残り続けることがない。

なお**サムネイル入りは手元では作れない。** Claudeの作業環境からは
i.ytimg.com に出られないので、出るのはActionsの中（--site）だけ。
手元で `--png` を回したときはサムネイル無しで出て、その旨を画面に出す
（毎日のカードが手元で card_preview.png にしかならないのと同じ事情）。

JSONに足す欄
------------
    "card": {
      "sub":  "見出しの中身を説明する文。50〜100字。2〜3行になる",
      "also": ["ほかの出来事（20〜44字）", "もう1つ"]   ← 週まとめ
      "best": [{"g": "1位のゲーム名", "n": "ひとこと"},  ← 月まとめ
               {"g": "2位", "n": "…"}, {"g": "3位", "n": "…"}],
      "pics": [{"u": "https://www.youtube.com/watch?v=…", "by": "チャンネル名"}]
    }

`pics` は投稿用のカードに並べる配信のサムネイル（最大3枚）。省いてよく、
省いたときは `hero` と `sources` の中のYouTubeの動画URLから拾う。
**`by`（誰の配信か）が無いものは使わない。**

省いてもよい。sub が無ければ lead の1文目を使い、also が無ければ
「こんなこともありました」の枠ごと出さない（そのぶん見出しが大きくなる）。
この欄はカードと投稿文だけに使う。サイトの本文には出ない。

月まとめだけ、札の形が違う（2026-10-01 たろちんさん）
----------------------------------------------------
> 月まとめのツイート用カードは週まとめと少し作り方を変えて
> 「今月のハヤリゲーベスト3」とかにしたらどうだろう。1位は大きめに表示、
> コラムの見出しと要約もそのまま使いつつ、今の「こんなこともありました」の
> ポジションに2位と3位を配置する。

月まとめは**今月伸びたゲーム3本**が記事の骨で、見出しも要約もその1位の話に
なっている。だから札も順位表の形にする。週まとめは「出来事」を書くもので
順位が無いので、こちらは今までの3行の形のまま（軸が違うから形も違う）。

    1位 … ゲーム名を大きく＋コラムの見出し＋要約（sub）
    2位 3位 … 「こんなこともありました」があった場所に、横並びで

`card.best` が無ければ `sections` の小見出し（「1位 ◯◯」）から名前を拾う。
それも無ければ週まとめと同じ形で出る（落ちはしない）。
"""
import argparse
import hashlib
import json
import re
import sys
import tempfile
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_site import KEEP_DAYS, POINT  # noqa: E402
from common import DATA, JST, log, read_json, write_json  # noqa: E402
from make_card import (THEMES, e, font_link, ico, site_url,  # noqa: E402
                       theme_css, x_weight)

FIT_WAIT = 20000      # 文字を詰め終わる合図を待つ上限（ミリ秒）
SUB_MIN, SUB_MAX = 45, 105
#                     見出しの下に置く説明の長さ（字）。目安は50〜100。
#                     1行では足りないので2〜3行使う。短いと札が寂しく、
#                     長いと「こんなこともありました」を押し出す
ALSO_MAX = 44         # 「こんなこともありました」1行の上限（字）。
                      # ここを超えると画像のほうで2行に折り返す。
                      # ※ 投稿文に2行とも載るかどうかは別で、見出しの長さ次第。
                      #   入らないぶんは tweet_text が後ろから落として、
                      #   「何字詰めれば両方載るか」を画面に出す（2026-10-01）
ALSO_N = 3            # 並べられる行数の上限。投稿文に収まるのはふつう2行まで
BEST_NOTE_MAX = 30    # 月まとめの2位・3位につけるひとことの上限（字）。
                      # 2つ横並びなので、長いと2行になって札の下がつまる
BEST_LABEL = "今月のハヤリゲー ベスト3"
NEW_LABEL = "今月の新顔"   # 右の欄の札（2026-11-01 たろちんさん）
CTA = "👇詳しくはサイトで"
#   投稿文でURLの前に置く1行（2026-10-01 たろちんさん）。週も月も同じ。
#   まとめは400〜700字あって、カードに載るのはそのうちの3行だけ。
#   URLだけ貼っても「続きがある」と伝わらないので、ここで誘導する。

BOLT = ico('<path d="M13 2L4 14h7l-1 8 9-12h-7l1-8z"/>')
PLUS = ico('<path d="M12 5v14M5 12h14"/>')

CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{width:1600px;height:900px;overflow:hidden;color:var(--ink);background:%(bg)s;
  font-family:%(textfont)s;padding:34px 44px 30px;display:flex;flex-direction:column;gap:20px}

header{display:flex;align-items:center;gap:16px;flex:none}
header img{width:48px;height:48px;object-fit:contain}
header .nm{font-family:%(titlefont)s;font-weight:%(titleweight)s;font-size:28px;color:var(--ink)}
header .tag{font-size:15px;color:var(--ink2);font-weight:700}
header .meta{margin-left:auto;text-align:right}
header .d{font-family:"Roboto Mono",monospace;font-size:27px;font-weight:700;
  color:var(--accent);line-height:1}
header .c{font-size:13px;color:var(--ink2);margin-top:6px;font-weight:700}

/* 札は1枚。3行を「並んだもの」として読ませたいので、
   主役だけ別の箱に入れる作りはやめた（2026-09-28 たろちんさん）。
     「見た目がアンバランス。『週まとめ』の文字は小さすぎるし、
       見出しは異様に大きすぎる。3行サマリーを普通に並べる感じで」
   強弱は大きさと色でつける。箱を分けてはつけない。 */
/* 札は高さいっぱい。ただし中身は space-evenly で散らす。
   下に寄せると真ん中に穴が空き、中身ぶんの高さにすると札が宙に浮く。
   どちらも試して、余りを均等に配ったこの形に落ち着いた。 */
.card{flex:1 1 auto;background:var(--card);border:1px solid var(--line);
  border-radius:20px;padding:30px 40px;display:flex;flex-direction:column;
  justify-content:space-evenly;min-height:0}
/* 「こんなこともありました」が無い日。散らす相手がいないので、
   まとめて真ん中に置く（space-evenly のままだと2つが上下に離れる） */
.card.solo{justify-content:center;gap:30px}
.eye{align-self:flex-start;display:inline-flex;align-items:center;gap:10px;
  font-family:%(titlefont)s;font-weight:%(titleweight)s;font-size:25px;color:var(--on);
  background:var(--hot);padding:10px 22px 10px 17px;border-radius:11px;flex:none}
.eye svg{width:22px;height:22px}

/* 1行目。主役だが、3行の並びから浮かない大きさにとどめる。
   書体の決まり（2026-10-01 たろちんさん）
   -----------------------------------------
   見出しに見出し用の書体（Dela Gothic One）を当てていたせいで、
   週まとめのカードだけ毎日のカードと字が違って見えていた。3枚でそろえる。

     見出し用の書体（Dela Gothic One）… **名前に使う。** サイト名・札・ゲーム名だけ
     本文用の書体（丸ゴシック）        … **文に使う。** 見出し900／説明700／一覧800

   毎日のカード（make_card.py）が前からこの分け方で、見出しは丸ゴシックの900。
   こちらだけ Dela だった。分け方のほうを毎日のカードに合わせた。 */
.hd{font-weight:900;
  font-size:62px;line-height:1.32;letter-spacing:-.02em;color:var(--hot);
  display:flex;gap:18px;align-items:flex-start;flex:0 1 auto;min-height:0;overflow:hidden}
.hd.short{font-size:70px}
.hd.long{font-size:53px}
.hd .pt{flex:none;width:.86em;height:.86em;margin-top:.3em;fill:currentColor}

/* 見出しの説明。見出しの字下げに合わせて、同じ塊に見えるようにする。
   50〜100字を置くので2〜3行になる（2026-09-28 たろちんさん）。
   ここが「何が起きたのか」を受け持つ本文にあたる。 */
.sub{margin-top:16px;padding-left:calc(.86em + 18px);font-size:27px;font-weight:700;
  line-height:1.72;color:var(--ink2);flex:0 1 auto;min-height:0;overflow:hidden}
.lead{flex:0 1 auto;min-height:0;min-width:0;display:flex;flex-direction:column}

/* 残りの2行。主役よりやや小さく、色は地の文のまま。
   上の余白は margin-top:auto が引き受けるので、行数が変わっても下端で揃う */
.also{padding-top:28px;border-top:1px solid var(--line);flex:none}
.also .lbl{font-size:20px;font-weight:900;color:var(--accent);
  display:flex;align-items:center;gap:9px}
.also .lbl svg{width:19px;height:19px}
.also ul{list-style:none;margin-top:16px;display:flex;flex-direction:column;gap:13px}
.also li{font-size:32px;font-weight:700;line-height:1.45;color:var(--sum);
  display:flex;gap:15px;align-items:flex-start}
.also li::before{content:"";flex:none;width:11px;height:11px;margin-top:.55em;
  border-radius:3px;background:var(--accent)}

/* ───────── ここから月まとめだけ（2026-10-01 たろちんさん） ─────────
   札を順位表にする。1位はゲーム名を大きく出し、その下にコラムの見出しと
   要約を置く。2位・3位は「こんなこともありました」があった場所へ横並び。
   `.card.best` は `.card.solo` より後に書く。どちらも2クラスぶんの強さなので、
   順番だけが勝ち負けを決める（入れ替えると真ん中寄せに戻って崩れる）。 */
.card.best{justify-content:space-between;gap:20px}
.card.best.solo{justify-content:center;gap:26px}   /* 2位・3位が無いとき */

/* ───────── 2段組み（2026-11-01 たろちんさん） ─────────
   > ベスト3はカードの左側に並べて、右側に「今月の新顔」の
   > トップ10ランキングをゲームタイトルのみの形でいいので並べたい。
   > トップ1の説明テキストはカードでは省いてしまってよい
   札の中を縦に割って、左にベスト3とサムネイル、右に新顔の10行を置く。
   `.card.best` 自身は flex-direction:column のままにしてある。
   そうしないと `.eye`（ベスト3の札）の置き場所が無くなるので、
   **1段目に札2つ、2段目に中身2つ**という形にした。
   右の欄が無い月（card.new を書かなかった月）は `.wide` が付いて、
   左が丸ごと横いっぱいになる。前の見た目にそのまま戻る。 */
/* 1段目（札）と2段目（中身）で、左右の切れ目をそろえる。
   同じ `flex:1 1 0` ＋ 同じ固定幅を両方に当てる。 */
.heads{flex:none;display:flex;gap:38px;align-items:center}
.heads .hl{flex:1 1 0;min-width:0;display:flex}
.heads .hr{flex:none;width:490px;padding-left:34px;display:flex}
.cols{flex:1 1 auto;min-height:0;display:flex;gap:38px}
.colL{flex:1 1 0;min-width:0;min-height:0;overflow:hidden;
  display:flex;flex-direction:column;justify-content:space-between}
.colL.wide{flex:1 1 100%%}
/* サムネイルの無い札（アーカイブに置くほう）。中身が2つしか無いので、
   space-between のままだと真ん中に大きな穴が空く。余りを均等に配る
   （`.card` が最初からそうしているのと同じ理由）。 */
.colL.nopics{justify-content:space-evenly}
/* 右の欄は幅を決め打ちにする。左は1位のゲーム名の長さで伸び縮みしてよいが、
   右は10行が同じ幅で並んでいないと順位表に見えない。 */
.colR{flex:none;width:490px;min-height:0;overflow:hidden;
  border-left:1px solid var(--line);padding-left:34px}
.eye.nwl{flex:none;background:transparent;color:var(--accent);
  box-shadow:inset 0 0 0 3px var(--accent);font-size:22px;padding:8px 20px 8px 15px}
.eye.nwl svg{width:19px;height:19px}
/* 新顔の10行。**ゲーム名だけ。** 数字を添えると右の欄が二重の順位表になって、
   左のベスト3とどちらを読めばよいか分からなくなる（たろちんさんの指示）。 */
/* 行間は決め打ち。**上下いっぱいに散らさない。**
   散らすと、5件しか無い月に1行ずつが画面の端まで離れて、順位表に見えなくなる。
   23pxで10行なら 10×30 + 9×28 = 552px で、欄（約560px）がちょうど埋まる。 */
.nw{list-style:none;display:flex;flex-direction:column;
  gap:28px;overflow:hidden}
.nw li{display:flex;gap:14px;align-items:baseline;min-width:0}
.nw .i{flex:none;width:34px;text-align:right;
  font-family:"Roboto Mono",monospace;font-weight:700;font-size:21px;color:var(--ink3)}
/* **1行で止める。** 2行になる行とならない行が混ざると、10行が階段に見えて
   順位表に読めなくなる。入らない名前は末尾を…にして、作るときに
   「通称にしてください」と画面へ出す（長さの見張りは main のほう）。 */
.nw .nm{font-weight:800;font-size:23px;line-height:1.3;color:var(--ink);
  min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
/* 上位3つだけ色を変える。10行が同じ濃さだと、どこから読むのか迷う */
.nw li:nth-child(-n+3) .nm{color:var(--sum)}

.one{display:flex;gap:22px;align-items:flex-start;min-width:0;
  flex:0 1 auto;min-height:0;overflow:hidden}

/* 順位の札。1位は塗り、2位・3位は線。
   「1位」と書かずに数字だけにしてある。隣に「ベスト3」と出ているので、
   位の字を3回くり返すと、そのぶんゲーム名に回せる幅が減る。 */
.rk{flex:none;display:flex;align-items:center;justify-content:center;
  font-family:%(titlefont)s;font-weight:%(titleweight)s;line-height:1;
  width:80px;height:80px;border-radius:23px;font-size:45px;margin-top:4px;
  background:var(--hot);color:var(--on)}
.rk.sm{width:50px;height:50px;border-radius:15px;font-size:27px;margin-top:2px;
  background:transparent;color:var(--accent);box-shadow:inset 0 0 0 3px var(--accent)}

/* 1位のゲーム名。『エースコンバット8 ウイングス・オブ・シーヴ』のような
   長い名前があるので、2行まで折り返して、はみ出したら末尾を…にする。
   overflow-wrap:anywhere が無いと、横並びの升目を外へ押し広げる
   （毎日のカードで起きたのと同じこと。2026-09-29） */
.g1{font-family:%(titlefont)s;font-weight:%(titleweight)s;font-size:74px;
  line-height:1.16;letter-spacing:-.01em;color:var(--hot)%(gamestroke)s;
  min-width:0;overflow-wrap:anywhere;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
/* 長い名前は最初から小さく始める。下の FIT は「画像からはみ出したら」しか
   縮めないので、2行で収まってしまう名前には効かない。それだと
   『エースコンバット8 ウイングス・オブ・シーヴ』が2行目に「ーヴ」だけ
   こぼれる形で確定してしまう。1行に入る大きさを先に当てておく。 */
.g1.long{font-size:62px}
.g1.xlong{font-size:52px}
.g1.xxlong{font-size:44px}
/* 2段組みにすると、1位のゲ名に使える幅が1400px → 840pxに減る（2026-11-01）。
   同じ階級のままだと、入ると思って置いた名前が2行に割れる。
   右の欄があるときだけ1段ずつ小さいほうを当てる（`g1_class` が決める）。 */
.g1.n1{font-size:58px}
.g1.n2{font-size:48px}
.g1.n3{font-size:40px}
.g1.n4{font-size:34px}

/* コラムの見出し。1位のゲーム名の下に来るので、ここでは主役を譲る。
   色は accent にして、ゲーム名（hot）と要約（ink2）の間をつなぐ。 */
.best .hd{margin-top:16px;font-size:39px;line-height:1.38;color:var(--accent);gap:14px}

/* 幅を切っている理由。札の中は1400pxあって、そのまま流すと1行が90字を超える。
   行の終わりから次の行の頭まで目が戻れなくなって、ぱっと読めない。
   1行45字くらいで折り返すと3行になり、空いていた下の余白もここが埋める。 */
.best .hd span{max-width:1200px}
.cols .best-hd{font-size:36px}
.cols .best-hd span{max-width:100%%}
/* 1位のゲーム名が小さく始まった月は、見出しも一緒に下げる。
   そうしないと**見出しのほうが大きくなって**、どちらが主役か分からなくなる
   （『トルネコの大冒険 ちょっとステキなリマスター』で起きた）。
   FIT は「はみ出したら」しか効かないので、ここで先に当てておく。 */
.g1.n2 ~ .best-hd{font-size:33px}
.g1.n3 ~ .best-hd{font-size:30px}
.g1.n4 ~ .best-hd{font-size:27px}
/* 2026-11-01、月まとめの札から説明文（.sub）を外した。
   **投稿文には今までどおり載る。** たろちんさんの指示。
     > トップ1の説明テキストはツイート文にのみ入れる形にして
     > カードでは省いてしまってよい
   この決まりがそのまま、10-31に出た「説明が切れる」件の直しにもなっている
   （置き場所が1行しか無いところに2行ぶん流し込んでいた）。
   週まとめの `.sub` は今までどおり。 */

.b23{flex:none;padding-top:22px;border-top:1px solid var(--line);
  display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:24px}
/* 2段組みのときは**縦に積む**（2026-11-01）。横並びのままだと2位・3位に
   使える幅が400pxまで落ちて、『ファイナルファンタジー レゾナンス』のような
   名前が2行に割れ、ひとことの行がそろわなくなる。縦なら幅がまるごと使える。
   1・2・3が上から順に並ぶので、ベスト3としてもこちらのほうが読みやすい。 */
.cols .b23{grid-template-columns:minmax(0,1fr);gap:18px}
.b23 .it{display:flex;gap:16px;align-items:flex-start;min-width:0}
.b23 .tx{min-width:0}
/* ゲーム名だが、毎日のカードの「ほかに伸びたゲーム」と同じ扱いにする
   （あちらも丸ゴシックの800）。Dela は1位のためにとっておく */
.b23 .nm{font-weight:800;font-size:30px;
  line-height:1.22;color:var(--ink);min-width:0;overflow-wrap:anywhere;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.b23 .nt{margin-top:8px;font-size:20px;font-weight:700;line-height:1.5;color:var(--ink2)}

/* 配信のサムネイル（2026-10-14 たろちんさん）
   > 週まとめ、月まとめのツイート用カードにも毎日のコラムと同様に
   > 配信のサムネを入れてください
   毎日のカード（make_card.py）と同じ作りにしてある。3枚並べるのは、
   1枚を大きく使うより**借りている度合いが下がる**から。
   出どころ（チャンネル名）は1枚ずつ必ず添える。
   .sm は、札が900pxからはみ出したときに FIT が付ける。 */
.pics{flex:none;padding-top:20px;display:flex;gap:16px}
.pics figure{width:232px;flex:none}
.pics.sm figure{width:170px}
.pics figure img{width:100%%;aspect-ratio:16/9;object-fit:cover;border-radius:10px;
  border:1px solid var(--line);display:block;background:var(--card)}
.pics figcaption{font-size:12px;color:var(--ink3);margin-top:6px;line-height:1.45;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:700}
.pics.sm figcaption{font-size:11px}
/* 月まとめは札の中身が多い（1位・見出し・説明・2位3位）ので、
   はじめから小さいほうで置く。 */
.best .pics{padding-top:18px}

footer{flex:none;display:flex;align-items:center;gap:20px}
.note{font-size:13px;color:var(--ink3);line-height:1.7;font-weight:700}
.url{margin-left:auto;font-family:"Roboto Mono",monospace;font-size:20px;font-weight:700;
  color:var(--on);background:var(--accent);border-radius:10px;padding:10px 19px;white-space:nowrap}
"""

PAGE = """<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<link rel="stylesheet" href="%(fontlink)s">
<style>:root{%(vars)s}
%(css)s</style></head><body>
<header>
  <img src="logo.svg" alt="">
  <span class="nm">ハヤリゲー</span>
  <span class="tag">「次に流行るゲーム」がわかるサイト</span>
  <div class="meta"><div class="d">%(range)s</div>
    <div class="c">%(counts)s</div></div>
</header>
%(card)s
<footer>
  <div class="note">%(note)s</div>
  <span class="url">%(url)s</span>
</footer>
<script>%(fit)s</script>
</body></html>
"""

# 見出しは10〜30字と幅がある。字数だけで大きさを決めると、
# 同じ字数でも漢字とカナで行数が変わって、はみ出す日が出る。
# 実際に描いてから1段ずつ縮める（毎日のカードと同じやり方）。
#
# 縮める順番は週と月で違う（STEPS_WEEK / STEPS_MONTH）。
# 先に書いたものから縮むので、**最後に書いたものがいちばん守られる。**
#   週 … 見出し → 要約。守るのは見出し（それが3行サマリーの1行目）
#   月 … 要約 → 2位3位の名前 → 見出し → 1位の名前。守るのは1位の名前
#        （「ベスト3」の札で、いちばん大きく出すと決めたところなので）
FIT = """
(function(){
  var steps=%(steps)s;
  function run(){
    // あふれ方が2通りある。
    //   (1) 札が画像（900px）からはみ出す
    //   (2) 札の中で .hd / .sub が潰されて、字が切れる
    // (2) は2026-10-14にサムネイルを足して出てきた。サムネイルは flex:none
    // なので、縮むのは隣の .hd と .sub のほう。あちらは overflow:hidden
    // なので**切れるだけで body は900pxのまま**で、(1) だけ見ていると
    // 「収まっている」と誤判定して、見出しの2行目が消えた画像ができる。
    // ★ 2026-10-31、月まとめで**ここが足りなかった。**
    //   `.sub` 自身の高さは正常なのに、**外側の箱が潰されて**字が切れていた。
    //   `.hd` と `.sub` だけを見ていたので「収まっている」と判定し、
    //   1段も縮めないまま、説明の2行目が切れた画像ができた。
    //   欄そのもの（`.colL` `.colR` `.nw`）も見る。あちらは overflow:hidden で
    //   行数の頭打ち（-webkit-line-clamp）が付いていないので、
    //   scrollHeight がそのまま「入りきらなかった高さ」になる。
    function clipped(){
      return [].slice.call(document.querySelectorAll(
                '.hd, .sub, .colL, .colR, .nw'))
        .some(function(n){ return n.scrollHeight > n.clientHeight + 1; });
    }
    function over(){ return document.body.scrollHeight > 901 || clipped(); }
    // 文字を縮める前に、まずサムネイルを小さくする。
    // 文は読むもの、サムネイルは雰囲気なので、削る順番はこちらが先。
    var pics=document.querySelector('.pics');
    if(pics && over()) pics.classList.add('sm');
    steps.forEach(function(st){
      var els=[].slice.call(document.querySelectorAll(st[0]));
      if(!els.length || !over()) return;
      // いま当たっている大きさより小さいところから始める（大きくはしない）
      var now=parseFloat(getComputedStyle(els[0]).fontSize);
      var sizes=st[1].filter(function(v){ return v<=now; });
      for(var i=0;i<sizes.length && over();i++)
        els.forEach(function(el){ el.style.fontSize=sizes[i]+'px'; });
    });
    window.__fit=true;
  }
  var ready=(document.fonts&&document.fonts.ready)||Promise.resolve();
  var giveup=new Promise(function(r){ setTimeout(r,6000); });
  Promise.race([ready,giveup]).then(run);
})();
"""

STEPS_WEEK = [[".hd", [70, 62, 56, 53, 48, 44, 40, 36]],
              [".sub", [27, 25, 23, 21, 19, 18]]]
# 月は2026-11-01に `.sub` が札から消えたので、代わりに右の「今月の新顔」が
# いちばん先に縮む。守る順番は変えていない（最後に書いた1位の名前がいちばん強い）。
STEPS_MONTH = [[".nw .nm", [23, 21, 19, 18, 17]],
               [".b23 .nm", [30, 28, 25, 23, 21]],
               [".best .hd", [39, 36, 33, 30, 27, 25, 23]],
               [".g1", [74, 66, 59, 53, 47, 42, 38]]]


RANKED = ("月まとめ", "年間まとめ", "上半期まとめ")   # 札が「ベスト3」の順位表になるもの


def span_word(a, label):
    """投稿文・札に出す期間の言い方。"""
    if label == "年間まとめ":
        return f"{a.year}年"
    if label == "上半期まとめ":
        return f"{a.year}年上半期"
    return f"{a.month}月"


def period(key):
    """ファイル名から (始まり, 終わり, 見出しの札, URLの一文字) を返す。

      2026-09-14 … 週まとめ。その月曜から日曜まで
      2026-09    … 月まとめ。その月の1日から末日まで
    """
    # ★年間・上半期（2027-01-01）。data/columns/yearly/2026.json・2027-H1.json。札は月まとめと同じ順位表
    if re.fullmatch(r"\d{4}", key):
        return datetime(int(key), 1, 1), datetime(int(key), 12, 31), "年間まとめ", "y"
    if re.fullmatch(r"\d{4}-H1", key):
        y = int(key[:4])
        return datetime(y, 1, 1), datetime(y, 6, 30), "上半期まとめ", "y"
    if re.fullmatch(r"\d{4}-\d{2}", key):
        a = datetime.strptime(key + "-01", "%Y-%m-%d")
        nxt = datetime(a.year + (a.month == 12), (a.month % 12) + 1, 1)
        return a, nxt - timedelta(days=1), "月まとめ", "m"
    a = datetime.strptime(key, "%Y-%m-%d")
    return a, a + timedelta(days=6), "週まとめ", "w"


def week_counts(a, b):
    """その期間、何日ぶん集計して、配信が何本あったか。
    data/archive_index.json（日ごとの集計結果）から数える。
    取れなければ空文字を返して、header の右下を出さない。"""
    arch = read_json(DATA / "archive_index.json", []) or []
    lo, hi = a.strftime("%Y-%m-%d"), b.strftime("%Y-%m-%d")
    days = [x for x in arch if lo <= str(x.get("date", "")) <= hi]
    if not days:
        return ""
    vids = sum(int(x.get("videos") or 0) for x in days)
    return f"{len(days)}日分を集計 ／ 配信 {vids:,}本"


def first_sentence(text):
    """lead の1文目。sub が書かれていないときの受け皿。"""
    t = re.split(r"(?<=[。！？])", str(text or "").strip())
    return (t[0] if t else "").strip()


def card_parts(col):
    """カードに載せる3行を取り出す。足りないぶんは埋めずに省く。"""
    card = col.get("card") or {}
    sub = str(card.get("sub") or "").strip() or first_sentence(col.get("lead"))
    also = [str(x).strip() for x in (card.get("also") or []) if str(x).strip()]
    # 本文の太字の目印（**ここ**）は、カードと投稿文には持ち込まない
    strip_b = lambda s: re.sub(r"\*\*(.+?)\*\*", r"\1", s)  # noqa: E731
    return strip_b(sub), [strip_b(x) for x in also[:ALSO_N]]


# ------------------------------------------------- 配信のサムネイル
# 2026-10-14 たろちんさん。毎日のカードには前から入っていた。
#
#   > 週まとめ、月まとめのツイート用カードにも毎日のコラムと同様に
#   > 配信のサムネを入れてください。カードを出力するURLは
#   > 毎日のコラムとは違うものになってかまいません
#
# ★**サムネイルを焼き込んだ画像は、アーカイブには置かない。**
#   site/w/<key>/card.png は一覧の受け皿として何年も残る。あそこに
#   YouTubeの画像を焼き込むと、**30日を超えて持ち続けることになる**
#   （開発者ポリシー III.E.4d）。2026-10-14のコンプライアンス審査で
#   「YouTubeから取ったものは30日で全部消している」と回答している。
#   サムネイル入りは site/card_w.png / site/card_m.png に置き、
#   30日で build_site.py が消す。**この分け方を崩さないこと。**
YT_ID = re.compile(r"(?:youtube\.com/watch\?v=|youtu\.be/|"
                   r"youtube\.com/live/|youtube\.com/shorts/)([\w-]{11})")


BY_PAREN = re.compile(r"[（(]([^（）()]{1,24})[）)]\s*$")


def channel_of(t):
    """出典の見出しから「誰の配信か」を取り出す。

    書き方が2通りある（どちらも実際のまとめで使われている）。

        風真いろは — 【#ホロドリ】昼釣り～仕事おわりの癒しのひと時～
        【#ホロ甲2026】最終回！こんこよ高校2026 3年目夏の甲子園！（博衣こより）

    どちらでもなければ**空を返す。** 当てずっぽうで入れない。
    出どころを間違えて書くくらいなら、その1枚を出さないほうがよい
    （2026-10-14。見出しをまるごとチャンネル名として出しかけた）。
    """
    t = str(t or "").strip()
    if " — " in t:
        head = t.split(" — ")[0].strip()
        return head if 0 < len(head) <= 24 else ""
    m = BY_PAREN.search(t)
    return m.group(1).strip() if m else ""


def pics_parts(col, key=""):
    """カードに並べる配信のサムネイルを、最大3枚まで集める。

    出どころの順（サイトの special_thumb と同じ考え方）
      1. card.pics … 書いた人が選んだ配信 [{"u": 動画URL, "by": チャンネル名}]
      2. hero      … まとめのページの見出し画像に使う配信
      3. sources   … 出典に混ざっているYouTubeの動画
      4. 月まとめだけ … 1位〜3位のゲームの代表的な配信（best_pics）

    **誰の配信か（by）が取れないものは入れない。** 画像だけ借りて
    出どころを書かないのは、このサイトではやらないことにしている。
    """
    out, seen = [], set()

    def add(u, by):
        m = YT_ID.search(str(u or ""))
        by = str(by or "").strip()
        if not m or not by or m.group(1) in seen:
            return
        seen.add(m.group(1))
        out.append({"th": f"https://i.ytimg.com/vi/{m.group(1)}/mqdefault.jpg",
                    "by": by})

    card = col.get("card") or {}
    for x in (card.get("pics") or []):
        if isinstance(x, dict):
            add(x.get("u"), x.get("by"))
    hero = col.get("hero") or {}
    if isinstance(hero, dict):
        add(hero.get("u"), hero.get("by"))
    for src in (col.get("sources") or []):
        if isinstance(src, dict):
            add(src.get("u"), channel_of(src.get("t")))
    if len(out) < 3 and key and period(key)[2] in RANKED:
        for x in best_pics(col, key):
            if x["th"] not in {y["th"] for y in out}:
                out.append(x)
    # **同じチャンネルの配信を2枚並べない。** 3枚にするのは「いろんな人が
    # 配信している」を見せるためなので、同じ人が並ぶと意味が薄くなる。
    # どうしても3枚に足りないときだけ、重複を許して埋める。
    picked, used = [], set()
    for x in out:
        if x["by"] in used:
            continue
        picked.append(x)
        used.add(x["by"])
        if len(picked) == 3:
            return picked
    for x in out:
        if x not in picked:
            picked.append(x)
            if len(picked) == 3:
                break
    return picked


def best_pics(col, key):
    """月まとめ用。1位〜3位のゲームそれぞれについて、**その月いちばん
    見られた配信**のサムネイルを1枚ずつ拾う。

    なぜ要るか（2026-10-14）
    ------------------------
    月まとめの出典はSteamや4Gamerで、**YouTubeの動画URLがほとんど無い。**
    2026-09のまとめは出典7本が全部プレスリリースで、sources から拾う作りでは
    1枚も出なかった。build_site.py の game_art が同じ問題に先にぶつかっていて、
    そちらは「1位のゲームの代表的な配信」を site/d から引いている。
    ここは**1位〜3位ぶんを1枚ずつ**引く（カードが順位表の形なので、
    3枚が1位・2位・3位に対応しているほうが読める）。

    site/d/<日>/index.html の `streams` は30日で外れるので、
    **古い月はここでも何も取れない。** それでよい（30日の約束と同じ線）。
    """
    import match as M
    site = Path(__file__).resolve().parent.parent / "site"
    if not (site / "d").is_dir():
        return []
    a, b, _label, _slug = period(key)
    names = [g for g, _n in best_parts(col)][:3]
    if not names:
        return []
    want = [M.compact(n) for n in names]
    best = [None] * len(want)          # (再生数, サムネイル, チャンネル名)
    for d in sorted((site / "d").iterdir()):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name):
            continue
        if not (a.strftime("%Y-%m-%d") <= d.name <= b.strftime("%Y-%m-%d")):
            continue
        try:
            h = (d / "index.html").read_text(encoding="utf-8")
            i = h.index("const DATA = ") + len("const DATA = ")
            obj, _ = json.JSONDecoder().raw_decode(h[i:])
        except (ValueError, OSError):
            continue
        for r in obj.get("ranking", []):
            g = M.compact(str(r.get("game", "")))
            if not g:
                continue
            # 小見出しが通称で書かれていることがあるので、どちらかが
            # もう片方を含んでいれば同じゲームとみなす（game_art と同じ）
            for j, w in enumerate(want):
                if not (g == w or w in g or g in w):
                    continue
                for st in (r.get("streams") or []):
                    if not st.get("th") or not st.get("c"):
                        continue
                    v = int(st.get("v") or 0)
                    if best[j] is None or v > best[j][0]:
                        best[j] = (v, st["th"], str(st["c"]))
    return [{"th": x[1], "by": x[2]} for x in best if x]


def pics_html(pics):
    """サムネイルの並び。空なら何も出さない（枠だけ残さない）。"""
    if not pics:
        return ""
    figs = "".join(f'<figure><img src="{e(x["th"])}" alt="">'
                   f'<figcaption>YouTube ／ {e(x["by"])}</figcaption></figure>'
                   for x in pics)
    return f'<div class="pics">{figs}</div>'


# ------------------------------------------------- 月まとめの1位〜3位
RANK_H = re.compile(r"^\s*([1-3１-３])\s*位[\s　:：]*(.+?)\s*$")


def best_parts(col):
    """月まとめの1位〜3位を [(名前, ひとこと), …] で返す。無ければ空。

    まず `card.best` を見る。書き方は次のどちらでもよい。
        "best": ["トルネコの大冒険", "鬼武者 Way of the Sword", "モンスト"]
        "best": [{"g": "トルネコの大冒険", "n": "9月30日に22人"}, …]

    書き忘れたときは `sections` の小見出し（「1位 ◯◯」）から名前を拾う。
    こちらが**必ず先に書かれている**ので、`card.best` は名前を短く言い換えたい
    ときと、2位・3位にひとことを足したいときだけ書けばよい。
    1位の "n" は使わない（1位の説明は見出しと要約が受け持つ）。
    """
    out = []
    for x in (col.get("card") or {}).get("best") or []:
        if isinstance(x, dict):
            g, n = str(x.get("g") or "").strip(), str(x.get("n") or "").strip()
        else:
            g, n = str(x or "").strip(), ""
        if g:
            out.append((g, n))
    if out:
        return out[:3]
    # 受け皿。小見出しから。順位の数字どおりに並べる（書いた順に頼らない）
    found = {}
    for sec in col.get("sections") or []:
        m = RANK_H.match(str(sec.get("h") or ""))
        if m:
            found.setdefault(unicodedata.normalize("NFKC", m.group(1)),
                             m.group(2))
    return [(found[k], "") for k in ("1", "2", "3") if k in found]


def _flat(s):
    """名前くらべ用。記号と空白と長音を落として小文字にそろえる。"""
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    return re.sub(r"[\s・:：;,.。、\-ー–—~〜'’\"“”!?！？/|()\[\]]", "", s)


def strip_lead_name(title, name):
    """見出しの頭の『ゲーム名』を落とす。

    まとめのタイトルは冒頭にゲーム名を入れる決まり（README_まとめ.txt）。
    ところが「ベスト3」の札では、その名前を1位としてすぐ上に大きく出す。
    そのままだと同じ名前が2回並ぶので、札の中だけ頭の『…』を外す。
    毎日のカードの見出しにゲーム名を入れないのと、理由はまったく同じ。

    名前が一致しないときは何もしない（別のゲームの名前かもしれないので）。
    """
    m = re.match(r"^[『「【《]([^』」】》]+)[』」】》]\s*", str(title or ""))
    if not m:
        return title
    a, b = _flat(m.group(1)), _flat(name)
    if a and b and (a in b or b in a):
        return title[m.end():].lstrip("、。・　 ") or title
    return title


def width(s):
    """だいたいの横幅を「全角いくつぶん」で返す。
    `Way of the Sword` のような欧文は、字数ほどには幅を食わない。
    字数だけで大きさを決めると、欧文の名前が必要以上に小さくなる。"""
    return sum(0.55 if ord(c) < 0x1100 else 1.0 for c in str(s or ""))


def g1_class(name, narrow=False):
    """1位のゲーム名を、1行に収まる大きさから始める。
    入る幅は全角で約18字ぶん（74px のとき）。そこから逆算している。

    narrow … 右に「今月の新顔」の欄があるとき（2026-11-01）。
             1位の名前に使える幅が 1400px → 約740px に減るので、
             入る字数も半分になる。別の階級を当てる。
    """
    w = width(name)
    if narrow:
        for lim, cls in ((9.5, ""), (11.5, " n1"), (14, " n2"), (17, " n3")):
            if w <= lim:
                return cls
        return " n4"
    for lim, cls in ((18, ""), (21, " long"), (25, " xlong")):
        if w <= lim:
            return cls
    return " xxlong"


# ------------------------------------------------- 月まとめの「今月の新顔」
NEW_N = 10            # 右の欄に並べる行数の上限


def new_parts(col):
    """月まとめの「今月の新顔」を [名前, …] で返す。無ければ空。

        "card": {"new": ["ファイナルファンタジー レゾナンス", "ARC Raiders", …]}

    ★**ここは自動では作らない。まとめの窓が数えて、見て、選んだものを書く。**
      `scripts/period_stats.py --month YYYY-MM --rising` の
      「今月の新顔（実人数順）」の表がそのまま材料になる。
      台帳（game_days.json）だけで機械的に選ぶと、次の2つが混ざる。
        ・前からあるが、ふだん配信が少ないゲーム
          （10月なら『ポケモンユナイト』『トルネコの大冒険3』が並んだ）
        ・**その月に辞書へ足したばかりの古いゲーム。**
          台帳は30日ぶんしか作り直されないので、先月までの記録が付かず、
          新顔と同じ顔をする（11月なら『ロマンシング サ・ガ2』がそうなる）
      どちらも公開するカードに「今月の新顔」として出すと嘘になる。
      だから**人が落としたものだけを載せる。**書かなければ右の欄は出ない。
    """
    out = []
    for x in (col.get("card") or {}).get("new") or []:
        g = str(x.get("g") or "").strip() if isinstance(x, dict) else str(x or "").strip()
        if g and g not in out:
            out.append(g)
    return out[:NEW_N]


def new_html(names):
    """右の欄。名前が無ければ空文字（左が横いっぱいに戻る）。"""
    if not names:
        return ""
    lis = "".join(f'<li><span class="i">{i}</span>'
                  f'<span class="nm">{e(g)}</span></li>'
                  for i, g in enumerate(names, start=1))
    return f'<div class="colR"><ul class="nw">{lis}</ul></div>'


def best_html(col, title, pics="", eye=BEST_LABEL):
    """月まとめの札の中身。1位が取れなければ None（週と同じ形に戻る）。

    2026-11-01 から2段組み（たろちんさん）。
      左 … ベスト3と、その配信のサムネイル3枚
      右 … 「今月の新顔」トップ10（ゲーム名だけ）
    `card.new` を書かなかった月は右の欄が出ず、左が横いっぱいになる。
    **説明文（card.sub）は札には出さない。投稿文には今までどおり載る。**
    """
    best = best_parts(col)
    if not best:
        return None
    fresh = new_parts(col)
    g1, _ = best[0]
    hd = strip_lead_name(title, g1)
    rest = ""
    if len(best) > 1:
        its = "".join(
            f'<div class="it"><span class="rk sm">{i}</span><div class="tx">'
            f'<div class="nm">{e(g)}</div>'
            + (f'<div class="nt">{e(n)}</div>' if n else "")
            + "</div></div>"
            for i, (g, n) in enumerate(best[1:], start=2))
        rest = f'<div class="b23">{its}</div>'
    left = (f'<div class="colL{"" if fresh else " wide"}{"" if pics else " nopics"}">'
            f'<div class="one"><span class="rk">1</span><div class="lead">'
            f'<div class="g1{g1_class(g1, bool(fresh))}">{e(g1)}</div>'
            + (f'<div class="hd best-hd">{POINT}<span>{e(hd)}</span></div>'
               if hd else "")
            + f"</div></div>{rest}{pics}</div>")
    heads = (f'<div class="heads"><div class="hl">'
             f'<span class="eye">{BOLT}{e(eye)}</span></div>'
             + (f'<div class="hr"><span class="eye nwl">{PLUS}'
                f'{e(NEW_LABEL if eye == BEST_LABEL else "今年の新顔" if "上半期" not in eye else "上半期の新顔")}</span></div>' if fresh else "")
             + "</div>")
    return (f'<section class="card best{"" if rest else " solo"}">'
            f'{heads}<div class="cols">{left}{new_html(fresh)}</div></section>')


def week_html(label, title, sub, also, pics=""):
    """週まとめの札の中身（月で1位が取れなかったときもこちら）。"""
    n = len(title)
    ttsize = " long" if n > 24 else (" short" if n <= 15 else "")
    rest = ""
    if also:
        lis = "".join(f"<li>{e(x)}</li>" for x in also)
        rest = ('<div class="also">'
                f'<div class="lbl">{PLUS}こんなこともありました</div>'
                f"<ul>{lis}</ul></div>")
    return (f'<section class="card{"" if also else " solo"}">'
            f'<span class="eye">{BOLT}{e(label)}</span>'
            f'<div class="lead"><div class="hd{ttsize}">{POINT}'
            f"<span>{e(title)}</span></div>"
            + (f'<div class="sub">{e(sub)}</div>' if sub else "")
            + f"</div>{rest}{pics}</section>")


def build(col, key, theme="dark", pics=False):
    """カードのHTML。

    pics=True のときだけ配信のサムネイルを焼き込む。
    **アーカイブ（site/w/<key>/card.png）は pics=False のまま。**
    理由は pics_parts の上のコメント（30日を超えて持たない）。
    """
    th = theme_css(theme)
    a, b, label, _slug = period(key)
    title = str(col.get("title") or "").strip()
    sub, also = card_parts(col)
    ph = pics_html(pics_parts(col, key)) if pics else ""
    css = CSS % {"bg": th["bg"], "titlefont": th["titlefont"],
                 "textfont": th["textfont"], "titleweight": th["titleweight"],
                 "gamestroke": th["gamestroke"]}
    # 月まとめの札に `sub` は渡さない（2026-11-01。投稿文のほうには載る）
    eye = {"年間まとめ": f"{a.year}年のハヤリゲー ベスト3",
           "上半期まとめ": f"{a.year}年上半期のハヤリゲー ベスト3"}.get(label, BEST_LABEL)
    card = best_html(col, title, ph, eye) if label in RANKED else None
    steps = STEPS_MONTH if card else STEPS_WEEK
    if card is None:
        card = week_html(label, title, sub, also, ph)
    return PAGE % {
        "css": css, "vars": th["vars"], "fontlink": font_link(th["fontq"]),
        "range": (a.strftime("%Y") if label == "年間まとめ"
                  else a.strftime("%Y.01–06") if label == "上半期まとめ"
                  else a.strftime("%Y.%m") if label in RANKED
                  else f"{a.strftime('%Y.%m.%d')} – {b.strftime('%m.%d')}"),
        "counts": e(week_counts(a, b)),
        "card": card,
        "note": ("YouTubeの配信タイトルを毎日自動で解析しています<br>"
                 "件数・チャンネル数は当サイトが独自に数えたものです"),
        "url": site_url(),
        "fit": FIT % {"steps": json.dumps(steps, ensure_ascii=False)},
    }


# ---------------------------------------------------------------- 投稿文
def tweet_text(col, key):
    """Xに貼る投稿文。毎朝の形（make_card.py の tweet_text）をそろえてある。

        先週の #ハヤリゲー（9/14〜9/20）🎮

        ★犯罪の街で、いちばん見られたのは黒服の夜

        GTA5の街「SURGE Town」が9月20日に最終日。17日間で18チャンネル173本

        💡こんなこともありました
        ・…
        ・…

        👇詳しくはサイトで
        https://hayarige.com/w/2026-09-14/

    ★は投稿文だけに足す（毎日のほうと同じ）。JSONには書かない。
    長くなったときは、削るのは1行説明のほう。見出しと
    「こんなこともありました」は残す（そこが3行サマリーの本体なので）。

    月まとめだけ、「こんなこともありました」のかわりに順位を並べる。
    カードと同じ中身にそろえてある（2026-10-01 たろちんさん）。

        9月の #ハヤリゲー ベスト3🎮

        ★『トルネコの大冒険』新作が下がっていく月に、33年前の…

        1位 トルネコの大冒険
        2位 鬼武者 Way of the Sword
        3位 モンスターストライク

        <要約>

        👇詳しくはサイトで
        https://hayarige.com/m/2026-09/

    順位は要約より先に置く。長くて削るときに落ちるのは要約のほうで、
    **順位は最後まで残す**（月まとめはそこが本体なので）。

    URLの前の1行は週も月も同じ（CTA）。カードに載るのは3行だけで、
    本文は400〜700字ある。続きがあることは文字で言わないと伝わらない。
    """
    title = str(col.get("title") or "").strip()
    if not title:
        return None
    a, b, label, slug = period(key)
    sub, also = card_parts(col)
    # ★月まとめは説明を使わない（2026-11-01 たろちんさん）。
    #   札から外したあと投稿文に回そうとしたが、**入る余地が無かった。**
    #   見出し＋1〜3位＋URLだけで既に223文字ぶんあり、残りは約27字。
    #   50〜100字の説明はどうやっても入らない。見出しの★行が「何が起きたか」を
    #   受け持っているので、無くても投稿文は成立している。
    #     > 投稿文からも省く
    if label in RANKED:
        sub = ""
    head = title if title.startswith("★") else "★" + title
    url = f"{CTA}\nhttps://{site_url()}/{slug}/{key}/"
    best = best_parts(col) if label in RANKED else []
    if label in RANKED:
        kind = "ベスト3" if best else "まとめ"
        top = f"{span_word(a, label)}の #ハヤリゲー {kind}🎮\n\n{head}"
    else:
        span = f"{a.month}/{a.day}〜{b.month}/{b.day}"
        top = f"先週の #ハヤリゲー（{span}）🎮\n\n{head}"
    if best:
        # 順位は見出しのすぐ下。ここが月まとめの中身
        top += "\n\n" + "\n".join(f"{i}位 {g}"
                                  for i, (g, _n) in enumerate(best, start=1))
        also = []

    def put(sub_, also_):
        tail = ("\n\n💡こんなこともありました\n"
                + "\n".join("・" + x for x in also_)) if also_ else ""
        return (f"{top}\n\n{sub_}{tail}\n\n{url}" if sub_
                else f"{top}{tail}\n\n{url}")

    # 入らないときに削る順番。**上から順に試して、最初に収まったものを使う。**
    #   1 そのまま
    #   2 説明を落とす（50〜100字あるので、たいていここで収まる）
    #   3 「こんなこともありました」を後ろから1行ずつ落とす
    # 落としたものは画像には載っている。投稿から消えても読めなくはならない。
    # 見出しと（月なら）順位は最後まで残す。そこが本体なので。
    plans = [(sub, also)]
    if sub:
        plans.append(("", also))
    for k in range(len(also) - 1, 0, -1):
        plans.append(("", also[:k]))
    # 月まとめはここに来ない（上で sub を空にしている）
    drop_msg = "投稿文に入りきらないので、説明は画像だけに載せました。"
    for sub_, also_ in plans:
        full = put(sub_, also_)
        if x_weight(full) <= 280:
            if not sub_ and sub:
                log(drop_msg)
            if len(also_) < len(also):
                over = x_weight(put("", also)) - 280
                log("投稿文に入りきらないので、「こんなこともありました」の"
                    f"{len(also_) + 1}行目から下（{len(also) - len(also_)}行）は"
                    "画像だけに載せました。")
                log(f"   全部載せたいときは、合わせて約{-(-over // 2)}字"
                    "詰めてください（画像のほうは今のままで入ります）。")
            return full
    if sub:
        log(drop_msg)
    return put("", also[:1] if also else [])


# ------------------------------------------------- 画像にする
def shoot(pages, theme):
    """[(HTMLの場所, PNGの場所), …] をまとめて撮る。

    ブラウザの起動が1回あたり1〜2秒かかるので、1本ずつ開き直さない
    （--site は、まとめの本数ぶんここを通る）。
    足りない書体があれば、その名前を返す。
    """
    from playwright.sync_api import sync_playwright
    want = [f for f in theme_css(theme)["fontq"].split("&family=")]
    want = [q.split(":")[0].replace("+", " ") for q in want]
    miss = set()
    with sync_playwright() as p2:
        b = p2.chromium.launch()
        pg = b.new_page(viewport={"width": 1600, "height": 900},
                        device_scale_factor=1)
        for html_path, png in pages:
            pg.goto("file://" + str(Path(html_path).resolve()))
            try:
                pg.wait_for_function("window.__fit === true", timeout=FIT_WAIT)
            except Exception:
                log("文字の大きさを詰める処理が終わりませんでした。そのまま撮ります。")
            pg.wait_for_timeout(300)
            # 書体が当たっているかを確かめる。サムネイル入りの投稿用カードは
            # Actionsの中でしか作らないので、画像が空になる心配はここには無い。
            loaded = pg.evaluate("""() => [...document.fonts]
                .filter(f => f.status === 'loaded').map(f => f.family)""")
            miss |= {f for f in want if f not in loaded}
            # サムネイルが本当に出ているかを見る。i.ytimg.com に出られない
            # 環境で作ると、**枠だけ並んだ画像**ができあがる。黙って出すと
            # そのまま投稿されるので、ここで気づけるようにしておく
            # （2026-10-14。毎日のカードが card_preview.png を分けているのと同じ話）。
            blank = pg.evaluate("""() => [...document.querySelectorAll('.pics img')]
                .filter(i => !i.naturalWidth).length""")
            if blank:
                log(f"⚠️ サムネイルが {blank} 枚、読み込めませんでした: {png}")
                log("   この画像は枠だけが並びます。"
                    "i.ytimg.com に出られる場所で作り直してください。")
            Path(png).parent.mkdir(parents=True, exist_ok=True)
            pg.screenshot(path=str(png))
        b.close()
    return sorted(miss)


def all_columns():
    """まとめのJSONを全部。[(種類, URLの一文字, Path), …]"""
    out = []
    for kind, slug in (("weekly", "w"), ("monthly", "m"), ("yearly", "y")):
        d = DATA / "columns" / kind
        if d.is_dir():
            out += [(kind, slug, f) for f in sorted(d.glob("*.json"))]
    return out


def digest(f):
    """まとめのJSONの中身の指紋（先頭12字）。

    ★**作り直すかどうかを「ファイルの更新時刻」で決めてはいけない**
      （2026-10-19 たろちんさんの報告で見つけた）。

    たろちんさんの報告:

        https://hayarige.com/card_w.png のカードが出ない。
        サイトへのコラムの更新は反映されているのに

    GitHub Actions は毎回 clone するので、**全ファイルの更新時刻が
    clone した瞬間になる。** しかも git はパス順に書き出すので、
    `data/` が `site/` より先。つまり

        site/card_w.png の時刻  >  data/columns/weekly/*.json の時刻

    が**毎回必ず成り立つ。** 更新時刻で比べていたせいで、
    `card_w.png` は一度できたあと**二度と作り直されなくなっていた。**
    実際に clone して測った差は +0.18 秒（データが先、画像が後）。

    2026-10-15に card_w.png ができて、10-19に新しい週まとめ
    （2026-10-12）が上がったのに、カードは10-05のままだった。
    `site/w/2026-10-12/card.png` のほうは**新しい置き場所で
    ファイルが無かったから**作られていて、それで気づきにくかった。

    だから中身の指紋で比べる。指紋は data/matome_card.json に残す。
    リポジトリに入るので、clone しても失われない。
    """
    return hashlib.sha1(f.read_bytes()).hexdigest()[:12]


def for_site(theme, force=False):
    """まとめのページに置く画像を site/w/<key>/card.png などに作る。

    なぜ要るか（2026-10-01 たろちんさん）
    ------------------------------------
    > 月まとめのページに画像が何もないのは寂しい。
    > ツイート用に作ってくれた画像をサムネとして使うでもいいかもしれない。

    月まとめの出典はSteamや4Gamerで、YouTubeの動画URLがほとんど無い。
    build_site.py は出典からサムネイルを拾う作りなので、**月まとめには
    どうやっても画像が付かなかった。** こちらで作ったカードを置けば、
    借りものでもなく、動画が消えても壊れない画像が必ず1枚ある。

    これは**GitHubのActionsの中で、build_site.py より先に**走らせる。
    先に置いておけば、build_site はファイルの有無を見て貼るか決められる
    （順番が逆だと、画像の無いHTMLを書いたあとに画像ができる）。

    JSONより新しい画像があれば作り直さない（毎回全部撮ると時間がかかる）。
    """
    site = Path(__file__).resolve().parent.parent / "site"
    tmp = Path(tempfile.mkdtemp(prefix="matome-card-"))
    logo = site / "logo.svg"
    if logo.is_file():
        (tmp / "logo.svg").write_bytes(logo.read_bytes())
    ledger = read_json(DATA / "matome_card.json", {}) or {}
    marks = dict(ledger.get("頁") or {})
    seen_pages, seeded = set(), []
    pages, made = [], []
    for kind, slug, f in all_columns():
        key = f.stem
        try:
            period(key)
        except ValueError:
            log(f"ファイル名が日付の形になっていないので飛ばします: {f.name}")
            continue
        col = read_json(f, None)
        if not isinstance(col, dict) or not str(col.get("title") or "").strip():
            log(f"title が無いので飛ばします: {f.name}")
            continue
        png = site / slug / key / "card.png"
        tag = f"{slug}/{key}"
        now = digest(f)
        seen_pages.add(tag)
        # ★Muse が作ったサムネ（2026-12-31 たろちんさん「月まとめのサムネとかも文字だけのやつ弱いので
        #   Museとかに頼んで作ってもらう」）。data/thumbs/<m か w>/<key>.png があれば、
        #   作ったカードの代わりにそれをページの画像（Xやnoteに貼ったときの絵）にする。
        #   投稿用の card_m.png（配信のサムネ入り）はこれまでどおり作る
        muse = DATA / "thumbs" / slug / f"{key}.png"
        if muse.is_file():
            data_ = muse.read_bytes()
            if not png.is_file() or png.read_bytes() != data_:
                png.parent.mkdir(parents=True, exist_ok=True)
                png.write_bytes(data_)
                made.append(f"{slug}/{key}/card.png（Muse のサムネ）")
            marks[tag] = "muse:" + hashlib.sha1(data_).hexdigest()[:12]
            continue
        if not force and png.is_file():
            if marks.get(tag) == now:
                continue
            if tag not in marks:
                # 指紋を残す前にできていた画像。**撮り直さずに指紋だけ覚える。**
                # ここで撮り直すと、仕組みを入れた日に古いカード全部が
                # 作り直されてしまう（中身は合っているのに）。
                marks[tag] = now
                seeded.append(tag)
                continue
        marks[tag] = now
        html_path = tmp / f"{slug}-{key}.html"
        html_path.write_text(build(col, key, theme), encoding="utf-8")
        pages.append((html_path, png))
        made.append(f"{slug}/{key}/card.png")
    # ---- 投稿用の1枚（サムネイル入り）。2026-10-14 たろちんさん
    #
    # 毎日のカード（site/card.png）と同じ置き方で、**いちばん新しい**
    # 週まとめ・月まとめのぶんを上書きしていく。たろちんさんの言葉:
    #
    #   > カードを出力するURLは毎日のコラムとは違うものになってかまいません
    #
    #   https://hayarige.com/card_w.png   週まとめ
    #   https://hayarige.com/card_m.png   月まとめ
    #
    # ★**期間の終わりから30日を過ぎたものは作らない。** これが30日の約束を
    #   守る仕掛けで、build_site.py が消したあと二度と戻らないようにしている。
    #   「古いのが消えたから作り直そう」としてはいけない（時計が戻る）。
    today_d = datetime.now(JST).date()
    latest = {}
    for _kind, slug, f in all_columns():
        try:
            latest[slug] = (f, period(f.stem)[1])
        except ValueError:
            continue
    for slug, (f, end) in sorted(latest.items()):
        old_days = (today_d - end.date()).days
        if old_days > KEEP_DAYS:
            log(f"投稿用の card_{slug}.png は作りません"
                f"（{f.stem} は期間の終わりから{old_days}日。30日を過ぎています）")
            continue
        col = read_json(f, None)
        if not isinstance(col, dict) or not str(col.get("title") or "").strip():
            continue
        pics = pics_parts(col, f.stem)
        if not pics:
            log(f"投稿用の card_{slug}.png は作りません（{f.name} に配信の"
                "サムネイルが見つかりません。card.pics か hero か sources に"
                "YouTubeの動画URLと、誰の配信かを入れてください）")
            continue
        png = site / f"card_{slug}.png"
        was = ledger.get(slug) or {}
        now = digest(f)
        if not force and png.is_file() and was.get("key") == f.stem:
            if was.get("指紋") == now:
                continue
            if "指紋" not in was:
                # 指紋を残す前にできていた画像。鍵（どのまとめか）は
                # 合っているので、撮り直さずに指紋だけ覚える。
                ledger[slug] = {**was, "指紋": now}
                seeded.append(f"card_{slug}.png")
                continue
        hp = tmp / f"post-{slug}.html"
        hp.write_text(build(col, f.stem, theme, pics=True), encoding="utf-8")
        pages.append((hp, png))
        made.append(f"card_{slug}.png（{f.stem}／サムネイル{len(pics)}枚）")
        ledger[slug] = {"key": f.stem, "made": str(today_d), "指紋": now}

    # JSONが無くなった頁の指紋は持たない。画像が撮れなかった頁の指紋は
    # 残るが、次の回に `png.is_file()` が False になって作り直されるので
    # 取りこぼさない。
    ledger["頁"] = {k: v for k, v in sorted(marks.items()) if k in seen_pages}
    if seeded:
        log("指紋だけ覚えました（中身は合っているので撮り直しません）: "
            + "・".join(seeded))
    if not pages:
        write_json(DATA / "matome_card.json", ledger)
        log("まとめの画像は全部そろっています（作り直しは --force-png）")
        return 0
    miss = shoot(pages, theme)
    write_json(DATA / "matome_card.json", ledger)
    for x in made:
        log(f"まとめの画像を作りました: site/{x}")
    if miss:
        log("⚠️ 書体が当たっていません: " + "・".join(miss))
        log("   この画像は見本と違う書体で出ます。")
    return 0


def main():
    ap = argparse.ArgumentParser(description="週・月まとめのカードと投稿文を作る")
    ap.add_argument("column", nargs="?", default="",
                    help="data/columns/weekly/YYYY-MM-DD.json または "
                         "data/columns/monthly/YYYY-MM.json")
    ap.add_argument("--png", action="store_true", help="画像まで作る")
    ap.add_argument("--site", action="store_true",
                    help="まとめのページに置く画像を site/ の中に作る"
                         "（全部まとめて。build_site.py より先に走らせる）")
    ap.add_argument("--force-png", action="store_true",
                    help="--site のとき、すでにある画像も作り直す")
    ap.add_argument("--theme", default="", help="見た目（既定は site_config.json）")
    ap.add_argument("-o", "--out", default="", help="書き出し先のフォルダ")
    args = ap.parse_args()

    if args.site:
        theme = args.theme or (read_json(DATA / "site_config.json", {}) or {}
                               ).get("card_theme") or "dark"
        if theme not in THEMES:
            log(f"そんなテーマはありません: {theme}（{'・'.join(THEMES)}）")
            return 1
        return for_site(theme, args.force_png)

    if not args.column:
        log("どのまとめのカードを作るか、JSONの場所を指定してください"
            "（サイト用の画像をまとめて作るなら --site）")
        return 1

    p = Path(args.column)
    col = read_json(p, None)
    if not isinstance(col, dict) or not str(col.get("title") or "").strip():
        log(f"週まとめのJSONが読めません（title がありません）: {p}")
        return 1
    key = p.stem
    try:
        period(key)
    except ValueError:
        log("ファイル名が「その週の月曜の日付」（2026-09-14）か"
            f"「その月」（2026-09）になっていません: {p.name}")
        return 1

    theme = args.theme or (read_json(DATA / "site_config.json", {}) or {}
                           ).get("card_theme") or "dark"
    if theme not in THEMES:
        log(f"そんなテーマはありません: {theme}（{'・'.join(THEMES)}）")
        return 1

    out = Path(args.out) if args.out else Path(tempfile.gettempdir())
    out.mkdir(parents=True, exist_ok=True)
    # ロゴは画像の中に出るので、書き出し先に一緒に置く
    logo = Path(__file__).resolve().parent.parent / "site" / "logo.svg"
    if logo.is_file():
        (out / "logo.svg").write_bytes(logo.read_bytes())

    kind = period(key)[2]
    html_path = out / f"{'month' if kind == '月まとめ' else 'week'}-card-{key}.html"
    html_path.write_text(build(col, key, theme), encoding="utf-8")
    log(f"カードのHTMLを書きました: {html_path}（見た目 {theme}）")

    # ---- 配信のサムネイルについて（2026-10-14）
    # ここ（Claudeの作業環境）からは i.ytimg.com に出られないので、
    # サムネイルを入れると**空の枠だけが並ぶ。** だから手元では入れない。
    # 入るのはActionsの中（--site）だけ。渡すときに必ず添えてもらう。
    _pics = pics_parts(col, key)
    _slug = period(key)[3]
    if _pics:
        log(f"⚠️ この画像には配信のサムネイルが入っていません"
            f"（{len(_pics)}枚ぶん見つかりましたが、"
            "この環境からYouTubeの画像に出られないためです）。")
        log(f"   サムネイル入りの投稿用の画像は、JSONをアップして"
            f"「3. 毎日の更新」を回したあと "
            f"https://{site_url()}/card_{_slug}.png に出ます。")
        log("   たろちんさんに渡すときは、この2行をそのまま添えてください。")
    else:
        log("※ 配信のサムネイルが1枚も見つかりません。"
            "card.pics か hero か sources に、YouTubeの動画URLと"
            "「誰の配信か」を入れると、投稿用のカードに3枚まで並びます。")

    sub, also = card_parts(col)
    title = str(col.get("title") or "")
    log(f"見出し: {title}（{len(title)}字）")
    # 月まとめは2026-11-01から、説明をどこにも使わない（札からも投稿文からも
    # 外した。理由は tweet_text のコメント）。字数の見張りも月では出さない。
    if kind in RANKED:
        if (col.get("card") or {}).get("sub"):
            log("※ 月まとめでは card.sub を使っていません"
                "（札にも投稿文にも出ません）。書かなくて構いません")
    else:
        log(f"説明: {sub}（{len(sub)}字）")
        if len(sub) > SUB_MAX:
            log(f"⚠️ 説明が長すぎます（目安は50〜100字、{SUB_MAX}字まで）。"
                "下の2行が押し出されます")
        elif len(sub) < SUB_MIN:
            log("※ 説明が短めです（目安は50〜100字）。"
                "何が起きたのかがここだけで分かる長さにしてください")

    best = best_parts(col) if kind in RANKED else []
    if kind in RANKED:
        if not best:
            log("⚠️ 1位〜3位が見つかりません（card.best も、sections の"
                "「1位 ◯◯」もありません）。週まとめと同じ形で出します")
        for i, (g, n) in enumerate(best, start=1):
            log(f"  {i}位 {g}" + (f" ── {n}（{len(n)}字）" if n else ""))
            if i == 1 and g1_class(g, bool(new_parts(col))):
                log("      ※ 1位の名前が長いので、札では小さく出ます。"
                    "card.best に通称を書くと大きく出せます"
                    "（『トルネコの大冒険 ちょっとステキなリマスター』→『トルネコの大冒険』）。")
            elif i > 1 and width(g) > 17:
                log("      ※ 名前が長いので2行に折り返します。"
                    "card.best に通称を書くと1行に収まります。")
            if i == 1:
                short = strip_lead_name(title, g)
                if short != title:
                    log(f"      ※ 見出しの頭の『{g}』は札では出しません"
                        f"（1位として上に大きく出るので）→「{short}」")
                elif len(best) and _flat(g) not in _flat(title):
                    log("      ※ 見出しに1位のゲーム名が入っていません。"
                        "まとめのタイトルは冒頭にゲーム名を入れる決まりです"
                        "（README_まとめ.txt）")
            elif n and len(n) > BEST_NOTE_MAX:
                log(f"      ⚠️ ひとことが長すぎます（{BEST_NOTE_MAX}字まで）。"
                    "2位・3位は横並びなので、長いと札の下がつまります")
        if best and len(best) < 3:
            log(f"※ 順位が{len(best)}つしかありません。3つ並ぶ形で作ってあります")
        # 右の欄（2026-11-01）
        fresh = new_parts(col)
        if not fresh:
            log(f"※ 「{NEW_LABEL}」の欄が空です（card.new がありません）。"
                "右の欄を出さずに、ベスト3を横いっぱいで出します")
            log("   出すときは card.new に、period_stats.py の"
                "「今月の新顔（実人数順）」から**人が選んだ**ゲーム名を"
                f"{NEW_N}件まで並べてください（README_まとめ.txt）")
        else:
            log(f"{NEW_LABEL}: {len(fresh)}件")
            for i, g in enumerate(fresh, start=1):
                mark = ""
                if width(g) > 17:
                    mark = "  ← 長いので末尾が…になります。通称にしてください"
                log(f"  {i:2} {g}{mark}")
            if len(fresh) < NEW_N:
                log(f"   ※ {NEW_N}件そろうと、右の欄の高さがぴったり埋まります")
    else:
        if not also:
            log("こんなこともありました: なし（card.also が空です）")
        for x in also:
            log(f"  ・{x}（{len(x)}字）")
            if len(x) > ALSO_MAX:
                log(f"    ⚠️ 画像で2行に折り返します（1行は{ALSO_MAX}字まで）")

    text = tweet_text(col, key)
    tw = out / f"{'month' if kind == '月まとめ' else 'week'}-tweet-{key}.txt"
    tw.write_text(text + "\n", encoding="utf-8")
    n = x_weight(text)
    log(f"投稿文を書きました: {tw}（約{n}文字ぶん／上限280）")
    if n > 280:
        # どれだけ削ればよいかまで出す。「超えています」だけだと、
        # 何字詰めればいいのかが分からず、何度も作り直すことになる。
        # 日本語は1字で2文字ぶん数えるので、超過の半分が削る字数の目安。
        over = n - 280
        where = ("1位〜3位のゲーム名を通称に縮めて" if kind in RANKED
                 else "「こんなこともありました」の2行を詰めて")
        log(f"⚠️ Xの上限を {over} 文字ぶん超えています（約{-(-over // 2)}字）。"
            f"見出しを短くするか、{where}ください。")
        if kind in RANKED:
            log("   『トルネコの大冒険 ちょっとステキなリマスター』のような長い名前は"
                "card.best に通称を書いてください（本文の小見出しはそのままでよい）。")
        else:
            log("   見出しにゲーム名を入れると長くなります。"
                "そのぶん『こんなこともありました』は1行30字くらいに抑えると収まります。")
    log("---- ここから投稿文 ----")
    log(text)
    log("---- ここまで ----")

    if args.png:
        png = out / f"{'month' if kind == '月まとめ' else 'week'}-card-{key}.png"
        miss = shoot([(html_path, png)], theme)
        if miss:
            log("⚠️ 書体が当たっていません: " + "・".join(miss))
            log("   この画像は見本と違う書体で出ます。投稿前に見て確かめてください。")
        log(f"画像を書きました: {png}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
