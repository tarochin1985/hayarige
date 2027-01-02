#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""集計してサイトを書き出す。fetch_daily.py のあとに動かす。

出力: site/index.html と site/data.json
"""
import html
import json
import urllib.parse
import hashlib
import math, re
import shutil
import unicodedata
from collections import defaultdict, Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, quote_plus
from common import DATA, SITE, JST, log, read_json, write_json, today, column_frame
import match as M
from check_column import load_valid, HEDGE, BAD_SOURCE, is_bad_source

DAYS = 7
MIN_FOR_MOMENTUM = 3          # 急上昇の対象にする最低本数（少数のブレを弾く）
MIN_HISTORY = 4               # 急上昇を出すのに必要な「実データのある日数」
RISING_MIN_CHANNELS = 3       # 急上昇に載せる最低チャンネル数（下の rising に理由）
RISING_N = 6                  # 急上昇に出す件数
UNKNOWN_ALERT = 3             # 未判定のタイトルを「辞書の穴」として知らせるチャンネル数
MISS_DAYS = 7                 # 見落とし候補を何日ぶん合わせて数えるか
MISS_ALERT = 3                # 「よく出る未知語」として知らせるチャンネル数
MISS_NEAR = 12                # カタログ前方一致の候補を何件まで出すか
MISS_WIDE = 20                # よく出る未知語を何件まで出すか
NOTES_MAX = 4                 # 「今日の見どころ」に並べる行数の上限
LEADS_TITLE_GAMES = 30        # コラムの窓に「題を全部」渡すゲームの数（上位何位まで）
LEADS_TITLE_MAX = 150         # 1ゲームあたり、渡す題の本数の上限
COMMENT_GAMES = 10            # コメントを取りにいく「急上昇率の高いゲーム」の数
COMMENT_VIDEOS = 2            # 1ゲームあたり、コメントを取る動画の本数
COMMENT_MAX_SECS = 3600       # この長さ以下の動画だけを選ぶ（切り抜き・編集動画）
COMMENT_MIN_VIEWS = 500       # これに届かない動画は、そもそもコメントが付いていない
W = {"videos": 0.30, "channels": 0.35, "views": 0.35}

# 1人が同じゲームを1日に何本も出したときの数え方。
# site_config.json の per_channel で切り替える。
#
# 毎日決まったチャンネルが同じゲームを何本も上げているために、
# 順位が動かなくなる、という話から入れた（2026-09-19 たろちんさん）。
# 実際、パズル&ドラゴンズは3チャンネル14本で、うち1つが再生数の65%を
# 占めていた。「何人が配信したか」を見たいサイトなので、1人の連投で
# 数字が積み上がるのは趣旨と合わない。
#
# 2本目以降を何割として数えるか:
#   "全部数える"      1.0 … 以前の動き
#   "2本目から半分"    0.5 … 既定。連投は効くが、効きが半分になる
#   "1人1件"         0.0 … 1人が何本出しても1件・いちばん伸びた1本だけ
#
# 本数にも再生数にも同じ割引をかける。片方だけだと、
# 「本数は1件なのに再生数は3本ぶん」という食い違いが出る。
PER_CHANNEL = {"全部数える": 1.0, "2本目から半分": 0.5, "1人1件": 0.0}
PER_CHANNEL_DEFAULT = "2本目から半分"

# 今日のコラムがまだ無いとき、何日前まで さかのぼって表示するか。
# 0にすると、今日の分が無い日はコラム欄が消える（以前の動き）。
COLUMN_FALLBACK_DAYS = 7

# 見出しの頭に付ける印。ここだけ読めば今日の話が分かる、という目印。
# 形を変えるときはここだけ直せばよい。サイトのテンプレートには __POINT__ として
# 埋め込まれ、ツイート用カード（scripts/make_card.py）はここから読み込む。
# 別の形にしたいとき用の控え:
#   ピン  <path fill-rule="evenodd" d="M12 2a7 7 0 00-7 7c0 5.2 7 13 7 13s7-7.8 7-13a7 7 0 00-7-7zm0 9.6A2.6 2.6 0 1112 6.4a2.6 2.6 0 010 5.2z"/>
#   電球  <path d="M12 2a6.2 6.2 0 00-3.4 11.4c.5.4.8 1 .8 1.6v.3h5.2v-.3c0-.6.3-1.2.8-1.6A6.2 6.2 0 0012 2z"/><path d="M9.4 17h5.2v1.4H9.4z"/><path d="M10 19.6h4a2 2 0 01-4 0z"/>
POINT = ('<svg class="pt" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.6l2.9 6.2 6.8.8-5 4.6 1.4 6.7L12 17.5 5.9 20.9l1.4-6.7-5-4.6 6.8-.8z"/></svg>')


# 判定の結果を変えうるファイル。どれかが変わったら、過去のページも作り直す。
MATCH_INPUTS = ("aliases.json", "display_names.json", "blocklist.json",
                "alias_blocklist.json", "alias_exact_only.json",
                "game_blocklist.json", "platforms.json",
                "channels_manual.json", "igdb_meta.json", "site_config.json")


def matcher_fingerprint():
    """辞書まわりとページの型紙をまとめた短い文字列。変わったかどうかだけを見る。

    型紙（site/template.html）も入れている。中身は判定に関係ないが、
    **型紙を直しても過去のページが古いままになる**のを防ぐため。
    2026-09-24に、全ページに焼き込まれていた壊れたリンク（unknown.json）を
    型紙で直したとき、たまたま同じ日に辞書も変えていたから作り直された。
    辞書を触らない日に型紙だけ直すと、直らないままになる。

    この書き出しプログラム自身（build_site.py）も入れる。2026-09-26に、
    記録のページへ急上昇を残す直しを入れたとき、**型紙も一緒に直したから
    作り直された**だけだと気づいた。中身の組み立て方だけを変えた日は、
    同じ穴にはまる。作り直しは2分ほどかかるが、直したのに直らないほうが悪い。

    ★**判定そのものをやっている match.py が、ここに入っていなかった**
      （2026-11-05に気づいた）。いちばん結果を変えるファイルなのに、
      辞書か型紙を同じ日に触らないと過去のページが古いまま残る。
      2026-09-24・09-26とまったく同じ穴。足した。
    """
    h = hashlib.sha1()
    for name in MATCH_INPUTS:
        f = DATA / name
        h.update(name.encode())
        h.update(f.read_bytes() if f.is_file() else b"")
    here = Path(__file__).resolve()
    for p in (SITE / "template.html", here, here.parent / "match.py"):
        h.update(p.name.encode())
        h.update(p.read_bytes() if p.is_file() else b"")
    return h.hexdigest()[:16]


def load_all(days_back=30):
    """収集ファイルを全部読んで、動画IDで重複を除いた1本のリストにする。

    収集は毎回「直近48時間」を取り直すので、同じ動画が複数のファイルに入る。
    再生数はいちばん大きい（＝いちばん新しく取った）ものを採用する。

    戻り値は (動画リスト, 収集した日のリスト)。

    channels_manual.json で「外す」と書いたチャンネルは、ここでも落とす。
    集める側（fetch_daily.py）でも同じ指定を見ているが、すでに保存済みの
    ぶんはそのまま残っている。読むときにももう一度ふるいにかけておくと、
    外した効果がその日のうちに効き、過去の記録ページを作り直したときも
    同じ基準になる。
    """
    manual = read_json(DATA / "channels_manual.json", {}) or {}
    drop = {k for k, v in manual.items()
            if v == "外す" and not k.startswith("_")}
    best, runs, cut = {}, [], 0
    for f in sorted((DATA / "daily").glob("*.json")):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", f.stem):
            continue                      # .gitkeep.json などの置き石は読まない
        rec = read_json(f, None)
        if rec is None:
            continue
        runs.append(f.stem)
        for v in rec.get("videos", []):
            if v.get("channel_id") in drop:
                cut += 1
                continue
            cur = best.get(v["id"])
            if cur is None or v.get("views", 0) >= cur.get("views", 0):
                best[v["id"]] = v
    if cut:
        log(f"手で外したチャンネルの動画を {cut} 本除きました"
            f"（data/channels_manual.json に {len(drop)} チャンネル）")
    return list(best.values()), sorted(runs)


def pub_utc(v):
    """"2026-08-27T01:00:00Z" を datetime に。壊れていたら None。"""
    s = (v.get("published") or "").replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def windows(videos, runs, n=DAYS):
    """直近24時間ずつに区切って (ラベル, 動画リスト, データがあるか) を古い順に返す。

    以前は「収集ファイル1個＝1日」として数えていたが、これは間違いだった。
    実行が朝7時なら朝までの分しか入らず、夜中に回せば丸1日分入る。
    同じ『1日』のはずが実行時刻で3倍も変わってしまう。
    時計で24時間ずつ切れば、いつ実行しても同じ意味の数字になる。
    """
    now = datetime.now(timezone.utc)
    stamped = [(p, v) for v in videos if (p := pub_utc(v))]
    # どこまで遡ってデータがあると言えるか。最初に収集した日の前日まで。
    # （収集は48時間ぶんを取るが、控えめに24時間ぶんだけ数える）
    covered_from = None
    if runs:
        first = datetime.strptime(runs[0], "%Y-%m-%d").replace(tzinfo=JST)
        covered_from = first - timedelta(hours=24)

    out = []
    for k in range(n - 1, -1, -1):
        hi = now - timedelta(hours=24 * k)
        lo = hi - timedelta(hours=24)
        sel = [v for p, v in stamped if lo <= p < hi]
        ok = covered_from is not None and lo >= covered_from
        label = hi.astimezone(JST).strftime("%m/%d")
        out.append((label, sel, ok))
    return out


def by_calendar_day(videos):
    """日本時間の日付ごとに仕分ける。アーカイブ（その日の記録）に使う。"""
    out = defaultdict(list)
    for v in videos:
        p = pub_utc(v)
        if p:
            out[p.astimezone(JST).strftime("%Y-%m-%d")].append(v)
    return out


# ------------------------------------------------------------------ コラムの種
HASHTAG = re.compile(r"[#＃]([^\s#＃【】『』「」\[\]（）()]{2,40})")
# 汎用タグだけを外す。部分一致にすると #ぶいすぽマイクラ夏祭り2026 まで
# 落ちてしまうので、完全一致でのみ判定する。
TAG_NG = {M.compact(t) for t in
          ("shorts", "short", "live", "配信", "生配信", "雑談", "歌枠", "karaoke",
           "vtuber", "新人vtuber", "初見歓迎", "参加型", "個人勢",
           "ホロライブ", "にじさんじ", "ぶいすぽ", "ぶいすぽっ", "ななしいんく")}


def find_leads(videos, rows, hist, day_names):
    """「今日は何か起きたか」を、自分たちが集めたデータだけから拾う。

    まとめサイトを見に行く前の段階。ここに出たものを人が一次ソースで
    確かめてからコラムにする。ここ自体は記事ではないので公開しない。
    """
    # 1. 同じハッシュタグを、別々の配信者が使っている＝企画・大会の気配
    tags = defaultdict(set)
    for v in videos:
        for m in HASHTAG.finditer(v["title"]):
            t = M.compact(m.group(1))
            if len(t) >= 4 and t not in TAG_NG:
                tags[m.group(1)].add(v["channel"])
    events = [{"tag": "#" + k, "channels": sorted(c)}
              for k, c in tags.items() if len(c) >= 3]
    events.sort(key=lambda e: -len(e["channels"]))

    # 2. 直近の他の日には出ていなかったのに、今日は複数人が触っている
    past = [d for d in day_names[:-1] if d in hist]
    newcomers = []
    for r in rows[:25]:
        if r["channels"] < 2:
            continue
        if past and all(hist[d].get(r["canonical"], 0) == 0 for d in past):
            newcomers.append({"game": r["game"], "channels": r["channels"],
                              "videos": r["videos"]})

    # 3. 単純に、多くの配信者が同じ日に触ったもの
    wide = [{"game": r["game"], "channels": r["channels"], "videos": r["videos"]}
            for r in rows[:10] if r["channels"] >= 4]

    return {"events": events[:8], "newcomers": newcomers[:8], "wide": wide[:8]}


def find_drift(videos, idx, limit=12):
    """続編が、前作と同じ行に数えられていないか探す。

    2026-09-18に、発売初日の『空の軌跡 the 2nd』の配信20本が、前作
    『空の軌跡 the 1st』として数えられていた。辞書に『the 2nd』が
    無かったので、名前の前半だけが一致して前作に吸い込まれていた。

    これは未知タイトル一覧（/admin/）には出ない種類の事故である。判定
    そのものは成功していて、行き先だけが違うからだ。だから別に見張る。

    見張り方: 冒頭の【】に書かれた名前が「登録してある名前＋数字」の形に
    なっていて、しかもその書き方がそのゲームの配信者の3分の1以上を
    占めているとき、辞書に足りない続編があると見る。
    数字を条件にしているのは、続編・章・版の区別がほぼ必ず数字で
    書かれるから。『【モンスト参加型】』のような書き足しは数字が無いので
    出てこない。割合で足切りするのは、『【マイクラ1.21】』のような
    バージョン表記が1〜2人ぶん混ざっても騒がないようにするため。
    """
    ORD = re.compile(r"[0-9]|1st|2nd|3rd|4th|ii|iii|iv")
    # ゲーム名 → 登録してある表記（詰めた形）
    known = defaultdict(set)
    for c, (g, _) in idx.exact.items():
        known[g].add(c)
    for lst in idx.bucket.values():
        for c, _sp, g, _p in lst:
            known[g].add(c)

    ways = defaultdict(lambda: defaultdict(set))   # game -> 書かれ方 -> 配信者
    total = defaultdict(set)                       # game -> 配信者ぜんぶ
    for v in videos:
        g, how = M.extract(v["title"], idx, fallback=True)
        if how != "dict":
            continue
        total[g].add(v["channel"])
        raw = M.leading_bracket(v["title"], idx.ng)
        if not raw:
            continue
        c = M.compact(raw)
        if len(c) < 3 or c in known.get(g, ()):
            continue
        for k in known.get(g, ()):
            if len(k) < 3 or k not in c:
                continue
            rest = c.replace(k, "", 1)
            if rest and ORD.search(rest):
                ways[g][raw].add(v["channel"])
            break

    out = []
    for g, w in ways.items():
        n_all = len(total[g]) or 1
        for raw, chans in w.items():
            if len(chans) >= 3 and len(chans) * 3 >= n_all:
                out.append({"game": g, "written": raw, "channels": len(chans),
                            "of": n_all, "example": sorted(chans)[:3]})
    out.sort(key=lambda d: -d["channels"])
    return out[:limit]


# ------------------------------------------------------------ 見落とし候補
# なぜ要るか（2026-09-25）
#
#   たろちんさんから「Pogostuck は集計できているか」と聞かれて調べたところ、
#   5チャンネルが配信していたのに1本も数えられていなかった。しかも
#   **毎朝のアラートにも出ていなかった。** 理由は2つある。
#
#   (1) 「確認待ち」に入るのは、タイトルの**先頭**に【】があるものだけ。
#       match.leading_bracket() が先頭しか見ないのは、末尾の【】が
#       配信者名・事務所名であることが多いからで、これは正しい判断。
#       だが結果として、
#         「…ついに壊れる【Pogostuck/標準】」  → 末尾なので見ない
#         「ポゴ2で一発アウト」               → 括弧が無いので見ない
#       が、どこにも記録されないまま消えていた。
#   (2) 先頭に【】があった2本は拾われたが、片方は「Pogostuck」、
#       片方は「ポゴ」。**別の語として1chずつに分かれ、**
#       3ch以上という知らせる条件に届かなかった。
#
#   つまり「確認待ち」だけでは、見落としは人が気付くまで残る。
#   実際に『デスゲームの報告書』は19日間、Pogostuck は数か月それだった。
#
# そこで、括弧の位置を問わず、タイトルの中の「名前らしき部分」を全部見る
# 見張りを別に置く。判定を変えるわけではないので、順位には一切影響しない。
# 出るのは管理ページと leads.json だけで、辞書に足すかどうかは人が決める。
#
#   A案（near）カタログのゲーム名の頭と一致する語。
#       「Pogostuck」→『Pogostuck: Rage With Your Friends』のように、
#       **正式名を提案できる**ので確度が高い。1チャンネルでも出す。
#   B案（wide）カタログに無い語で、3チャンネル以上が使っているもの。
#       『デスゲームの報告書』『Feign』のように「英語名はカタログにあるが
#       日本語名が無い」型と、そもそもカタログに無い新作がここに出る。
#
# ノイズ（配信のラベル・事務所名・配信者名）は、
#   blocklist.json / match.CHANNEL_HINTS / 監視チャンネル名 で落とす。
# 落としきれない語が出たら blocklist.json に足す。足すほど静かになる。

MISS_BR = re.compile(r"[【〖『「《\[]([^】〗』」》\]]{2,40})[】〗』」》\]]")
MISS_TAG = re.compile(r"[#＃]([^\s#＃【】、。,／/]{2,30})")
MISS_SPLIT = re.compile(r"[/／|｜]")


def miss_tokens(title):
    """タイトルから「ゲーム名かもしれない部分」を取り出す。括弧の位置は問わない。

    【Pogostuck/標準】のような「ゲーム名＋自分用の印」は / で割る。
    割らないと『pogostuck標準』という一致しない語になってしまう。
    """
    out = []
    for m in MISS_BR.finditer(title):
        for part in MISS_SPLIT.split(m.group(1)):
            part = part.strip()
            if part:
                out.append(part)
    out += [m.group(1).strip() for m in MISS_TAG.finditer(title)]
    return out


def _miss_blocklist():
    """見落とし候補の一覧からだけ消す語。判定には使わないので足しても安全。

    blocklist.json のほうは判定にも使われる。そちらに短い英単語を足すと
    looks_like_noise() がその語を全部取り除いてしまうため、たとえば "live" を
    足すと『Live A Live』が『a』になって丸ごと捨てられる。だから
    「一覧に出したくないだけ」の語は、判定に触らないこちらに分けてある。
    """
    words = (read_json(DATA / "miss_blocklist.json", {}) or {}).get("語", [])
    exact, part = set(), set()
    for w in words:
        # 頭に `=` を付けた語は、字数に関係なく**完全一致だけ**で消す（2026-11-14）。
        # 英字の `pokemon` は7字で部分一致になり、`pokemonlegendsza` のような
        # 本当の穴の語まで消してしまうので入れられなかった。朝の窓が4回同じ提案を
        # 上げてきたのは、仕組みのほうにこの手段が無かったから。
        if str(w).startswith("="):
            c = M.compact(str(w)[1:])
            if c:
                exact.add(c)
            continue
        c = M.compact(w)
        if not c:
            continue
        # **字数は「書いたとおりの字数」で数える。** 詰めた形で数えていたため、
        # 2026-10-07に「オータムセール」が効かなかった。compact() は長音符「ー」も
        # 落とすので7字が5字になり、6字の線を割って完全一致あつかいになっていた。
        # 候補に出ていたのは「STEAMオータムセール」で、完全一致では消えない。
        # 照合そのものは詰めた形で行うので、集合に入れるのは c のまま。
        if len(M.norm(w).strip()) >= 6:
            part.add(c)
        else:
            exact.add(c)
    return exact, part


def _miss_noise():
    """配信者名と事務所名（詰めた形）。ゲーム名でないものを落とすのに使う。"""
    orgs, names = set(), set()
    for c in read_json(DATA / "channels_enriched.json", []) or []:
        a = M.compact(c.get("affiliation") or "")
        if len(a) >= 3:
            orgs.add(a)
        for k in ("name", "title"):
            n = M.compact(c.get(k) or "")
            if len(n) >= 3:
                names.add(n)
    return orgs, names


def find_misses(videos, idx, tagged=None):
    """辞書に無いまま数えられていない語を探す。順位には影響しない見張り。"""
    tagged = tagged or {}
    orgs, names = _miss_noise()
    ng_exact, ng_part = _miss_blocklist()
    # 辞書に登録済みの表記（詰めた形）。ここに在る語は「辞書の穴」ではない
    known = set(idx.exact)
    for lst in idx.bucket.values():
        for c, _sp, g, _p in lst:
            known.add(c)
    # カタログの正式名。前方一致で正式名を提案するのに使う
    cat = {}
    for g in M.catalogue():
        cat.setdefault(M.compact(g["name"]), g["name"])

    seen = defaultdict(lambda: {"word": "", "chs": set(), "n": 0, "ex": []})
    for v in videos:
        _g, how = M.extract(v["title"], idx, fallback=True)
        if how in ("dict", "multi") or v["id"] in tagged:
            continue
        for tk in miss_tokens(v["title"]):
            c = M.compact(tk)
            if len(c) < 3 or c.isdigit() or M.looks_like_noise(c, idx.ng):
                continue
            if c in known or c in names or c in cat or c in ng_exact:
                continue
            if any(o in c for o in orgs) or any(h in c for h in M.CHANNEL_HINTS):
                continue
            if any(w in c for w in ng_part):
                continue
            e = seen[c]
            e["word"] = e["word"] or tk
            e["chs"].add(v.get("channel") or "")
            e["n"] += 1
            if len(e["ex"]) < 3:
                e["ex"].append({"t": v["title"], "c": v.get("channel") or "",
                                "u": f"https://www.youtube.com/watch?v={v['id']}"})

    near, wide = [], []
    for c, e in seen.items():
        sug = []
        if len(c) >= 6:
            for key, name in cat.items():
                if not key.startswith(c) or key == c:
                    continue
                # 単語の切れ目で終わっているものだけ。『pogostuck』は
                # 『pogostuck:rage…』の "rage" の直前で切れるので通る。
                km, ks = M.compact_map(name)
                if len(ks) > len(c) and ks[len(c)]:
                    sug.append(name)
        row = {"word": e["word"], "channels": len(e["chs"]), "n": e["n"],
               "examples": e["ex"]}
        if sug and len(sug) <= 3:
            near.append(dict(row, kind="near", suggest=sorted(sug)[:2]))
        elif len(e["chs"]) >= MISS_ALERT:
            wide.append(dict(row, kind="wide", suggest=[]))
    near.sort(key=lambda r: (-r["channels"], -r["n"]))
    wide.sort(key=lambda r: (-r["channels"], -r["n"]))
    return near[:MISS_NEAR] + wide[:MISS_WIDE]


def series_sig(channel_id: str, title: str) -> str:
    """連番シリーズをまとめるための署名。1人の連投で順位が動かないようにする。

    署名に配信者を含める。以前はタイトルだけで作っていたので、
    別々の配信者が同じ言い回しを使っただけで1件にまとめられていた
    （「【Minecraft】久しぶりの…」を2人が同じ日に出した、など）。
    2人が配信したなら2件である。

    まとめる範囲は集計の窓（直近24時間）と同じ。数日おきに続く長期シリーズは
    そもそも別の日に入るので、まとまらずに毎回数えられる。
    ここで1件になるのは「同じ人が同じ日に、続きものを何本も出した」場合だけ。
    """
    return (channel_id or "") + "|" + M.compact(re.sub(r"[0-9#＃]+", "", title))[:16]


TAG_MIN_CHANNELS = 3     # そのタグを使っている配信者が何人いれば企画とみなすか
TAG_MIN_EVIDENCE = 3     # うち、ゲーム名を書いてくれた動画が何本必要か
TAG_AGREE = 0.8          # そのうち何割が同じゲームを指していれば採用するか


_TAG_HIST = {}
_TAG_TITLES = None
_TAG_EXTRACT = {}


def _tag_history(tags, idx):
    """タグごとに、手元の30日ぶん（data/daily）でゲーム名が判定できた動画の内訳。

    ★なぜ要るか（2026-11-30）。事務所名・ユニット名・個人名のタグ
    （#hololive #FLOWGLOW #輪堂千速）でも引き継ぎが効いてしまった。
    ホロ年末CUP（マリオカート）の日は、#hololive を付けてゲーム名を書いた
    配信の8割以上がマリカになる。**その日だけ見ると企画タグと見分けがつかない。**
    その結果、競馬・部屋の片づけ・ドライブ・ホロライブの歴史の解説の4本が
    『マリオカート8 デラックス』として数えられていた。

    見分け方を「タグの字（CUP・杯・祭…）」にしなかったのは、企画名の付け方が
    毎回ちがうから（#にじONELIFE、#天下無双ARK）。代わりに**30日ぶんで見る。**
      ・企画タグ … 30日ぶん見ても同じ1つのゲーム（企画の期間しか使われない）
      ・事務所名・個人名のタグ … 30日ぶん見るといろいろなゲームに付いている
    だから「30日ぶんでも同じゲームが8割以上」のときだけ引き継ぐ。
    30日ぶんに1本も判定できた動画が無いタグ（今日初めて出た企画）は、今までどおり
    その日の条件だけで決める。

    手元のファイル全部を1回読んで、プロセスの中で覚えておく（過去の日のページを
    作り直すときも何度も呼ばれるため）。
    """
    global _TAG_TITLES
    if _TAG_TITLES is None:
        # 1回目だけ、全部のファイルからタグ → 題名の索引を作る（正規表現だけなので速い）
        _TAG_TITLES = defaultdict(dict)
        for f in sorted((DATA / "daily").glob("*.json")):
            for v in (read_json(f, {}) or {}).get("videos", []):
                vid, title = v.get("id"), v.get("title") or ""
                if not vid or "#" not in title and "＃" not in title:
                    continue
                for m in HASHTAG.finditer(title):
                    _TAG_TITLES[M.compact(m.group(1))][vid] = title
    for t in tags:
        if t in _TAG_HIST:
            continue
        c = Counter()
        for vid, title in (_TAG_TITLES.get(t) or {}).items():
            if vid not in _TAG_EXTRACT:
                _TAG_EXTRACT[vid] = M.extract(title, idx, fallback=True)
            g, how = _TAG_EXTRACT[vid]
            if how == "dict":
                c[g] += 1
        _TAG_HIST[t] = c
    return {t: _TAG_HIST.get(t) for t in tags}


def tag_games(videos, idx):
    """企画タグから、ゲーム名を書いていない配信のゲームを割り出す。

    大会や企画の配信は、題名がタグだけになりやすい。
    2026-09-19の #にじ遊戯王祭2026 は、13人が21本出していたのに、
    ゲーム名（遊戯王マスターデュエル）を書いていたのは6本だけだった。
    残りの15本はランキングに入らず、企画そのものが小さく見えていた。

    辞書に足して解ける問題ではない。企画名は毎回変わるし、事前には分からない。
    だから、その日のデータの中から答えを拾う。同じタグの配信のうち、
    ゲーム名を書いてくれた人が何を書いたかを見る。全員が同じゲームを
    書いているなら、書かなかった人も同じゲームである。

    安全のために3つ条件を置く。
      ・そのタグを3人以上が使っている（個人の口ぐせを拾わない）
      ・ゲーム名が判定できた動画が3本以上、しかも2人以上から出ている
      ・そのうち8割以上が同じゲームを指している
    判定に成功している動画は、絶対に書き換えない。足すのは「不明」だけ。
    """
    tags = defaultdict(lambda: {"ch": set(), "hit": Counter(),
                                "hit_ch": defaultdict(set), "miss": []})
    for v in videos:
        found = set()
        for m in HASHTAG.finditer(v["title"]):
            t = M.compact(m.group(1))
            if len(t) >= 4 and t not in TAG_NG:
                found.add(t)
        if not found:
            continue
        g, how = M.extract(v["title"], idx, fallback=True)
        if how == "multi":
            continue                           # まとめ動画はタグの引き継ぎにも使わない
        for t in found:
            e = tags[t]
            e["ch"].add(v.get("channel_id"))
            if how == "dict":
                e["hit"][g] += 1
                e["hit_ch"][g].add(v.get("channel_id"))
            else:
                e["miss"].append(v["id"])

    out, notes = {}, []
    cand = {}
    for t, e in tags.items():
        if len(e["ch"]) < TAG_MIN_CHANNELS or not e["miss"] or not e["hit"]:
            continue
        game, n = e["hit"].most_common(1)[0]
        if n < TAG_MIN_EVIDENCE or len(e["hit_ch"][game]) < 2:
            continue
        if n / sum(e["hit"].values()) < TAG_AGREE:
            continue
        cand[t] = (game, n)
    hist = _tag_history(set(cand), idx)
    for t, (game, n) in cand.items():
        e = tags[t]
        # ★30日ぶんでも同じゲームか（2026-11-30）。下の _tag_history を読むこと
        h = hist.get(t) or Counter()
        if h and (h.most_common(1)[0][0] != game
                  or h[game] / sum(h.values()) < TAG_AGREE):
            continue
        for vid in e["miss"]:
            out.setdefault(vid, game)
        notes.append({"tag": t, "game": game, "evidence": n,
                      "added": len(e["miss"]), "channels": len(e["ch"])})
    notes.sort(key=lambda x: -x["added"])
    return out, notes


def per_channel(cfg):
    """site_config.json の per_channel を倍率にする。未設定なら既定値。"""
    name = str((cfg or {}).get("per_channel") or PER_CHANNEL_DEFAULT)
    if name not in PER_CHANNEL:
        log(f"per_channel の値「{name}」は使えません。"
            f"{' / '.join(PER_CHANNEL)} のどれかにしてください。"
            f"今回は「{PER_CHANNEL_DEFAULT}」で動かします。")
        name = PER_CHANNEL_DEFAULT
    return PER_CHANNEL[name]


def discount(e, d):
    """1人の連投を割り引いた「件数」と「再生数」を出す。

    まず同じ人の同じ続きもの（series_sig）を1本にまとめ、そのうえで
    2本目以降を d 倍として数える。本数にも再生数にも同じ倍率をかける。
    再生数は、その人のいちばん伸びた1本を丸ごと、残りを d 倍で足す。
    d=1.0 なら以前と同じ、d=0.0 なら「1人につき1件・1本だけ」。
    """
    n = 0.0
    w = 0
    for sigs in e["by_ch"].values():
        vs = sorted(sigs.values(), reverse=True)
        n += 1 + d * (len(vs) - 1)
        w += vs[0] + round(d * sum(vs[1:]))
    return n, w


def tally(videos, idx, d=None):
    d = PER_CHANNEL[PER_CHANNEL_DEFAULT] if d is None else d
    games = defaultdict(lambda: {"raw": 0, "channels": set(),
                                 "by_ch": defaultdict(dict),
                                 "streams": [], "titles": [], "vids": [],
                                 "orgs": defaultdict(int)})
    unknown = []
    by_tag, _ = tag_games(videos, idx)
    for v in videos:
        g, how = M.extract(v["title"], idx, fallback=True)
        if how not in ("dict", "multi") and v["id"] in by_tag:
            g, how = by_tag[v["id"]], "dict"
        if how == "dict":
            e = games[g]
            e["raw"] += 1
            e["channels"].add(v["channel_id"])
            sig = series_sig(v.get("channel_id"), v["title"])
            cur = e["by_ch"][v["channel_id"]]
            cur[sig] = max(cur.get(sig, 0), v.get("views", 0))
            e["titles"].append(v["title"])
            e["vids"].append(v["id"])          # コメントを取る動画を選ぶのに使う
            e["orgs"][v.get("affiliation") or "個人・その他"] += 1
            if len(e["streams"]) < 12:
                e["streams"].append({"t": v["title"], "c": v["channel"],
                                     "ci": v.get("channel_id") or "",   # 引用元チャンネルへのリンク（2026-11-27）
                                     "u": f"https://www.youtube.com/watch?v={v['id']}",
                                     "th": v.get("thumb", ""), "v": v.get("views", 0)})
        elif how == "unknown":
            unknown.append({"title": v["title"], "guess": g, "channel": v["channel"],
                            "u": f"https://www.youtube.com/watch?v={v['id']}"})
    for e in games.values():
        e["n"], e["views"] = discount(e, d)
    return games, unknown


def choose_name(canonical, jp, titles, override):
    """英語名と日本語名のどちらで表示するかを、実際の配信タイトルから決める。
    配信者が『APEX』と書くならAPEX、『日本事故物件監視協会』と書くならそちら。"""
    if canonical in override:
        return override[canonical]
    if not jp or jp == canonical:
        return canonical
    blob = " ".join(M.compact(t) for t in titles)
    return jp if blob.count(M.compact(jp)) >= blob.count(M.compact(canonical)) else canonical


# ------------------------------------------------------------ 静的HTML
# ページの中身は、これまで全部JavaScriptで組み立てていた。
# そのため <script> を除いたHTMLには380文字しか無く、ゲーム名もコラム本文も
# 1文字も入っていなかった。検索エンジンはJavaScriptを動かして読むが後回しに
# されるし、それ以外の読み手にはそもそも届かない。
# このサイトが拾えるはずの検索は「ゲーム名 + 配信」なのに、そのゲーム名が
# HTMLに無いのは致命的なので、同じ中身をHTMLとしても書き出しておく。
# JavaScriptが動く環境では、読み込み後に同じ内容で描き直される。

def e(s):
    return html.escape(str(s if s is not None else ""))


# まとめ（週・月）の本文だけ、**ここ** を太字にする。
# （2026-10-05 たろちんさん）
#
#   > 企画タグやゲーム名などは太字にしたほうが可読性が上がると思う。
#   > 長文になると目が滑る
#
# まとめは毎日のコラムより長く、ゲーム名・企画名・配信者名が何度も出てくる。
# そこに目印があると、読む人が「どこの話か」を拾い直せる。
# **HTMLを書けるようにするわけではない。** 先にエスケープしてから、
# この目印だけを戻す。だから本文に <b> と書いてもそのまま文字として出る。
BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)


def rich(s):
    """エスケープしたうえで、**ここ** だけ太字にする。"""
    return BOLD.sub(r"<strong>\1</strong>", e(s))


def plain(s):
    """太字の目印を外す。RSSやメタ情報など、HTMLにしない場所用。"""
    return BOLD.sub(r"\1", str(s if s is not None else ""))


def bold_warn(c):
    """まとめの太字の書き方を見て、注意だけ返す。載せるかどうかには影響しない。

    閉じ忘れが怖くて足した（2026-10-05）。`**` が奇数個あると、
    BOLD は左から対にしていくので最後の `**` が対を失い、
    **ページに `**` がそのまま文字として出る。** ビルドは成功するので
    誰も気づかない。だからここで数えて、Actionsのログに出す。

    title・card・小見出し(h) に書いても文字は出ない（plain を通してある）が、
    書いた人は太字になると思っているので、そこも知らせる。
    """
    out = []

    def count(label, s):
        n = str(s or "").count("**")
        if n % 2:
            out.append(f"{label} の `**` が{n}個（奇数）です。閉じ忘れると "
                       "`**` がそのまま出ます")
        if n // 2 > 4:
            out.append(f"{label} の太字が{n // 2}か所あります。"
                       "1段落2〜4か所までの決まりです")

    if str(c.get("lead") or "").strip():
        count("lead", c["lead"])
    for i, sec in enumerate(c.get("sections") or [], 1):
        if not isinstance(sec, dict):
            continue
        for j, para in enumerate(str(sec.get("body") or "").split("\n"), 1):
            if para.strip():
                count(f"{i}番目の section の{j}段落目", para)
        if "**" in str(sec.get("h") or ""):
            out.append(f"{i}番目の section の小見出しに `**` があります。"
                       "小見出しは太字にできません")
    if "**" in str(c.get("title") or ""):
        out.append("title に `**` があります。title は太字にできません")
    card = c.get("card") or {}
    for k, v in (card.items() if isinstance(card, dict) else []):
        if "**" in json.dumps(v, ensure_ascii=False):
            out.append(f"card.{k} に `**` があります。カードは太字にできません")
    return out


def man(n):
    n = int(n or 0)
    if n >= 100000:
        return f"{n // 10000}万"
    if n >= 10000:
        return f"{n / 10000:.1f}万"
    return f"{n:,}"


def nav_html(data, home):
    """ページ上部のリンク。JavaScriptなしでも出るように、HTMLにも書いておく。
    「このサイトについて」はフッターだけだと見つけてもらえない。"""
    a = []
    if data.get("mode") == "page":
        a.append((home, "今日のランキングへ"))
        a.append((home + "new/", "新作ウォッチ"))
        a.append((home + "matome/", "週・月のまとめ"))
        a.append((home + "archive/", "これまでの記録"))
        a.append((home + "g/", "ゲーム別"))
        a.append((home + "search/", "ゲームを探す"))
    elif data.get("mode") == "archive":
        a.append((home, "今日のランキング"))
        a.append((home + "new/", "新作ウォッチ"))
        a.append((home + "matome/", "週・月のまとめ"))
        a.append((home + "search/", "ゲームを探す"))
        a.append((home + "about/", "このサイトについて"))
    elif data.get("mode") == "admin":
        return ""
    else:
        if data.get("view") == "archive":
            a.append((home, "今日のランキングへ"))
        # ★新作ウォッチ（2026-11-19）。毎日見に来てほしいページなので先頭に置く
        a.append((home + "new/", "新作ウォッチ"))
        a.append((home + "matome/", "週・月のまとめ"))
        a.append((home + "next/", NEXT_TITLE))
        a.append((home + "archive/", "これまでの記録"))
        a.append((home + "g/", "ゲーム別"))
        a.append((home + "search/", "ゲームを探す"))
        a.append((home + "about/", "このサイトについて"))
    return "".join(f'<a href="{e(u)}">{e(t)}</a>' for u, t in a)


def enrich_column(column, rows):
    """コラムに画像とSteamリンクを持たせる。

    表示側でランキングから同名を探す作りにしていた時期は、取り上げたゲームが
    31位以下に落ちた瞬間に画像が消えていた（8/29のみんなのGOLF）。
    順位に関係なく出したいので、30位で切る前の全ゲームから引く。

    過去の日のページを作り直すときにも同じ処理が要る。ここを今日のぶんだけに
    していたため、記録に残ったコラムのサムネイルが全部消えていた（2026-09-15）。
    """
    if not column:
        return column

    # ★「推し」の枠の呼び方を持たせる（2026-11-19）。型紙のJSが読む。
    #   呼び方そのものは common.py の FRAMES に1か所だけ置いてある。
    fr = column_frame(column)
    if fr:
        column["frame"] = {k: fr[k] for k in ("title", "title_past", "note", "badge")}

    # ★「直し」は**サイトに出さない**（2026-10-17 たろちんさん）。
    #
    # コラムのJSONに、その日たろちんさんが直した所を書き残している
    # （どこ／前／後／なぜ）。あれは**リポジトリの中だけの覚え書き**で、
    # 読者に見せるものではない。下の blob でページに丸ごと埋め込まれるので、
    # ここで外す。外し忘れると、**没にした見出しと、没にした理由が
    # ページのソースに出る。**
    #
    # 集めるのは scripts/column_fixes.py。元のJSONは書き換えないので、
    # ここで pop しても記録は消えない（読み込んだ辞書から外すだけ）。
    column.pop("直し", None)
    # ★「声」も同じ（2026-11-12）。XやSteamのレビューから**何を読んで、
    # どの言葉をそのまま使ったか**の覚え書き。Grokの答えの要約も入る。
    # 読者に見せるものではないので、ここで外す。
    column.pop("声", None)

    cr = next((r for r in rows if r["game"] == column.get("game")), None)
    if cr:
        st = cr.get("streams") or []
        if st and st[0].get("th"):
            column["hero"] = st[0]["th"]
            # 画像を借りた相手。出どころを書かずに使わないため、
            # サムネイルと一緒に必ず持ち回る。
            column["hero_by"] = st[0].get("c", "")
        # Xに貼る画像用。小さいものを3枚並べる。1枚を大きく使うより、
        # 借りている度合いが下がる。出どころは1枚ずつ添える。
        # ★**1チャンネル1枚**（2026-11-28）。同じチャンネルが同じサムネイルで
        #   2本出していると（びりQさんのアズールプロミリア）、3枚のうち2枚が
        #   同じ絵になっていた。再生数の多い順のまま、2本目以降は飛ばす。
        #   3チャンネルに満たない日は、2枚・1枚のまま出す（同じ絵で埋めない）。
        pics, seen_ch = [], set()
        for s in st:
            ch = s.get("ci") or s.get("c")
            if not s.get("th") or ch in seen_ch:
                continue
            seen_ch.add(ch)
            pics.append({"th": s.get("th", ""), "by": s.get("c", "")})
            if len(pics) == 3:
                break
        column["pics"] = pics
        if cr.get("steam"):
            column["steam"] = cr["steam"]
    if not column.get("hero"):
        # ランキングに1本も無いゲーム（配信が終わって24時間を過ぎた等）でも、
        # 出典のYouTube動画からサムネイルを作れる。コラムの game の書き方が
        # ランキングの表記とずれている日も、ここで拾える。
        for src in column.get("sources") or []:
            m = re.search(r"(?:youtube\.com/watch\?v=|youtu\.be/)([\w-]{11})",
                          str(src.get("u", "")))
            if m:
                column["hero"] = f"https://i.ytimg.com/vi/{m.group(1)}/mqdefault.jpg"
                column["hero_by"] = column.get("hero_by", "")
                break
    return column


def _pick_stale(col, data):
    """そのコラムが、そのページの日付より前に書かれたものか。"""
    if not col:
        return False
    return col.get("date", data.get("date")) != data.get("date")


def pick_title(col, data):
    fr = column_frame(col)
    past = fr["title_past"] if fr else "注目ゲーム"
    if data.get("view") == "archive":
        return f"この日の{past}"
    if _pick_stale(col, data):
        d = col["date"]
        return f"{int(d[5:7])}月{int(d[8:10])}日の{past}"
    return fr["title"] if fr else "今日の注目ゲーム"


def pick_note(col, data):
    fr = column_frame(col)
    if fr:
        return fr["note"]
    if data.get("view") == "archive" or _pick_stale(col, data):
        return "この日、数字が動いた理由"
    return "なぜ今このゲームが伸びているのか"


def ssr_pick(col):
    """コラム。サイトでいちばん読まれる部分なので、必ずHTMLに出す。"""
    if not col:
        return ""
    parts = []
    if col.get("hero"):
        parts.append(f'<img class="heroimg" src="{e(col["hero"])}" alt="" loading="lazy">')
    # ★本文に改行があれば段落に割る（2026-11-04 たろちんさん）。
    #   それまでは1つの <p> に流し込んでいたので、改行を書いても空白に
    #   潰れて**何も起きていなかった**（9-22から10-27までに6本、改行入りが
    #   書かれていたが、どれも1かたまりで出ていた）。
    #
    # ★**カードのほう（make_card.py）はわざと1かたまりのままにしてある。**
    #   実測したら、段落を入れると文字が1段小さくなり、
    #   350字＋3段落＋サムネイル3枚で本文が切れた。
    #
    #       段落なし 359字 → 21px  入る
    #       3段落   359字 → 15px  **切れる**
    #       2段落   253字 → 21px  入る
    #       段落なし 253字 → 24px  入る
    #
    #   カードは読むものではなく見るものなので、300字が1かたまりでも困らない。
    #   **読みやすさが要るのはサイトのページのほう**なので、そちらだけ割る。
    fr = column_frame(col)
    body = ['<div class="ptxt">',
            # ★コラムの札（2027-01-02）: PICK UP のかわりに、いま伸びてるゲームと同じ札（新作・じわじわ・再び注目…）
            (f'<span class="badge kb {e(col.get("kind"))}">{e(col.get("kind_label"))}</span>'
             if col.get("kind_label") and not fr else
             f'<span class="badge{" oshi" if fr else ""}">{e(fr["badge"]) if fr else "PICK UP"}</span>'),
            f'<div class="g">{e(col.get("game"))}</div>',
            f'<div class="hl">{POINT}{e(col.get("headline"))}</div>',
            *[f'<p>{e(x)}</p>'
              for x in str(col.get("body") or "").split("\n") if x.strip()],
            '<label for="colmore" class="more">続きを読む</label>']
    people = col.get("people") or []
    if people:
        body.append('<div class="who">'
                    + "".join(f"<span>{e(x)}</span>" for x in people) + "</div>")
    srcs = col.get("sources") or []
    if srcs:
        body.append('<div class="src">' + "".join(
            f'<a href="{e(s.get("u"))}" target="_blank" rel="noopener">{e(s.get("t"))}</a>'
            for s in srcs) + "</div>")
    body.append("</div>")
    return ("".join(parts) + "".join(body))


def ssr_notes(col):
    """今日の見どころ。JavaScriptが動かなくても読めるようにする。

    カードに出ているのは、サムネイル・ゲーム名・倍率・件数だけ。
    **そこから読み取れないこと**を短い文で足す場所（2026-09-26 たろちんさん）。
      「GAMEゆうなchの新作『ダービースタリオン2』配信に注目」
      「2年以上前のゲームである『風来のシレン6』が上昇」
    書くのは人（朝の定期実行）で、ここは受け取って並べるだけ。
    """
    ns = [str(x).strip() for x in ((col or {}).get("notes") or []) if str(x).strip()]
    return "".join(f"<li>{e(n)}</li>" for n in ns[:NOTES_MAX])


def ssr_hot(rising, archive=False):
    """急上昇のカード。JavaScriptが動かなくても読めるようにする。

    ここはこのサイトの主役なので、検索エンジンにも中身が渡るようにしておく。
    JSが動けば同じ内容で描き直される。
    """
    out = []
    day = "この日" if archive else "今日"
    for r in rising or []:
        st = (r.get("streams") or [{}])[0]
        th = st.get("th") or ""
        # JS側の toFixed(1) と同じ丸め方にする（6.25 は 6.3）。Pythonの書式指定は
        # 6.2 にするので、そのままだと読み込んだ直後に数字がチラッと変わる。
        mul = math.floor((r.get("growth") or 1) * 10 + 0.5) / 10
        img = (f'<img src="{e(th)}" alt="" loading="lazy">' if th
               else '<span class="ph"></span>')
        out.append(
            '<article class="hotcard"><span class="hbtn"><span class="hth">'
            f'{img}<span class="mul">×{mul:.1f}</span></span>'
            f'<span class="hbody"><span class="n">{e(r["game"])}</span>'
            f'<span class="delta"><span>ふだん {r.get("base")}件</span>'
            f'<b>{day} {r["videos"]}件</b></span>'
            f'<span class="f"><span>{r["channels"]}チャンネルが配信</span>'
            f'<span>{man(r["views"])}回 視聴</span></span></span></span></article>')
    return "".join(out)


def ssr_hot2(hot):
    """いま伸びてるゲーム（2027-01-02）。テンプレートの JS と同じ形で書き出す。"""
    out = []
    for i, r in enumerate(hot or []):
        st = (r.get("streams") or [{}])[0]
        th = st.get("th") or ""
        j = r.get("jiwa")
        g = math.floor((r.get("growth") or 1) * 10 + 0.5) / 10
        if j:
            big = f'<span class="v2m"><b>{j["fresh"]}</b><span>人が新しく遊んだ</span></span>'
            small = f'この{j["days"]}日で ・ 毎日{j["daily"]}人前後が配信'
        elif g >= 1.2:
            big = f'<span class="v2m"><span>ふだんの</span><b>×{g:.1f}</b></span>'
            small = f'{r["channels"]}人が配信 ・ {man(r["views"])}回 視聴'
        else:
            big = f'<span class="v2m"><b>{r["channels"]}</b><span>人が配信</span></span>'
            small = f'{man(r["views"])}回 視聴'
        img = (f'<img src="{e(th)}" alt="" loading="lazy">' if th else '<span class="ph"></span>')
        out.append(
            f'<article class="hotcard{" big" if i == 0 else ""}"><span class="hbtn"><span class="hth">'
            f'{img}<span class="kb {e(r.get("kind"))}">{e(r.get("label"))}</span></span>'
            f'<span class="hbody"><span class="n">{e(r["game"])}</span>{big}'
            f'<span class="f"><span>{small}</span></span>'
            + (f'<span class="v2t">{e(st.get("c"))}「{e(str(st.get("t") or "")[:46])}」</span>' if st.get("t") else "")
            + '</span></span></article>')
    return "".join(out)


def ssr_kikaku(items):
    """いま盛り上がってる企画（2027-01-02。scripts/kikaku.py）。"""
    out = []
    for k in items or []:
        ev = k.get("kind") == "企画"
        nums = (f'{k["v"]}本 ・ {man(k["views"])}回 視聴' if ev
                else f'{k["ch"]}人が参加 ・ {man(k["views"])}回 視聴 ・ ふだんの×{k["growth"]:.1f}')
        gs = "".join(f"<span>{e(g)}</span>" for g in k.get("games") or [])
        out.append(
            f'<article class="kk"><span class="kc">{"イベント" if ev else "タグ"}</span>'
            f'<b>{e(k["name"])}</b><span class="kn">{nums}</span>'
            + (f'<span class="kw">{e(k["what"])}</span>' if k.get("what") else "")
            + (f'<span class="kg">{"走ったゲーム" if ev else "遊ばれたゲーム"}：{gs}</span>' if gs else "")
            + "</article>")
    return "".join(out)


def ssr_rows_top(rows):
    """トップの「みんなが遊んでるゲーム」（2027-01-02）。30位まで書き、11位からは押すと開く。"""
    out = []
    for i, r in enumerate(rows[:30]):
        st = (r.get("streams") or [{}])[0]
        th = st.get("th") or ""
        out.append(
            f'<div class="lrow{" more-row" if i >= 10 else ""}"><span class="rkw">'
            f'<span class="rk2">{r["rank"]}</span>{ssr_mv(r)}</span>'
            + (f'<img src="{e(th)}" alt="" loading="lazy">' if th else "")
            + f'<span class="nm2"><b>{e(r["game"])}</b>'
              f'<span>{r["videos"]}件 ・ {r["channels"]}ch ・ {man(r["views"])}回</span></span>'
              "</div>")
    return "".join(out)


def ssr_arch(archive, home):
    """これまでの記録の一覧。JavaScriptが動かなくても読めるようにする。

    ここに並べるのは、その日の上位ゲームではなく**その日の急上昇**。
    32日ぶんで数えたところ、上位5に出たゲームは24種類しかなく、
    Apexは32日中32日、ストリートファイター6は31日、マイクラは27日出ていた。
    前日と同じ顔ぶれが平均3.7/5。**一覧に並べても、ほぼ同じ行が続くだけ**だった。
    同じ日数で急上昇3に出たゲームは63種類、前日と同じ顔ぶれは平均0.4/3。
    「次に流行るゲーム」を見にくるサイトの記録としては、こちらが中身になる
    （2026-09-26 たろちんさん）。
    """
    out = []
    for en in archive or []:
        col = en.get("column") or {}
        gs = "".join(
            f'<span class="g">{e(g["game"])}'
            f'<span class="mu">×{math.floor((g.get("growth") or 1) * 10 + 0.5) / 10:.1f}</span>'
            '</span>' for g in (en.get("hot") or []))
        if not gs:      # 倍率を出せない日（データが足りない古い日）は、これまでどおり上位を出す
            gs = "".join(f'<span class="g">{e(g["game"])}</span>'
                         for g in (en.get("top") or [])[:3])
        out.append(
            f'<a class="day" href="{home}d/{e(en["date"])}/">'
            f'<span class="dt">{e(en["date"].replace("-", "."))}</span><span class="bd">'
            + (f'<span class="hl">{e(col.get("game", ""))}｜{e(col.get("headline", ""))}</span>'
               if col else "")
            + f'<span class="gs">{gs}</span>'
            f'<span class="st">配信 {en["videos"]}本 / {en["channels"]}ch / {en["games"]}ゲーム</span>'
            '</span></a>')
    return "".join(out)


def ssr_mv(r):
    """順位の上下の印（JavaScriptが動かなくても出る形）。

    型紙の mv() と**同じ見た目**にする。片方だけ直すと、JSが動く前と
    動いた後で印が変わってしまう。
    """
    m = r.get("mv") or None
    if not m:
        return ""
    if m["t"] == "new":
        return ('<span class="rkmv new" title="当サイトの集計に入ったのは'
                '今回が初めてです">NEW</span>')
    was = (f'前の24時間は{m["p"]}位' if m.get("p") else "前の24時間は30位より下")
    if m["t"] == "in":
        return f'<span class="rkmv up" title="{was}でした">↑</span>'
    if m["t"] == "same":
        return f'<span class="rkmv same" title="{was}。同じ順位です">−</span>'
    up = m["t"] == "up"
    cls = ("up" if up else "down") + (" hot" if m.get("hot") else "")
    return (f'<span class="rkmv {cls}" title="{was}でした">'
            f'{"↑" if up else "↓"}{m["d"]}</span>')


def ssr_cards(rows):
    """上位3件のカード。"""
    out = []
    for r in rows[:3]:
        st = (r.get("streams") or [{}])[0]
        th = st.get("th") or ""
        out.append(
            f'<div class="gcard"><span class="th">'
            + (f'<img src="{e(th)}" alt="" loading="lazy">' if th else "")
            + f'<span class="rank">{r["rank"]}</span>'
            + (f'<span class="mvc">{mvh}</span>' if (mvh := ssr_mv(r)) else "")
            + "</span>"
            f'<span class="gm"><b>{e(r["game"])}</b>'
            f'<span class="nums"><i>{r["videos"]}</i>件 <i>{r["channels"]}</i>ch '
            f'<i>{man(r["views"])}</i>回</span>'
            + (f'<span class="tp">{e(st.get("c"))}「{e(st.get("t"))}」</span>' if st.get("t") else "")
            + "</span></div>")
    return "".join(out)


def ssr_rows(rows):
    """4位以下の一覧。ゲーム名と件数を、文字としてHTMLに残すのが目的。"""
    out = []
    for r in rows[3:]:
        st = (r.get("streams") or [{}])[0]
        th = st.get("th") or ""
        out.append(
            f'<div class="lrow"><span class="rkw">'
            f'<span class="rk2">{r["rank"]}</span>{ssr_mv(r)}</span>'
            + (f'<img src="{e(th)}" alt="" loading="lazy">' if th else "")
            + f'<span class="nm2"><b>{e(r["game"])}</b>'
              f'<span>{r["videos"]}件 ・ {r["channels"]}ch ・ {man(r["views"])}回</span></span>'
              "</div>")
    return "".join(out)


KEEP_DAYS = 30      # YouTubeのAPI規約で、配信タイトルなどを保存できる上限


def warn_bad_column_names():
    """data/columns/ に、日付でない名前のJSONが混ざっていないか（2026-10-15 追加）。

    たろちんさん ──

      > 毎朝のコラムを書く窓が「column-2026-10-15.json」といった
      > githubで読めないファイル名でコラムのファイルを出力してきた

    **ここが黙っているのが一番まずい。** build_site は
    `data/columns/<日付>.json` を決め打ちで開くので、名前が違うファイルは
    無視され、`COLUMN_FALLBACK_DAYS` の仕組みで**前の日のコラムがそのまま出る。**
    エラーも空白も出ないので、サイトを見ても気づけない。
    上がってしまったときに気づけるよう、ここで名指しする。

    渡す前に止めるほうは `check_column.py` の `name_problem()`。
    """
    pats = (("columns", r"\d{4}-\d{2}-\d{2}", "<その日>.json（例 2026-10-15.json）"),
            ("columns/weekly", r"\d{4}-\d{2}-\d{2}", "<その週の月曜>.json"),
            ("columns/monthly", r"\d{4}-\d{2}", "<その月>.json（例 2026-10.json）"),
            ("columns/yearly", YEARLY_KEY, "<年>.json か <年>-H1.json（例 2026.json）"))
    for sub, pat, how in pats:
        d = DATA / sub
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            if not re.fullmatch(pat, f.stem):
                log(f"⚠️ data/{sub}/{f.name} は名前が日付になっていないので"
                    f"読み込まれません。{how} に変えてください")


def purge_old(site_url):
    """30日を過ぎた記録から、YouTubeから取った文字（配信タイトル・チャンネル名・
    サムネイル）を消す。ゲーム名と件数──こちらが数えた結果──だけを残す。

    YouTubeの開発者ポリシーにこう定められている。
      「API Clients may store all other types of Authorized Data ...
        for no longer than 30 calendar days. After 30 calendar days,
        the API Client must either delete or refresh the stored data.」
    再生数などの数値は別枠だが、配信タイトルとチャンネル名はこれに当たる。

    独自に計算したスコアや集計値の公開は、ポリシーが明示的に認めている。
    なので「その日どのゲームが何件配信されたか」は残せる。消すのは、
    YouTubeから借りてきた文字と画像のほうだけ。

    元の日別ファイル（data/daily/）も同時に消す。あちらが本体なので、
    ページだけ消しても意味がない。
    """
    limit = (datetime.now(JST) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    gone = 0
    for f in sorted((DATA / "daily").glob("*.json")):
        day = f.stem
        if len(day) == 10 and day < limit:
            f.unlink()
            gone += 1
    if gone:
        log(f"30日を過ぎた収集ファイルを {gone} 日分削除しました（〜{limit}）")

    fixed = 0
    for d in sorted((SITE / "d").glob("*")):
        if not d.is_dir() or d.name >= limit:
            continue
        page = d / "index.html"
        if not page.exists():
            continue
        h = page.read_text(encoding="utf-8")
        key = "const DATA = "
        if key not in h:
            continue
        try:
            obj, _ = json.JSONDecoder().raw_decode(h[h.index(key) + len(key):])
        except ValueError:
            continue
        if obj.get("purged"):
            continue
        # ranking だけでなく rising・spread にも同じ配信一覧が入っている。
        # 1か所ずつ書くと取りこぼすので、まるごと歩いて外す。
        def strip(node):
            if isinstance(node, dict):
                node.pop("streams", None)
                for v in node.values():
                    strip(v)
            elif isinstance(node, list):
                for v in node:
                    strip(v)
        for k in ("ranking", "rising", "spread", "momentum"):
            strip(obj.get(k))
        # コラムは扱いを分ける。本文も出典もこちらが書いた記事の一部で、
        # 出典を消すと「裏が取れることが読者に確認できる」という
        # このサイトの土台が崩れる。引用と出典の明示は残す。
        # 見出し画像だけはYouTubeのサムネイルそのものなので外す。
        if isinstance(obj.get("column"), dict):
            obj["column"].pop("hero", None)
        obj["purged"] = True
        render_page(page.relative_to(SITE).as_posix(), obj, 2, site_url)
        fixed += 1
    if fixed:
        log(f"30日を過ぎた記録 {fixed} 日分から、配信タイトルを外しました")

    # ---- チャンネル表（2026-10-14 追加）
    #
    # data/channels_enriched.json にも、YouTubeから借りた欄が4つある。
    #   title（チャンネル名） subscribers（登録者数） … 毎日 fetch_daily.py が
    #     取り直して refreshed に日付を押す
    #   last_upload（最終投稿日） … 月1回の「2. チャンネル情報を集める」でしか
    #     取り直せない。そのとき probed に日付が押される
    #   sample（直近の配信タイトル1本） … **残さない。** 配信タイトルそのもので、
    #     調べ直したその場でCSVに出せば足りる
    #
    # ここは「取り直しが30日届かなかった行」の受け皿。消えたチャンネルや、
    # 長く調べ直していないチャンネルがこれに当たる。
    #
    # ★**channel_id と、たろちんさんが決めた欄（name / affiliation / auto /
    #   status / genre / handle）は消さない。** 登録チャンネルの一覧そのものは
    #   YouTubeから借りたものではなく、このサイトが積み上げた資産。
    cpath = DATA / "channels_enriched.json"
    chans = read_json(cpath, []) or []
    dropped, cleared = 0, 0
    for c in chans:
        if c.pop("sample", None):
            dropped += 1
        if str(c.get("refreshed") or "") < limit:
            for k in ("title", "subscribers"):
                if c.get(k):
                    c[k] = 0 if k == "subscribers" else ""
                    cleared += 1
        if str(c.get("probed") or "") < limit:
            if c.get("last_upload"):
                c["last_upload"] = ""
                cleared += 1
    if chans and (dropped or cleared):
        write_json(cpath, chans)
        log(f"チャンネル表から、30日を過ぎたYouTube由来の情報を外しました"
            f"（タイトル見本 {dropped} 件 / 欄 {cleared} か所）")

    # ---- 投稿用のまとめカード（2026-10-14 追加）
    #
    # site/card_w.png（週まとめ）と site/card_m.png（月まとめ）には、
    # **配信のサムネイルが焼き込んである。** YouTubeから借りた画像なので、
    # ここも30日で消す。消したあと作り直されないよう、make_week_card.py の
    # ほうでも「期間の終わりから30日を過ぎたものは作らない」ことにしてある。
    #
    # ★ アーカイブのカード（site/w/<key>/card.png）にはサムネイルを
    #   入れていないので、こちらは消さない。分け方の理由は
    #   make_week_card.py の冒頭に書いてある。
    lpath = DATA / "matome_card.json"
    led = read_json(lpath, {}) or {}
    gone_card = False
    for slug, nm in (("w", "週まとめ"), ("m", "月まとめ")):
        png = SITE / f"card_{slug}.png"
        if not png.is_file():
            continue
        # 作った日が分からないものも消す（分からない＝古い、に倒す）
        if str((led.get(slug) or {}).get("made") or "") >= limit:
            continue
        png.unlink()
        key = (led.pop(slug, None) or {}).get("key") or "作った日が不明"
        gone_card = True
        log(f"30日を過ぎたので site/card_{slug}.png を削除しました"
            f"（{nm} {key}）")
    if gone_card:
        write_json(lpath, led)

    # ---- まとめの見出し画像のおぼえ書き（2026-10-14 追加）
    #
    # data/matome_art.json には、まとめのページに出す配信のサムネイルのURL
    # （＝動画のID）とチャンネル名が入っている。30日を過ぎたまとめのぶんは
    # もう画像として出さない（special_thumb の★を読むこと）ので、
    # **おぼえ書きのほうも残さない。** 動画のIDもYouTubeから取ったもの。
    apath = DATA / "matome_art.json"
    art = read_json(apath, {}) or {}
    drop = []
    for k in list(art):
        key = k.split("/")[-1]
        try:
            end = special_period_end(
                {"kind": "monthly" if len(key) == 7
                 else "yearly" if re.fullmatch(YEARLY_KEY, key) else "weekly", "key": key})
        except (ValueError, IndexError):
            continue
        if (datetime.now(JST).replace(tzinfo=None) - end).days > KEEP_DAYS:
            drop.append(k)
    if drop:
        for k in drop:
            art.pop(k, None)
        write_json(apath, art)
        log(f"30日を過ぎたまとめの見出し画像を {len(drop)} 件、記録から外しました")


def analytics_html():
    """アクセス解析のタグ。data/site_config.json に token を入れると出る。

    Cloudflare Web Analytics を使う。Cookieを置かず個人を追いかけないので、
    同意バナーが要らない。いまは「何人来たか」が分かれば十分。
    """
    cfg = read_json(DATA / "site_config.json", {}) or {}
    tok = (cfg.get("analytics_token") or "").strip()
    if not tok:
        return ""
    return ('<script defer src="https://static.cloudflareinsights.com/beacon.min.js" '
            f"data-cf-beacon='{json.dumps({'token': tok})}'></script>")


def page_meta(data):
    """そのページの題（title / og:title）と説明を作る。

    2026-09-24まで、40ページ全部が同じ題と同じ説明を名乗っていた。
    Search Consoleが記録ページ24枚を「検出 - インデックス未登録」にしていたのは
    これが原因と思われる。Googleから見ると、同じことを名乗るページが
    24枚並んでいたことになる。中身が違うなら、名乗りも違わなければならない。

    title  … 検索結果に出る行。ゲーム名と日付を前に置く
    og:title … XやDiscordのカードの見出し。短く読ませる
    desc   … 検索結果の説明文。118字で切る
    """
    SITE_T = "ハヤリゲー"
    # 呼び出し側が決め打ちしたいときは meta_title / meta_og / meta_desc を渡す
    if data.get("meta_title"):
        return (data["meta_title"], data.get("meta_og") or data["meta_title"],
                (data.get("meta_desc") or "")[:118])

    date = str(data.get("date") or "")
    jp = f"{int(date[5:7])}月{int(date[8:10])}日" if len(date) >= 10 else ""
    col = data.get("column") or {}
    rows = data.get("ranking") or []
    tops = "・".join([r.get("game") for r in rows[:3] if r.get("game")])
    game = str(col.get("game") or "").strip()
    head = str(col.get("headline") or "").strip()

    if data.get("mode") == "archive":
        return (f"これまでの記録 ｜ {SITE_T}", "これまでの記録",
                "その日ふだんより配信が増えたゲームを、日ごとに残しています。"
                "VTuber・ゲーム実況者のYouTube配信の記録。")

    # トップページ。中身は「今日の記録ページ」と同じものだが、
    # 同じ題を名乗らせると、Googleから見て同じページが2枚になる。
    # トップは毎日中身が変わる「入口」なので、日付を入れない題にして、
    # 日付つきの題は /d/YYYY-MM-DD/ のほうに持たせる。
    if data.get("view") != "archive":
        # ★看板を「いま伸びてるゲーム」にそろえる（2027-01-02 Muse の指摘「外から見える看板が旧来のまま」）
        lead = (f"注目は『{game}』── {head}" if game and head else "")
        hot3 = "・".join([r.get("game") for r in (data.get("hot2") or [])[:3] if r.get("game")])
        try:
            nch = f"{watched_channels():,}"
        except Exception:
            nch = ""
        return (f"{SITE_T} ｜ VTuber・ゲーム実況者の配信で、いま伸びてるゲーム",
                f"{SITE_T} ｜「次に流行るゲーム」がわかるサイト",
                (f"YouTubeのゲーム配信{nch}チャンネルを毎日数えています。{jp}に伸びているのは {hot3} ほか。{lead}"
                 if hot3 else
                 f"YouTubeのゲーム配信を毎日数えています。{jp}は {tops} ほか。{lead}"
                 if tops else
                 "YouTubeのゲーム配信を毎日数えて、いま増えているゲームを出しています。")[:118])

    # 日ごとの記録ページ
    if not jp:
        return (f"{SITE_T} ｜ VTuber・ゲーム実況者がいま配信しているゲーム ランキング",
                f"{SITE_T} ｜「次に流行るゲーム」がわかるサイト",
                "YouTubeのゲーム配信を毎日数えて、いま増えているゲームを出しています。")
    title = (f"{jp}のゲーム配信ランキング ｜ {tops} ほか ｜ {SITE_T}" if tops
             else f"{jp}のゲーム配信ランキング ｜ {SITE_T}")
    if game and head:
        og = f"{jp}｜{game} — {head}"
        desc = f"{jp}、{tops} などが配信されていました。注目は『{game}』── {head}"
    else:
        og = f"{jp}のゲーム配信ランキング"
        desc = f"{jp}にVTuber・ゲーム実況者が配信していたゲーム。{tops} ほか。"
    return title, og, desc[:118]


def render_page(path, data, depth, site_url=""):
    """1ページ書き出す。depth はサイト直下から何階層下か。

    30日を過ぎた記録を作り直すときにも使うので、main() の中ではなく
    モジュールの直下に置いてある。
    """
    p = SITE / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(page_html(path, data, depth, site_url), encoding="utf-8")


ADMIN_BLOCK = re.compile(
    r"(?:<!--\s*)?/?\*?\s*__ADMIN0__.*?__ADMIN1__\s*\*?/?(?:\s*-->)?",
    re.S)


def strip_admin(tpl, keep):
    """公開ページから、管理用の部分を丸ごと落とす。

    なぜ（2026-10-02 読者からの指摘）
    --------------------------------
      > 見えても問題ない画面っぽいけど、
      > ソース表示から辿ると管理用ページ(/admin)行けちゃう

    そのとおりだった。**ページの型紙は1ファイルで全ページ共通**なので、
    管理ページを描く部分（`renderAdmin()`、「コラムの種」「これ、なんのゲーム？」
    の枠、`admin/unknown.json` へのリンク）が、トップにも記録ページにも
    そのまま焼き込まれていた。画面には出ないが、ソースには出ていた。

    中身自体は公開データの集計で、鍵も個人情報も入っていない。それでも
    読む人に余計な心配をさせる筋合いは無いので、**公開ページには出さない。**
    `__ADMIN0__` から `__ADMIN1__` までを消す。消すのは3か所:
      ・本文の管理用セクション2つ（コラムの種／これ、なんのゲーム？）
      ・`renderAdmin()` そのもの
      ・`render()` の中の呼び出し1行

    ※ これは「隠す」であって「守る」ではない。リポジトリが公開なので、
      同じ中身は GitHub から読める。鍵をかけたいときは Cloudflare Access。
    """
    return tpl if keep else ADMIN_BLOCK.sub("", tpl)


def page_html(path, data, depth, site_url="", home=None):
    """1ページぶんのHTMLを文字列で返す。ファイルには書き出さない。

    render_page から切り出したもの（2026-09-27）。site/ の外にも1枚だけ
    組み立てられるようにするため。コラムのプレビュー
    （scripts/preview_column.py）がこれを使う。手で書いたプレビューでは
    「今日の見どころ」がサイトでどう出るかが確かめられなかった。

    home … 画像やリンクの起点。既定は現在地からの相対パス（本番はこれ）。
            site/ の外に置く1枚もののプレビューでは
            "https://hayarige.com/" のような住所を渡す。そうしないと
            ロゴや書体を取りに行けず、見た目が本番と違ってしまう。
    """
    tpl = strip_admin((SITE / "template.html").read_text(encoding="utf-8"),
                      data.get("mode") == "admin")
    d = dict(data, paths={"home": "../" * depth or "./",
                          "archive": ("../" * depth or "./") + "archive/"})
    # page_body はサーバー側で __PAGEBODY__ に入れるものなので、
    # ページのJSからは読まない。DATAに入れておくと同じHTMLが2回入って重くなるうえ、
    # 中に </script> があるとそこでDATAの読み込みが切れる（2026-09-25、
    # ゲーム検索のページを足したときに実際に壊れた）。
    d.pop("page_body", None)
    for k in ("meta_title", "meta_og", "meta_desc", "og_image"):
        d.pop(k, None)
    # ★検索に出さないページ（2026-11-27）。読む人には見えるが、Googleの検索とAdSenseの審査の対象から外す。
    #   いまはコラムの無いゲーム別ページだけ（下の「ゲーム別ページ」に理由）
    if d.pop("noindex", None):
        tpl = tpl.replace('<meta name="viewport"', '<meta name="robots" content="noindex,follow">\n<meta name="viewport"', 1)
    if home:
        # プレビュー用。本文のリンクもJS側の起点も、渡された住所に揃える
        d["paths"] = {"home": home, "archive": home + "archive/"}
    else:
        home = "../" * depth or "./"
    # そのページ自身のURL。index.html は省いて、ディレクトリの形にする。
    page = "" if path == "index.html" else path.replace("index.html", "")
    rows_ = data.get("ranking") or []
    col_ = data.get("column")
    # まとめのカードはトップにだけ出す。過去の日のページには出さない
    mt = data.get("matome") if data.get("view") != "archive" else None
    is_top = (path == "index.html" and data.get("mode") == "day"
              and data.get("view") != "archive")
    title, ogtitle, desc = page_meta(data)

    # ---- 共有ボタン
    #
    # コラムの行は「その日のページ」を指す。トップを指すと、明日には
    # 別のコラムになってしまうため。
    #
    # ★**フッターの行は「いま見ているページ」を共有する**（2026-10-16 たろちんさん）。
    #   それまでは、どのページで押してもトップのURLが入っていた。
    #   ゲーム別ページで「このゲームのページを貼りたい」と思った人に合わない。
    #
    #   文は `og:title` を使い回す。あれは「XやDiscordのカードの見出し」として
    #   page_meta がページごとに作り分けているもので、**共有したい相手に
    #   見せたい一言と、要るものが同じ**。二重に書き分けると必ずずれる。
    #     /g/ratatan/   → 『Ratatan』の配信 #ハヤリゲー
    #     /d/2026-10-13/ → 10月13日｜… — … #ハヤリゲー
    #     /privacy/     → お問い合わせ・プライバシー #ハヤリゲー
    #
    #   トップだけは別の文にする。og:title は「ハヤリゲー ｜「次に流行るゲーム」が
    #   わかるサイト」で、名乗りとしては正しいが、貼られた先で何のサイトかが
    #   伝わらない。前から使っている説明文のほうを残す。
    SITE_TEXT = "VTuber・ゲーム実況者がいま配信しているゲームのランキング #ハヤリゲー"
    site_root = f"{site_url}/" if site_url else ""
    page_url = f"{site_url}/{page}" if site_url else ""

    share_col = ""
    col = data.get("column") or {}
    cdate = str(col.get("date") or data.get("date") or "")
    col_url = (f"{site_url}/d/{cdate}/"
               if site_url and col.get("game") and col.get("headline")
               and len(cdate) >= 10 else "")
    if col_url:
        share_col = share_html(
            f"{col['headline']}｜『{col['game']}』 #ハヤリゲー",
            col_url, "このコラムを共有")

    if not site_url:
        share_site = ""
    elif not page or page_url == col_url or data.get("mode") == "admin":
        # トップ／管理用、それに「コラムの行と同じURLになる日の記録ページ」。
        # 同じURLの行が2本並ぶと、押す側は選べない。あちらを記事の行、
        # こちらをサイトの行、と役割を分ける。
        share_site = share_html(SITE_TEXT, site_root, "このサイトを共有")
    else:
        share_site = share_html(f"{ogtitle} #ハヤリゲー", page_url,
                                "このページを共有")
    # JSONの中に </script> や <!-- があると、HTMLの側が先に反応してしまう。
    # 文字列の中身は変えずに、その並びだけ崩しておく（JSONとしては同じ値になる）。
    blob = json.dumps(d, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")
    if data.get("mode") == "day" and data.get("view") != "archive" and path == "index.html":
        _nx = ssr_next(home)
    elif data.get("view") == "archive" and data.get("mode") == "day":
        _nx = ssr_next(home, day=str(data.get("date") or ""))
    else:
        _nx = ""
    crumb = crumb_html(path, data, home)
    ld = jsonld_html(path, data, site_url)
    if is_top:
        tpl = tpl.replace("</head><body>", '</head><body class="is-top">', 1)
    return (tpl.replace("__DATA__", blob)
            .replace("__CRUMB__", crumb)
            .replace("__JSONLD__", ld)
                    .replace("__TITLE__", e(title))
                    .replace("__OGTITLE__", e(ogtitle))
                    .replace("__DESC__", e(desc))
                    .replace("__HOME__", home)
                    .replace("__PAGEURL__", f"{site_url}/{page}" if site_url else "")
                    # XやDiscordに貼ったときの画像。まとめのページだけ、
                    # そのまとめのカードを指す（og:image は絶対URLでないと出ない）
                    .replace("__OGIMG__",
                             f'{site_url}/{data["og_image"]}'
                             if data.get("og_image") else f"{site_url}/ogp.png")
                    .replace("__SITE__", site_url)
                    # JavaScriptなしでも読める中身。JSが動けば同じ内容で描き直される
                    .replace("__PICKDISP__", "" if col_ else "display:none")
                    # JavaScriptなしでも、いつ書いたコラムかが分かるように
                    .replace("__PICKTITLE__", pick_title(col_, data))
                    .replace("__PICKNOTE__", pick_note(col_, data))
                    .replace("__SSR_PICK__", ssr_pick(col_))
                    .replace('class="pick" id="pick"',
                             'class="pick oshi" id="pick"' if column_frame(col_)
                             else 'class="pick" id="pick"')
                    .replace("__SSR_HOT__", ssr_hot2(data.get("hot2")) if (is_top and data.get("hot2"))
                             else ssr_hot(data.get("rising"), data.get("view") == "archive"))
                    .replace("__HOTCLS__", " v2grid" if (is_top and data.get("hot2")) else "")
                    .replace("__HOTNOTE__",
                             "きのうから跳ねたゲーム、発売したての新作、毎日ちがう人が遊んでじわじわ広がっているゲーム"
                             if (is_top and data.get("hot2")) else
                             "ふだんの何倍に増えたかで並べています。まだ知られていないゲームほど上に来ます")
                    .replace("__HOTMORE__",
                             f'<div class="v2more"><a href="{home}new/">新作ウォッチをすべて見る →</a></div>'
                             if (is_top and data.get("hot2")) else "")
                    .replace("__KIKDISP__", "" if (is_top and data.get("kikaku")) else "display:none")
                    .replace("__SSR_KIK__", ssr_kikaku(data.get("kikaku")) if is_top else "")
                    .replace("__RANKNOTE__",
                             # ★人数だけの順ではない（2027-01-02 Muse の指摘）。順位は score＝本数3割・配信した人3.5割・再生数3.5割
                             "この24時間の配信の本数・配信した人数・再生数を合わせた順。いつもの顔ぶれ"
                             if (is_top and data.get("hot2")) else
                             "カードや行を押すと、そのゲームの配信一覧が開きます")
                    .replace("__RANKMORE__",
                             '<button type="button" class="rkmore" onclick="document.getElementById(\'rank-sec\').classList.add(\'open\')">11〜30位を見る</button>'
                             if (is_top and data.get("hot2")) else "")
                    .replace("__SSR_NOTES__", ssr_notes(col_))
                    # 記録のページは過去の話なので「今」と書かない。
                    # JSが動く前にも正しい見出しが出るように、ここで入れておく。
                    .replace("__HOTTITLE__",
                             "この日アツかったゲーム"
                             if data.get("view") == "archive"
                             else "いま伸びてるゲーム" if (is_top and data.get("hot2"))
                             else "今このゲームがアツい！")
                    .replace("__SSR_ARCH__",
                             ssr_arch(data.get("archive"), home)
                             if data.get("mode") == "archive" else "")
                    # どの節を出すかは、これまでJavaScriptだけが決めていた。
                    # そのため「これまでの記録」「このサイトについて」「ゲームを探す」は、
                    # HTMLに中身が入っているのに display:none のまま隠れていた
                    # （2026-09-26に、記録の一覧をHTMLにも書き出して気づいた）。
                    # 最初から正しい状態で出す。JSが動けば同じ内容で描き直される。
                    .replace("__MAINDISP__",
                             "display:none"
                             if data.get("mode") in ("archive", "page", "admin") else "")
                    .replace("__ARCHDISP__",
                             "" if data.get("mode") == "archive" else "display:none")
                    .replace("__PAGEDISP__",
                             "" if data.get("mode") == "page" else "display:none")
                    .replace("__SSR_CARDS__", "" if (is_top and data.get("hot2")) else ssr_cards(rows_))
                    .replace("__SSR_ROWS__", ssr_rows_top(rows_) if (is_top and data.get("hot2")) else ssr_rows(rows_))
                    .replace("__PAGEBODY__", data.get("page_body", ""))
                    .replace("__NAV__", nav_html(data, home))
                    .replace("__POINT__", POINT)
                    .replace("__NCH__", f"{watched_channels():,}")
                    .replace("__MTDISP__", "" if mt else "display:none")
                    .replace("__SSR_MT__", ssr_matome(mt, home))
                    # ★トップだけに置くもの（2026-11-27）: まとめの全文（折りたたみ）・最近のコラム・ランキングの見方
                    # ★2027-01-02: トップの全文はやめた（まとめのページと同じ文が2つになる。AdSense の見直し）
                    .replace("__MTFULLDISP__", "display:none")
                    .replace("__SSR_MTFULL__", "")
                    .replace("__RECENTDISP__", "" if is_top else "display:none")
                    .replace("__SSR_RECENT__",
                             ssr_recent_cols(home, skip=str((col_ or {}).get("date") or "")) if is_top else "")
                    .replace("__GUIDEDISP__", "" if is_top else "display:none")
                    .replace("__SSR_GUIDE__", GUIDE_HTML if is_top else "")
                    # ★次に流行るかもしれないゲーム（2026-12-23）。トップは直近3本、日のページはその日のぶん
                    .replace("__SSR_NEXT__", _nx)
                    .replace("__NEXTDISP__", "" if _nx else "display:none")
                    .replace("__SHARE_COL__", share_col)
                    .replace("__SHARE_SITE__", share_site)
                    .replace("__FOLLOW__", follow_html(read_json(
                        DATA / "site_config.json", {}) or {}, home))
                    .replace("__SNS__", sns_html(read_json(
                        DATA / "site_config.json", {}) or {}))
                    .replace("__ANALYTICS__", analytics_html())
                    # AdSenseの所有権確認タグ／広告タグ。貼られたものをそのまま出す
                    .replace("__HEADEXTRA__", head_extra(read_json(
                        DATA / "site_config.json", {}) or {})))


_NCH = []


def watched_channels():
    """毎日見に行っているチャンネル数。看板と説明ページに出すために数える。
    ページごとに数え直すと遅いので、一度数えたら覚えておく。"""
    if _NCH:
        return _NCH[0]
    chans = read_json(DATA / "channels_enriched.json", []) or []
    manual = read_json(DATA / "channels_manual.json", {}) or {}
    n = 0
    for c in chans:
        cid = c.get("channel_id")
        m = manual.get(cid)
        if m == "外す":
            continue
        if m != "残す" and str(c.get("auto", "")).startswith("外す"):
            continue
        n += 1
    _NCH.append(n)
    return n


# ------------------------------------------------------- 週・月のまとめ
# 毎日のコラムが「その日起きたこと」なのに対し、こちらは
# 1日では見えないことを書く読みもの。2026-09-14に、Xに流して消すのは
# もったいないという話になり、サイトにも残すことにした。
#
#   data/columns/weekly/YYYY-MM-DD.json   … その週の月曜の日付で置く
#   data/columns/monthly/YYYY-MM.json     … その月
#
# 形（週と月で同じ。週は section が1つ、月は3〜5つになる）:
#   {"title": "見出し", "lead": "リード（任意）",
#    "sections": [{"h": "小見出し（任意）", "body": "本文"}],
#    "sources": [{"t": "見出し", "u": "https://..."}]}
SPECIALS = [("weekly", "w", "週まとめ"), ("monthly", "m", "月まとめ"),
            ("yearly", "y", "年間・上半期まとめ")]
# ★年間・上半期（2027-01-01 たろちんさん）。四半期・下半期は作らない（月まとめ・年間と中身が重なるので）。
#   data/columns/yearly/2026.json    … 年間（1〜12月。2026年はサイトが始まった8月末から）  → /y/2026/
#   data/columns/yearly/2027-H1.json … 上半期（1〜6月）                                     → /y/2027-H1/
YEARLY_KEY = r"\d{4}(?:-H1)?"


def yearly_span(key):
    """年間・上半期のファイル名から (始まり, 終わり)。"""
    y = int(key[:4])
    if key.endswith("-H1"):
        return datetime(y, 1, 1), datetime(y, 6, 30)
    return datetime(y, 1, 1), datetime(y, 12, 31)


def special_key_label(kind, key):
    """ファイル名から、人が読む見出しを作る。"""
    if kind == "monthly":
        return f"{int(key[:4])}年{int(key[5:7])}月のまとめ"
    if kind == "yearly":
        return (f"{int(key[:4])}年上半期のまとめ" if key.endswith("-H1")
                else f"{int(key[:4])}年のまとめ")
    d = datetime.strptime(key, "%Y-%m-%d")
    end = d + timedelta(days=6)
    return (f"{d.year}年{d.month}月{d.day}日〜{end.month}月{end.day}日の週まとめ")


def load_specials():
    """週・月のまとめを読む。壊れているものは載せない。"""
    out = []
    for kind, slug, label in SPECIALS:
        d = DATA / "columns" / kind
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            if kind == "yearly" and not re.fullmatch(YEARLY_KEY, f.stem):
                log(f"まとめを載せません（{kind}/{f.name}）: 名前は 2026.json か 2027-H1.json の形")
                continue
            c = read_json(f, None)
            bad = check_special(c)
            if bad:
                log(f"まとめを載せません（{kind}/{f.name}）: {bad[0]}")
                continue
            for w in bold_warn(c):
                log(f"⚠️ 太字の書き方（{kind}/{f.name}）: {w}")
            out.append({"kind": kind, "slug": slug, "label": label,
                        "key": f.stem, "col": c,
                        "title": str(c.get("title", "")).strip(),
                        "heading": special_key_label(kind, f.stem)})
    out.sort(key=lambda x: (x["key"], x["kind"]), reverse=True)
    return out


def check_special(c):
    """まとめの形だけ見る。中身の言い回しは check_column.py 側と同じ考え方。"""
    if not isinstance(c, dict):
        return ["JSONの形が違います"]
    bad = []
    if not str(c.get("title", "")).strip():
        bad.append("title が空です")
    secs = c.get("sections")
    if not isinstance(secs, list) or not secs:
        bad.append("sections がありません")
    else:
        for i, sec in enumerate(secs, 1):
            if not isinstance(sec, dict) or not str(sec.get("body", "")).strip():
                bad.append(f"{i}番目の section に body がありません")
    text = " ".join(str(sec.get("body", "")) for sec in (secs or [])
                    if isinstance(sec, dict)) + str(c.get("lead", ""))
    for w in HEDGE:
        if w in text:
            bad.append(f"推測を含む言い回しがあります: 「{w}」")
    for src in (c.get("sources") or []):
        u = str((src or {}).get("u", ""))
        if not re.match(r"^https?://", u):
            bad.append(f"出典のURLが不正です: {u!r}")
        else:
            if is_bad_source(u):
                bad.append(f"まとめ・二次情報を出典にしています: {u}")
    return bad


YT_ID = re.compile(r"(?:youtube\.com/watch\?v=|youtu\.be/)([\w-]{11})")


RANK_H = re.compile(r"^\s*([1-3１-３])\s*位[\s　:：]*(.+?)\s*$")
ART_CACHE = DATA / "matome_art.json"


def _best_game(c):
    """月まとめの1位のゲーム名。小見出し「1位 ◯◯」を先に見る。

    card.best のほうは通称（「トルネコの大冒険」）で書いてよいことにしてあり、
    集計に出てくる表示名（「トルネコの大冒険 ちょっとステキなリマスター」）
    と一致しない。小見出しのほうが本名に近いので先に見る。
    """
    for sec in c.get("sections") or []:
        m = RANK_H.match(str((sec or {}).get("h") or ""))
        if m and unicodedata.normalize("NFKC", m.group(1)) == "1":
            return m.group(2)
    for x in (c.get("card") or {}).get("best") or []:
        g = (x.get("g") if isinstance(x, dict) else x) or ""
        if str(g).strip():
            return str(g).strip()
    return ""


def game_art(item):
    """月まとめの「ゲームのビジュアル」。

    1位のゲームの、**その月いちばん見られた配信**のサムネイルを使う
    （2026-10-01 たろちんさん）:

      > 月まとめはゲームのベスト3などゲームの話がメインなのでゲームのビジュアル、
      > 週まとめは配信企画などの話が多くなるので配信のサムネが表示されるのが望ましい

    配信者が付けるサムネイルは、そのゲームのキービジュアルを使っていることが
    多いので、結果として「そのゲームの絵」になる。**こちらで新しく何かを
    借りてくる必要がない**（すでにサイト内で使っているものと同じ種類）。

    ※ パッケージ画像（IGDBなど）は使っていません。絵そのものの著作権は
      メーカーにあり、IGDBの画像利用規約を確認できなかったためです
      （2026-10-01 たろちんさんと相談のうえ、配信のサムネだけで進める）。

    見つけたら data/matome_art.json に残す。記録ページの配信タイトルは
    30日で外すので、**あとから同じものを引き直すことができない。**
    空の結果も残す（毎回30日ぶんのページを読み直さないため）。
    """
    key = f'{item["slug"]}/{item["key"]}'
    cache = read_json(ART_CACHE, {}) or {}
    if key in cache:
        return cache[key]
    name = _best_game(item.get("col") or {})
    hit = {"th": "", "by": ""}
    if name and (SITE / "d").is_dir():
        end = special_period_end(item)
        start = (datetime(int(item["key"][:4]), int(item["key"][5:7]), 1)
                 if item["kind"] == "monthly"
                 else yearly_span(item["key"])[0] if item["kind"] == "yearly"
                 else datetime.strptime(item["key"], "%Y-%m-%d"))
        want = M.compact(name)
        best = None
        for d in sorted((SITE / "d").iterdir()):
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name):
                continue
            if not (start.strftime("%Y-%m-%d") <= d.name <= end.strftime("%Y-%m-%d")):
                continue
            try:
                h = (d / "index.html").read_text(encoding="utf-8")
                i = h.index("const DATA = ") + len("const DATA = ")
                obj, _ = json.JSONDecoder().raw_decode(h[i:])
            except (ValueError, OSError):
                continue
            for r in obj.get("ranking", []):
                g = M.compact(str(r.get("game", "")))
                # 表示名そのものか、片方がもう片方を含むか
                # （小見出しが通称で書かれていることがあるため）
                if not g or not (g == want or want in g or g in want):
                    continue
                for st in r.get("streams") or []:
                    if not st.get("th"):
                        continue
                    v = int(st.get("v") or 0)
                    if best is None or v > best[0]:
                        best = (v, st["th"], str(st.get("c", "")))
        if best:
            hit = {"th": best[1], "by": best[2]}
            log(f'まとめの画像を決めました（{key}）: 『{name}』の配信 '
                f"{best[2]}（{best[0]:,}回）")
    cache[key] = hit
    write_json(ART_CACHE, cache)
    return hit


def special_thumb(c, item=None, home=""):
    """まとめのページ・トップ・一覧に出す画像。

    順番（2026-10-01 たろちんさんと決めました。同日に一度入れ替えています）
    ----------------------------------------------------------------------
    1. JSONに "hero": {"u": "YouTubeの動画URL", "by": "チャンネル名"} があればそれ
    2. **月まとめだけ** … 1位のゲームの代表的な配信のサムネイル（game_art）
    3. 出典に混ざっているYouTubeの動画
    4. **こちらで作ったツイート用のカード**（site/w/<key>/card.png）

    はじめは 1 → カード → 出典 の順にしていたが、たろちんさんから:

      > ツイート用カードだとどうしてもビジュアルが淡白で弱い。
      > トップのサムネイルがどちらもツイート用カードだとあまりにも弱い。
      > 出典に混ざっているYouTube動画とツイート用カードの順番を逆に。

    **カードは最後の受け皿**にした。文字だけの絵なので、一覧で小さく並ぶと
    何も伝わらない。配信のサムネイルのほうが、人の顔もゲームの絵も入る。

    2を月まとめだけに入れたのも同じ話で、月まとめは「今月伸びたゲーム3本」の
    記事なので、出したいのは企画の場面ではなくゲームの絵になる。

    ※ Xの共有画像（og:image）は、ここと関係なく**いつもカード**です。
      あちらは1200px級で出るので、文字が読めて中身が伝わる。
    """
    # ★ 30日を過ぎたまとめには、YouTubeの画像を出さない（2026-10-14 追加）
    #
    # 下の3つ（hero / game_art / sources）は、どれも i.ytimg.com の画像を
    # そのまま貼る。**まとめのページは何年も残る**ので、放っておくと
    # YouTubeから借りた絵を何年も出し続けることになる。
    # 毎日の記録ページは purge_old が30日でサムネイルを外していて、
    # **まとめのページだけが外れていなかった**（コンプライアンス審査の
    # 返答に「YouTubeから取ったものは30日で全部消す」と書いた日に気づいた）。
    #
    # 30日を過ぎたら、こちらで作ったカード（card.png）に落とす。
    # ★**出典のリンクは消さない。** あれは引用の出どころで、記事の一部。
    #   やめるのは「画像として出し続けること」のほうだけ。
    old = False
    if item:
        try:
            old = (datetime.now(JST).replace(tzinfo=None)
                   - special_period_end(item)).days > KEEP_DAYS
        except (ValueError, KeyError, TypeError):
            old = False
    if not old:
        hero = c.get("hero") or {}
        m = YT_ID.search(str(hero.get("u", "")))
        if m:
            return {"th": f"https://i.ytimg.com/vi/{m.group(1)}/mqdefault.jpg",
                    "by": str(hero.get("by", "")), "own": False}
        if item and item["kind"] in ("monthly", "yearly"):
            art = game_art(item)
            if art.get("th"):
                return {"th": art["th"], "by": art.get("by", ""), "own": False}
        for s in (c.get("sources") or []):
            m = YT_ID.search(str(s.get("u", "")))
            if m:
                return {"th": f"https://i.ytimg.com/vi/{m.group(1)}/mqdefault.jpg",
                        "by": str(s.get("t", "")).split(" — ")[0], "own": False}
    if item and (SITE / item["slug"] / item["key"] / "card.png").is_file():
        return {"th": f'{home}{item["slug"]}/{item["key"]}/card.png',
                "by": "", "own": True}
    return {"th": "", "by": "", "own": False}


def special_period_end(item):
    """その まとめ が扱っている期間の最終日。"""
    if item["kind"] == "yearly":
        return yearly_span(item["key"])[1]
    if item["kind"] == "monthly":
        y, m = int(item["key"][:4]), int(item["key"][5:7])
        nxt = datetime(y + (m == 12), (m % 12) + 1, 1)
        return nxt - timedelta(days=1)
    return datetime.strptime(item["key"], "%Y-%m-%d") + timedelta(days=6)


# トップに出し続ける日数。期間が終わってから数える。
# **週と月で違う**（2026-10-01 たろちんさん）:
#
#   > 毎月1日と週まとめが載る月曜日が被る日などもある。
#   > 月まとめと週まとめは両方トップに出しておくか、一定期間は両方出して
#   > ある程度経ったらトップから落とす運用にしてはどうだろう
#
# 前は「期間の終わりが新しいほう1本だけ」だったので、月まとめが出た日に
# 週まとめがトップから消えていた。種類ごとに新しい1本を選ぶ形にした。
# 月のほうが長いのは、1か月に1本しか出ないため。次が出るまで置いておきたい
# （次が出れば、新しいほうが選ばれて自動的に入れ替わる）。
SHOW_DAYS = {"weekly": 14, "monthly": 40, "yearly": 40}
# ★更新から何日「NEW」を付けるか（2026-11-27 たろちんさん「週まとめ、月まとめが更新されたことも
#   現状だとわかりにくいので更新から数日は『New』マークをつけるとか」）。期間の最終日の翌日に出るので、
#   最終日から数える
NEW_DAYS = 4
# トップに折りたたんで置く、まとめの本文（href → HTML）。top_specials が詰め、page_html が読む。
# data.json に入れると毎ページの DATA が太るので、ここに分けて持つ
MT_FULL = {}


def top_specials(items):
    """トップに出すまとめ。週から1本、月から1本（新しい期間のものが先）。

    「更新された日だけ」にすると、せっかく書いた読みものが翌日には
    どこからも見えなくなる。しばらくは置いておく。
    """
    now = datetime.now(JST).replace(tzinfo=None)
    out = []
    for kind, _slug, _label in SPECIALS:
        fresh = [x for x in items if x["kind"] == kind
                 and (now - special_period_end(x)).days <= SHOW_DAYS[kind]]
        if not fresh:
            continue
        x = max(fresh, key=special_period_end)
        th = special_thumb(x["col"], x)
        href = f'{x["slug"]}/{x["key"]}/'
        MT_FULL[href] = special_body_html(x["col"])
        out.append({"href": href, "label": x["label"],
                    "title": x["title"], "heading": x["heading"],
                    "th": th["th"], "by": th["by"], "own": th["own"],
                    "new": (now - special_period_end(x)).days <= NEW_DAYS,
                    "_end": special_period_end(x)})
    # 扱っている期間が新しいほうを左（スマホでは上）に。
    # 10月1日なら、9月の月まとめが先で、先週の週まとめが後ろになる。
    out.sort(key=lambda m: m["_end"], reverse=True)
    for m in out:
        m.pop("_end")
    return out


def ssr_matome(mts, home=""):
    """JavaScriptなしでも読めるように、同じカードをHTMLでも書いておく。"""
    out = []
    for mt in mts or []:
        # 画像は、こちらで作ったカードならそのまま貼れる（相対の住所）。
        # YouTubeから借りたものは、断りを添える決まり。
        src = mt["th"]
        if src and not src.startswith("http"):
            src = home + src
        img = (f'<img src="{e(src)}" alt="" loading="lazy">' if src else "")
        by = f' ／ 画像 YouTube {e(mt["by"])}' if mt["by"] else ""
        new = '<span class="new">NEW</span>' if mt.get("new") else ""
        out.append(f'<a class="mt" href="{e(home + mt["href"])}">{img}'
                   f'<div class="txt"><span class="kind">{e(mt["label"])}</span>{new}'
                   f'<div class="tt">{e(mt["title"])}</div>'
                   f'<div class="sub">{e(mt["heading"])}{by}</div></div></a>')
    return "".join(out)


def special_body_html(c):
    """まとめの本文だけ（リード＋各段）。トップに折りたたんで置く用（2026-11-27）。"""
    out = []
    if str(c.get("lead", "")).strip():
        out.append(f'<p class="lead">{rich(c["lead"])}</p>')
    for sec in c.get("sections") or []:
        if str(sec.get("h", "")).strip():
            out.append(f'<h3>{e(plain(sec["h"]))}</h3>')
        for para in str(sec.get("body", "")).split("\n"):
            if para.strip():
                out.append(f"<p>{rich(para.strip())}</p>")
    return "\n".join(out)


def ssr_mtfull(mts, home=""):
    """★週・月のまとめの全文を、今日のコラムの下に折りたたんで置く（2026-11-27 たろちんさん）。

    > 文字数の多いコラムは週まとめ、月まとめが既にあるのにトップに1回も出てないなと思った。
    > これを一定期間トップにも表示させれば文字数問題は解決するのではないか？例えば毎日のコラムの下に
    > 週まとめや月まとめコラムを折りたたんだ状態で置くとか（そのまま全文表示するとさすがに邪魔だし
    > 急上昇などのメインコンテンツが下にいってしまうから）

    <details> なので、読む人には1行に見え、開けば全文が読める。本文はHTMLに入っている
    （検索エンジンとAdSenseの審査が読める）。出す期間は上のカードと同じ（SHOW_DAYS）。"""
    out = []
    for mt in mts or []:
        body = MT_FULL.get(mt.get("href"))
        if not body:
            continue
        new = '<span class="new">NEW</span>' if mt.get("new") else ""
        out.append(f'<details class="mtfull"><summary><span class="kind">{e(mt["label"])}</span>{new}'
                   f'<b>{e(mt["title"])}</b><span class="open">全文を読む</span></summary>'
                   f'<div class="mtfull-in">{body}'
                   f'<p class="mtfull-go"><a href="{e(home + mt["href"])}">記事のページで読む（記録の表・出典つき）</a></p>'
                   f'</div></details>')
    return "".join(out)


def ssr_recent_cols(home, skip=None, n=6):
    """★最近のコラム（2026-11-27）。トップから過去のコラムへの道が1本しかなかった。
    日付・ゲーム名・見出し・本文の1文目を並べる。今日のぶん（skip）は除く。"""
    rows = []
    for f in sorted((DATA / "columns").glob("20??-??-??.json"), reverse=True):
        if f.stem == skip:
            continue
        c = read_json(f, None) or {}
        if not c.get("game") or not c.get("headline"):
            continue
        first = str(c.get("body") or "").strip().split("\n")[0]
        first = (first.split("。")[0] + "。") if "。" in first else first
        rows.append(f'<a class="rc" href="{home}d/{e(f.stem)}/">'
                    f'<span class="rc-d">{int(f.stem[5:7])}月{int(f.stem[8:10])}日</span>'
                    f'<span class="rc-g">{e(c["game"])}</span>'
                    f'<span class="rc-h">{e(c["headline"])}</span>'
                    f'<span class="rc-b">{e(first)}</span></a>')
        if len(rows) >= n:
            break
    return "".join(rows)


# ---- 次に流行るかもしれないゲーム（2026-12-23 たろちんさん）
# Xの紹介ツイートで取り上げたゲームを、サイトにも残す。読み出しは scripts/next_picks.py。
#   トップ … 直近3本／毎日のコラムのページの下 … その日に紹介したもの
#   /next/ … これまで全部／ゲーム別ページ … 紹介した日
NEXT_TITLE = "ツギクルゲーム"          # 2026-12-23 たろちんさんが名付けた（前は「次に流行るかもしれないゲーム」）
NEXT_NOTE = "気になる新作や次に流行るかもしれないゲームを毎日Xで紹介しています"
NEXT_MORE = "これまでに紹介したゲームを見る →"
_NEXT = []


def next_picks_all():
    """紹介したもの（新しい順・「その後」つき）。1回の更新で1度だけ読む。"""
    if not _NEXT:
        try:
            import next_picks
            _NEXT.append(next_picks.with_after())
        except Exception as ex:          # 記録が壊れていてもサイトの更新は止めない
            log(f"次に流行るかもしれないゲーム: 読めませんでした（{ex}）")
            _NEXT.append([])
    return _NEXT[0]


NEXT_ART = DATA / "next_art.json"


def _steam_header(appid):
    """Steam の appdetails からヘッダー画像の住所。取れなければ空（次の更新でまた聞く）。"""
    import urllib.request
    try:
        with urllib.request.urlopen(urllib.request.Request(
                f"https://store.steampowered.com/api/appdetails?appids={appid}&filters=basic&l=japanese",
                headers={"User-Agent": "hayarige"}), timeout=15) as r:
            d = json.loads(r.read().decode("utf-8"))
        return ((d.get(str(appid)) or {}).get("data") or {}).get("header_image") or ""
    except Exception as ex:  # noqa: BLE001
        log(f"Steam のヘッダーを取れませんでした（{appid}: {ex}）")
        return None


def next_art(p):
    """紹介したゲームの絵（2026-12-23 たろちんさん）:
      > 基本Steamのヘッダー画像は使ってよいルールにする。パッケージ版オンリーのゲームなどの
      > 場合もあるのでそのときはいったん配信のサムネイルということにしておきましょう
    1) data/steam_media.json の header　2) data/steam_ids.json の appid から Steam のヘッダー
    3) どちらも無ければ、紹介した日〜7日後の記録ページで、そのゲームのいちばん上の配信のサムネイル
       （記録ページの配信は30日で外れるので、見つけたら data/next_art.json に残す）"""
    import match as M
    name = p["game"]
    media = read_json(DATA / "steam_media.json", {}) or {}
    h = (media.get(name) or {}).get("header")
    if h:
        return h
    # appid は、記録の url（Steam のページ）か data/steam_ids.json から
    # （steam_ids.json は自動の更新が書き換えるので、手で直さない）。
    # ★ヘッダーの住所は appid から作れない（2026-12-23）。新しいゲームは
    #   store_item_assets/…/<ハッシュ>/header.jpg の形で、昔の
    #   cdn.cloudflare.steamstatic.com/steam/apps/<appid>/header.jpg は出なかった。
    #   Steam の appdetails で本物の住所を聞き、data/next_art.json に残す
    cache = read_json(NEXT_ART, {}) or {}
    c = M.compact(name)
    appid = None
    m = re.search(r"store\.steampowered\.com/app/(\d+)", p.get("url") or "")
    if m:
        appid = int(m.group(1))
    else:
        ids = (read_json(DATA / "steam_ids.json", {}) or {}).get("id") or {}
        appid = next((v for k, v in ids.items() if isinstance(v, int) and M.compact(k) == c), None)
    if appid:
        ak = f"app/{appid}"
        if cache.get(ak) is None:            # まだ聞いていない（聞けなかった日も次にまた聞く）
            v = _steam_header(appid)
            if v is not None:
                cache[ak] = v
                write_json(NEXT_ART, cache)
        if cache.get(ak):
            return cache[ak]
    key = f'{p["date"]}/{name}'
    if cache.get(key):
        return cache[key]
    try:
        d0 = datetime.strptime(p["date"], "%Y-%m-%d")
    except ValueError:
        return ""
    for i in range(0, 8):
        f = SITE / "d" / (d0 + timedelta(days=i)).strftime("%Y-%m-%d") / "index.html"
        if not f.is_file():
            continue
        try:
            h = f.read_text(encoding="utf-8")
            j = h.index("const DATA = ") + len("const DATA = ")
            obj, _ = json.JSONDecoder().raw_decode(h[j:])
        except (ValueError, OSError):
            continue
        for r in obj.get("ranking", []) + (obj.get("rising") or []):
            if M.compact(str(r.get("game") or "")) != c:
                continue
            for st in r.get("streams") or []:
                if st.get("th"):
                    cache[key] = st["th"]
                    write_json(NEXT_ART, cache)
                    return st["th"]
    return ""


def next_store(p):
    """(住所, ボタンの文字)。記録の url → steam_media の Steam のページ → steam_ids の appid。無ければ None。"""
    import match as M
    u = p.get("url") or ""
    if not u:
        u = ((read_json(DATA / "steam_media.json", {}) or {}).get(p["game"]) or {}).get("store") or ""
    if not u:
        ids = (read_json(DATA / "steam_ids.json", {}) or {}).get("id") or {}
        c = M.compact(p["game"])
        v = next((v for k, v in ids.items() if isinstance(v, int) and M.compact(k) == c), None)
        if v:
            u = f"https://store.steampowered.com/app/{v}/"
    if not u.startswith("http"):
        return None
    return u, ("Steamで見る" if "store.steampowered.com" in u else "公式ページを見る")


def _next_item(p, home, show_date=True):
    slugs = read_json(DATA / "game_slugs.json", {}) or {}
    sl = slugs.get(p["game"])
    href = f'{home}g/{urllib.parse.quote(sl)}/' if sl else ""
    name = f'<a href="{href}">{e(p["game"])}</a>' if sl else e(p["game"])
    d = p["date"]
    date_s = (f'<span class="nx-d">{int(d[5:7])}月{int(d[8:10])}日</span>' if show_date else "")
    txt = f'<span class="rc-b">{e(p["text"])}</span>' if p.get("text") else ""
    af = p.get("after")
    after = (f'<span class="nx-af">📈 紹介の{af["何日後"]}日後に{af["チャンネル数"]}チャンネルまで増えました</span>'
             if af else "")
    art = next_art(p)
    img = (f'<img class="nx-img" src="{e(art)}" alt="『{e(p["game"])}』" loading="lazy" '
           'referrerpolicy="no-referrer">' if art else '<span class="nx-img"></span>')
    if href and art:
        img = f'<a class="nx-imga" href="{href}">{img}</a>'
    # ★売り場へのリンク（2026-12-23 たろちんさん「この紹介からSteamに飛べないの普通に不親切かも」）
    st = next_store(p)
    store = (f'<a class="nx-st" href="{e(st[0])}" target="_blank" rel="noopener">{st[1]} →</a>'
             if st else "")
    return f'<div class="rc nx">{img}{date_s}<span class="rc-h">{name}</span>{txt}{after}{store}</div>'


def ssr_next(home, day=None, n=3):
    """day を渡せばその日に紹介したもの、渡さなければ直近 n 本。無ければ空。"""
    ps = next_picks_all()
    ps = [p for p in ps if p["date"] == day] if day else ps[:n]
    if not ps:
        return ""
    return ("".join(_next_item(p, home, show_date=not day) for p in ps)
            + f'<a class="nx-more" href="{home}next/">{NEXT_MORE}</a>')


def next_index_html(home="../"):
    """/next/ のページの中身。これまで紹介したもの全部を新しい順に。"""
    ps = next_picks_all()
    out = [f"<h2>{NEXT_TITLE}</h2>",
           f'<p class="lead">{NEXT_NOTE}。ここにはこれまで紹介したゲームをすべて残しています（{len(ps)}本）。'
           "紹介したあとに配信が伸びたものには 📈 を付けています"
           "（当サイトの集計で、紹介の3〜21日後にその日の配信全体に占める割合が3倍以上・8チャンネル以上になったもの）。</p>",
           '<div class="rclist">']
    out += [_next_item(p, home) for p in ps]
    out.append("</div>")
    return "\n".join(out)


# ★ランキングの見方（2026-11-27）。トップのいちばん下に置く。数字の読み方を、このサイトの言葉で説明する
GUIDE_HTML = """
<h2>ランキングの見方</h2>
<p><b>「みんなが遊んでるゲーム」</b>は、直近24時間にそのゲームを配信したチャンネルの数・配信の本数・再生数を合わせた独自のスコアで並べています。
いちばん重く見ているのは<b>何チャンネルが配信したか</b>です。ひとりがたくさん投稿しても、それだけでは上に来ません。</p>
<p><b>「急上昇」</b>は、今日の配信がふだん（それまでの日の平均）の何倍あったかで並べています。
Apex やマインクラフトのように毎日たくさん配信されるゲームは倍率が上がりにくく、<b>まだ数は少ないのに急に増えたゲーム</b>が上に来ます。「次に流行るゲーム」の兆しは、たいていここに先に出ます。</p>
<p><b>チャンネル数と本数の差</b>にも意味があります。チャンネル数が多ければ、いろいろな人に広がっているということ。本数のわりにチャンネル数が少なければ、少ない人数が何度も続けて遊んでいる（長く遊べるゲームや、シリーズで配信されている）ということです。</p>
<p>数字はすべて、当サイトが配信のタイトルを読んで数えた独自の集計です。YouTubeが提供する数値ではありません。
毎日のコラムでは、その日いちばん気になる動きを1つ選んで、配信やSteamのレビュー、公式の発表を読んで背景を書いています。</p>
"""


def special_html(item):
    """まとめ1本ぶんの中身。"""
    c = item["col"]
    out = [f'<p class="when">{e(item["heading"])}</p>',
           f'<h1>{e(c.get("title"))}</h1>']
    # 記事のページは /w/<key>/ の中なので、カードは隣に置いてある
    th = special_thumb(c, item, home="")
    if th["th"]:
        src = th["th"] if th["th"].startswith("http") else "card.png"
        # 断りが要るのは借りた画像だけ。こちらで作ったカードには付けない
        cap = ("" if th["own"]
               else f'<figcaption>YouTube ／ {e(th["by"])}</figcaption>')
        out.append(f'<figure class="dochero{" own" if th["own"] else ""}">'
                   f'<img src="{e(src)}" alt="" loading="lazy">{cap}</figure>')
    if str(c.get("lead", "")).strip():
        out.append(f'<p class="lead">{rich(c["lead"])}</p>')
    for sec in c.get("sections") or []:
        if str(sec.get("h", "")).strip():
            out.append(f'<h2>{e(plain(sec["h"]))}</h2>')
        for para in str(sec.get("body", "")).split("\n"):
            if para.strip():
                out.append(f"<p>{rich(para.strip())}</p>")
    out.append(records_html(c.get("records")))
    out.append(week_columns_html(item))
    srcs = c.get("sources") or []
    if srcs:
        out.append("<h2>出典</h2><ul>")
        out += [f'<li><a href="{e(s.get("u"))}" target="_blank" '
                f'rel="noopener">{e(s.get("t") or s.get("u"))}</a></li>' for s in srcs]
        out.append("</ul>")
    return "\n".join(x for x in out if x)


def week_columns_html(item):
    """週まとめの下に、その週の毎日のコラムを全文で載せる（2026-12-31）。
    AdSense 2回目も「有用性の低いコンテンツ」だったので、記録のページ（/d/）は検索から外し、
    コラムは週まとめにまとめて1本の読みものにする（Gemini の見立てとも合わせた）。"""
    if item.get("slug") != "w":
        return ""
    try:
        d0 = datetime.strptime(str(item.get("key")), "%Y-%m-%d")
    except ValueError:
        return ""
    out = []
    for i in range(7):
        d = (d0 + timedelta(days=i)).strftime("%Y-%m-%d")
        cj = read_json(DATA / "columns" / f"{d}.json", None)
        if not isinstance(cj, dict) or not str(cj.get("body") or "").strip():
            continue
        w = "月火水木金土日"[i]
        out.append(f'<h3>{int(d[5:7])}月{int(d[8:10])}日（{w}）『{e(plain(str(cj.get("game") or "")))}』</h3>')
        if str(cj.get("headline") or "").strip():
            out.append(f'<p><b>{e(plain(str(cj["headline"])))}</b></p>')
        for para in str(cj["body"]).split("\n"):
            if para.strip():
                out.append(f"<p>{e(para.strip())}</p>")
        out.append(f'<p class="note"><a href="../../d/{d}/">この日のランキングを見る →</a></p>')
    if not out:
        return ""
    return "<h2>この週の毎日のコラム</h2>\n" + "\n".join(out)


def records_html(rec):
    """まとめの終わりに置く「記録」の表（2026-11-05 たろちんさん）。

        「① 10月に多くの人が配信したゲーム」「② 今月の新顔」
        「③ 前からあるゲームが跳ねた日」の3つをみんなが見れるように
        残しておきたい。こんなこともありました、と出典の間に表として入れたい

    ★**ここは自動では作らない。まとめのJSONに書いたものをそのまま出す。**
      理由は2つある。

      1. **数字を作り直せない。** `data/daily/*.json` は30日で消えるので、
         先月の実人数はもう数え直せない。**記事を書いた日の数字**でなければ、
         同じページの中で本文と表が食い違う
      2. **②の新顔は、機械で選ぶと嘘になる。**（`make_week_card.py` の
         `new_parts` と同じ話）台帳は30日ぶんしか作り直されないので、
         その月に辞書へ足した古いゲームが新顔の顔をする。2026-10を機械で
         選んだら、2019年の『エーペックスレジェンズ』が185人で1位に出た

      だから材料は `period_stats.py --month YYYY-MM --rising --md` の表で、
      **人が見て落としたものをJSONに書く。** 書かなければ何も出ない。

    形（表の数も列の数も自由。そのまま出すだけ）:

        "records": {
          "h": "記録",                        ← 見出し（省略可）
          "note": "10月6日〜31日の26日分です",  ← 表の下の断り書き（省略可）
          "tables": [
            {"h": "① …（実人数の多い順・上位10）",
             "cols": ["ゲーム", "実人数", "本数", "出た日数"],
             "rows": [["Minecraft", "251人", "708本", "30日"], …],
             "note": "この表だけの断り書き（省略可）"}
          ]
        }
    """
    if not isinstance(rec, dict):
        return ""
    tables = [t for t in (rec.get("tables") or []) if isinstance(t, dict)
              and (t.get("rows") or [])]
    if not tables:
        return ""
    out = [f'<h2>{e(str(rec.get("h") or "記録"))}</h2>']
    for t in tables:
        if str(t.get("h") or "").strip():
            out.append(f'<h3 class="rech">{e(plain(t["h"]))}</h3>')
        # ★表の読み方（2026-12-31）。その表から分かることを一文、表の上に
        if str(t.get("lead") or "").strip():
            out.append(f'<p class="reclead">{rich(str(t["lead"]))}</p>')
        # 横に長い表は、せまい画面で枠ごと横に送る（本文は送らない）
        out.append('<div class="recwrap"><table class="rec">')
        cols = [str(x) for x in (t.get("cols") or [])]
        if cols:
            out.append("<thead><tr>"
                       + "".join(f"<th>{e(x)}</th>" for x in cols)
                       + "</tr></thead>")
        out.append("<tbody>")
        # ★棒（2026-12-31）。"bar": 列の番号（0から）を書くと、その列の数の大きさを
        #   横棒で見せる。文字ばかりのページを少しでも絵で読めるように（AdSense の見直し）
        bar = t.get("bar")
        rows_ = [r if isinstance(r, (list, tuple)) else [r] for r in (t.get("rows") or [])]

        def _num(x):
            m = re.search(r"-?\d+(?:\.\d+)?", str(x or "").replace(",", ""))
            return float(m.group()) if m else None
        top = 0.0
        if isinstance(bar, int) and not isinstance(bar, bool):
            top = max([_num(r[bar]) or 0 for r in rows_ if len(r) > bar] or [0])
        for cells in rows_:
            tds = []
            for ci, x in enumerate(cells):
                v = e(str("" if x is None else x))
                n = _num(x) if (ci == bar and top > 0) else None
                if n is not None and n > 0:
                    tds.append(f'<td class="barc"><span class="bar" style="width:{max(3, round(100 * n / top))}%"></span>'
                               f'<span class="barv">{v}</span></td>')
                else:
                    tds.append(f"<td>{v}</td>")
            out.append("<tr>" + "".join(tds) + "</tr>")
        out.append("</tbody></table></div>")
        if str(t.get("note") or "").strip():
            out.append(f'<p class="recnote">{rich(str(t["note"]))}</p>')
    if str(rec.get("note") or "").strip():
        out.append(f'<p class="recnote">{rich(str(rec["note"]))}</p>')
    return "\n".join(out)


def specials_index_html(items):
    """まとめの一覧ページ。"""
    if not items:
        return ("<h1>週・月のまとめ</h1>"
                "<p>まだありません。毎週月曜と毎月1日に追加していきます。</p>")
    out = ["<h1>週・月のまとめ</h1>",
           "<p>毎日のコラムが「その日起きたこと」なのに対して、ここでは"
           "1日を見ているだけでは分からないことを書いています。</p>"]
    for kind, slug, label in SPECIALS:
        rows = [x for x in items if x["kind"] == kind]
        if not rows:
            continue
        out.append(f'<h2>{e(label)}</h2><div class="mtlist">')
        for x in rows:
            th = special_thumb(x["col"], x, home="../")
            img = (f'<img src="{e(th["th"])}" alt="" loading="lazy">'
                   if th["th"] else "")
            out.append(f'<a class="mt" href="../{x["slug"]}/{e(x["key"])}/">{img}'
                       f'<div class="txt"><div class="tt">{e(x["title"])}</div>'
                       f'<div class="sub">{e(x["heading"])}</div></div></a>')
        out.append("</div>")
    return "\n".join(out)


def sns_html(cfg):
    """フッターに出す、ハヤリゲー自身のSNSへのリンク。

    data/site_config.json の bluesky_handle / x_handle に書いたものだけ出す。
    空なら出さない。Xのユーザー名が決まってからコードを直さずに済むように、
    設定ファイル側で持たせている。

    サイトとアカウントを相互にリンクしておくと、片方を見つけた人が
    もう片方にたどり着ける。Blueskyはハンドルが hayarige.com なので、
    ドメインを持っていること自体が本人証明にもなる。
    """
    out = []
    bs = str(cfg.get("bluesky_handle") or "").strip().lstrip("@")
    xh = str(cfg.get("x_handle") or "").strip().lstrip("@")
    if bs:
        out.append(f'<a class="flink" href="https://bsky.app/profile/{e(bs)}" '
                   f'target="_blank" rel="noopener me">Bluesky</a>')
    if xh:
        out.append(f'<a class="flink" href="https://x.com/{e(xh)}" '
                   f'target="_blank" rel="noopener me">X</a>')
    return "".join(out)


# 共有ボタンと公式アカウントのボタンに付ける印。
# 各社のロゴをそのまま描き写すと、細部が違ったときに「偽物のロゴ」になる。
# ここでは、どのサービスかが分かる程度の簡単な形にとどめて、
# 見分けは色と名前（X / Bluesky / LINE）でつけている。
ICON_X = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18.244 2.25h3.308'
          'l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 '
          '2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z"/></svg>')
ICON_BS = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5.77 3.44C8.34 5.37 '
           '11.1 9.28 12 11.38c.9-2.1 3.66-6.01 6.23-7.94C20.08 2.05 23 .96 23 4.29c0 '
           '.67-.38 5.6-.6 6.4-.78 2.78-3.62 3.49-6.14 3.06 4.41.75 5.53 3.23 3.11 5.72'
           '-4.6 4.72-6.61-1.19-7.13-2.7-.09-.28-.14-.41-.14-.3 0-.11-.05.02-.14.3-.52 '
           '1.51-2.53 7.42-7.13 2.7-2.42-2.49-1.3-4.97 3.11-5.72-2.52.43-5.36-.28-6.14'
           '-3.06C.98 9.89.6 4.96.6 4.29.6.96 3.52 2.05 5.37 3.44Z"/></svg>')
# RSSの印。各社のロゴではなく、RSSの共通の記号（点と2本の弧）。
# これは誰かの商標ではないので、そのまま描いてよい。
# 「リンクをコピー」のアイコン（2026-10-15）。紙が2枚重なった形。
# .share .sh svg が fill:currentColor なので、線ではなく塗りで描く。
ICON_CP = ('<svg viewBox="0 0 24 24" aria-hidden="true">'
           '<path d="M9 1.6h9.4A3 3 0 0 1 21.4 4.6V16h-2.2V4.6a.8.8 0 0 0-.8-.8H9z"/>'
           '<path d="M5.6 6h9.2a3 3 0 0 1 3 3v10.4a3 3 0 0 1-3 3H5.6a3 3 0 0 1-3-3V9'
           'a3 3 0 0 1 3-3zm0 2.2a.8.8 0 0 0-.8.8v10.4c0 .44.36.8.8.8h9.2a.8.8 0 0 0 '
           '.8-.8V9a.8.8 0 0 0-.8-.8z"/></svg>')


ICON_RSS = ('<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6.2" cy="17.8" '
            'r="2.2"/><path d="M4 10.1v3.1a6.8 6.8 0 0 1 6.8 6.8h3.1C13.9 14.6 '
            '9.4 10.1 4 10.1Zm0-6.1v3.1c7 0 12.8 5.7 12.8 12.9H20C20 11.1 12.9 4 '
            '4 4Z"/></svg>')

ICON_HB = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4.6 3.2h3.6c1.7 0 '
           '2.9.3 3.7.9.8.6 1.2 1.5 1.2 2.7 0 .7-.2 1.3-.5 1.8-.3.5-.8.9-1.4 1.1.8.2 '
           '1.4.6 1.8 1.2.4.6.6 1.3.6 2.2 0 1.3-.4 2.3-1.3 3-.9.7-2.1 1-3.7 1H4.6V3.2Zm3.4 '
           '5.6c.7 0 1.2-.1 1.5-.4.3-.3.5-.7.5-1.2s-.2-.9-.5-1.2c-.4-.2-.9-.4-1.6-.4h-.8v3.2'
           'h.9Zm.2 5.9c.8 0 1.3-.1 1.7-.4.4-.3.6-.8.6-1.4 0-.6-.2-1-.6-1.3-.4-.3-1-.4-1.8-.4'
           'h-1v3.5h1.1ZM17.5 14.1c.6 0 1.1.2 1.5.6.4.4.6.9.6 1.5s-.2 1.1-.6 1.5c-.4.4-.9.6'
           '-1.5.6s-1.1-.2-1.5-.6a2 2 0 0 1-.6-1.5c0-.6.2-1.1.6-1.5.4-.4.9-.6 1.5-.6Zm1.3-1.4'
           'h-2.5V3.2h2.5v9.5Z"/></svg>')
ICON_LN = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.4c5.51 0 10 3.63 '
           '10 8.1 0 1.78-.7 3.39-2.22 4.98-2.2 2.53-7.12 5.62-8.24 6.09-1.07.45-.94-.29'
           '-.9-.55l.15-.88c.03-.27.07-.68-.03-.94-.11-.29-.57-.44-.9-.51C5 18.03 1.99 '
           '14.8 1.99 10.5c0-4.47 4.5-8.1 10.01-8.1ZM8.2 8.2H6.78c-.22 0-.4.18-.4.39v4.8'
           'c0 .22.18.39.4.39h2.96c.22 0 .4-.17.4-.39v-.72c0-.21-.18-.39-.4-.39H7.97V8.59'
           'c0-.21-.17-.39-.39-.39Zm3.24 0h-.72c-.22 0-.39.18-.39.39v4.8c0 .22.17.39.39.39'
           'h.72c.22 0 .4-.17.4-.39v-4.8c0-.21-.18-.39-.4-.39Zm5.35 0h-.72c-.22 0-.4.18-.4'
           '.39v2.85L13.47 8.4a.4.4 0 0 0-.32-.2h-.76c-.22 0-.4.18-.4.39v4.8c0 .22.18.39.4'
           '.39h.72c.22 0 .4-.17.4-.39v-2.85l2.2 2.97c.07.1.19.16.31.16h.77c.22 0 .39-.17'
           '.39-.39v-4.8c0-.21-.17-.39-.39-.39Zm4.02 0h-2.96c-.22 0-.4.18-.4.39v4.8c0 .22'
           '.18.39.4.39h2.96c.22 0 .39-.17.39-.39v-.72c0-.21-.17-.39-.39-.39h-1.85v-.72h1.85'
           'c.22 0 .39-.17.39-.39v-.72c0-.22-.17-.39-.39-.39h-1.85V9.7h1.85c.22 0 .39-.17'
           '.39-.39v-.72c0-.21-.17-.39-.39-.39Z"/></svg>')


def follow_html(cfg, home=""):
    """ハヤリゲー自身のSNSへのリンク。共有ボタンとは役割が違うので分けてある。

    共有ボタン … 読んだ人が「これを広める」ためのもの
    こちら     … 読んだ人が「次からも追う」ためのもの
    混ぜると、どちらのつもりで押したのかが分からなくなる。

    ハンドルは data/site_config.json から読む（bluesky_handle / x_handle）。
    空のものは出さない。
    """
    bs = str(cfg.get("bluesky_handle") or "").strip().lstrip("@")
    xh = str(cfg.get("x_handle") or "").strip().lstrip("@")
    if not (bs or xh):
        return ""
    out = ['<div class="follow"><span class="fl-l">ハヤリゲーの更新を受け取る</span>']
    if xh:
        out.append(f'<a class="f-x" href="https://x.com/{e(xh)}" target="_blank" '
                   f'rel="noopener me">{ICON_X}Xでフォロー</a>')
    if bs:
        out.append(f'<a class="f-bs" href="https://bsky.app/profile/{e(bs)}" '
                   f'target="_blank" rel="noopener me">{ICON_BS}Blueskyでフォロー</a>')
    # RSSもここに並べる（2026-10-09 たろちんさん）。
    #
    #   > サイト下部のテキストリンクは知ってる。ここは誰も見てないので、
    #   > トップページ上部の（略）並びにRSSのボタンが並んでいるほうがよい
    #
    # フッターのリンクは前からあるが、**追う手段を選ぶ場所は上の1か所**に
    # まとまっていないと意味がない。RSSはX・Blueskyと違って
    # 「流れていかない」ので、いちばん長く届く。
    # home は呼び出し側から渡す。__HOME__ の置き換えはこれより前に
    # 走るので、ここで書いても置き換わらない（2026-10-09に踏んだ）
    out.append(f'<a class="f-rss" href="{home}feed.xml">' + ICON_RSS
               + 'RSSで購読</a>')
    return "".join(out) + "</div>"


def share_html(text, url, label):
    """共有ボタン。**外部のスクリプトは1行も使わない。**

    X・Bluesky・LINE・はてブの4つはただのリンク。
    「リンクをコピー」だけ <button> で、site/template.html に直接書いた
    十数行のJavaScriptで動く（2026-10-15 に追加。下の★を読むこと）。

    ボタンの正体はどのサービスも「本文とURLを載せた投稿画面を開くURL」なので、
    JavaScriptを読み込む必要がない。外部スクリプトを貼ると、そのぶん
    ページが重くなるうえ、読者がどのページを見たかが相手に伝わる。
    このサイトは「Cookieを置かず、閲覧者を個人として追跡しない」と
    説明ページに書いてある。書いたことは守る。

    URLの形は各社の公式ドキュメントで確かめた（2026-09-24）。
      X       https://x.com/intent/post?text=&url=
      Bluesky https://bsky.app/intent/compose?text=   ※urlの項目が無い。本文に含める
      LINE    https://social-plugins.line.me/lineit/share?url=&text=
      はてブ  https://b.hatena.ne.jp/entry/ + ページのURL

    はてなブックマークの公式のボタンはJavaScriptを読み込む形だが、
    それが足すのは「何人がブックマークしたか」の吹き出しだけで、
    リンク自体（上の形）はスクリプト無しでそのまま動く。
    色 #00A4DE ははてな公式のブランドページに載っている値。
    """
    def q(v):
        # / も含めて全部エスケープする。クエリの中に生の / を残すと、
        # 受け取る側の実装によっては途中で切られることがある。
        return urllib.parse.quote(v, safe="")
    x = f"https://x.com/intent/post?text={q(text)}&url={q(url)}"
    bs = f"https://bsky.app/intent/compose?text={q(text + chr(10) + url)}"
    ln = f"https://social-plugins.line.me/lineit/share?url={q(url)}&text={q(text)}"
    # はてブだけURLを素のまま置く（公式のボタンがこの形）
    hb = "https://b.hatena.ne.jp/entry/" + url
    # ★「リンクをコピー」（2026-10-15 読者からの要望）
    #
    #   > リンク共有をX、ブルスカだけじゃなくて『URLをコピー』みたいなので
    #   > 他のSNSにも気軽に貼れるようにURLと文言みたいなのセットで
    #   > 出せるようにしてもらえたら
    #
    # Discord・Threads・Slack・Mastodon・各種DM…**投稿画面を開くURLが
    # 用意されていない場所のほうが多い。** 一つずつボタンを足していっても
    # 追いつかないので、「文とURLをまとめて写す」1つに寄せた。
    #
    # ここだけ <a> ではなく <button> で、JavaScriptが要る
    # （クリップボードはリンクでは扱えない）。ただし**外部のスクリプトは
    # 1行も読まない。** 中身は site/template.html に直接書いた十数行で、
    # どこにも何も送らない。「Cookieを置かず、閲覧者を個人として追跡しない」
    # という説明ページの約束は、これまでどおり守る。
    #
    # 改行を属性に生で書くと、環境によっては空白に潰れる。&#10; で入れる。
    cp = e(text + chr(10) + url).replace(chr(10), "&#10;")
    btn = ('<a class="sh sh-{k}" href="{u}" target="_blank" '
           'rel="noopener nofollow">{i}{n}</a>')
    return ('<div class="share"><span class="sh-l">' + e(label) + "</span>"
            + btn.format(k="x", u=e(x), n="X", i=ICON_X)
            + btn.format(k="bs", u=e(bs), n="Bluesky", i=ICON_BS)
            + btn.format(k="ln", u=e(ln), n="LINE", i=ICON_LN)
            + btn.format(k="hb", u=e(hb), n="はてブ", i=ICON_HB)
            + f'<button type="button" class="sh sh-cp" data-copy="{cp}">'
            + ICON_CP + '<span class="sh-cp-t">リンクをコピー</span></button>'
            + "</div>")


# ---------------------------------------------------------------- 広告（AdSense）
# 2026-09-26 たろちんさんと相談して入れた。順番は「申請の下ごしらえ → 申請 →
# 通ったら広告を出す」で、**そのどの段階にいるかを data/site_config.json の
# "ads" 1語で切り替える。**
#
# なぜ1語にしたか: このサイトは説明ページに「Cookieを置かず、閲覧者を個人として
# 追跡しない」と書いてある。広告を出せばそれは嘘になる。かといって、まだ広告が
# 無いうちから「Google広告のCookieを使っています」と書くのも嘘である。
# **書いてあることと動いているものが食い違うのが、いちばん損をする。**
# 文面をひとつの印に紐づけておけば、切り替えを忘れられない。
#
# Googleが求めている開示（support.google.com/adsense/answer/1348695 で確認）
#   ・第三者配信事業者（Googleを含む）がCookieを使って広告を配信すること
#   ・Cookieによって、過去のアクセス情報に基づく広告が表示されること
#   ・利用者が広告設定で パーソナライズ広告を無効にできること
# 下の ADS_ON の文面は、この3つをそのまま日本語にしたもの。

ADS_NONE, ADS_PENDING, ADS_ON = "none", "申請中", "掲載中"


def ads_mode(cfg):
    m = str((cfg or {}).get("ads") or ADS_NONE).strip()
    return m if m in (ADS_NONE, ADS_PENDING, ADS_ON) else ADS_NONE


def head_extra(cfg):
    """AdSenseの管理画面から渡されるタグを、そのまま <head> に入れる。

    所有権の確認に使うメタタグと、広告を出すためのスクリプトの両方が
    ここを通る。どちらも文面はGoogleが指定するので、こちらで組み立てず
    「貼られたものをそのまま出す」形にしてある。
    まちがって本文やスタイルを貼っても事故らないよう、<meta> と <script> の
    行だけ通す。
    """
    raw = str((cfg or {}).get("adsense_head") or "").strip()
    if not raw:
        return ""
    ok = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    for ln in ok:
        if not re.fullmatch(r"<(meta|script)\b[^<>]*>(</script>)?", ln):
            log(f"site_config.json の adsense_head に、そのまま出せない行が"
                f"ありました（無視します）: {ln[:60]}")
            return ""
    return "".join(ok)


def ads_txt(cfg):
    """ads.txt の中身。AdSenseのサイトIDを入れると出る。

    必須ではないが、Googleが「入れることを強く推奨」している
    （support.google.com/adsense/answer/12171612 で確認）。
    自分の広告枠を売ってよい相手を宣言するファイルで、なりすましを防ぐ。
    """
    pid = str((cfg or {}).get("adsense_pub_id") or "").strip()
    if not re.fullmatch(r"pub-\d{10,20}", pid):
        return ""
    return f"google.com, {pid}, DIRECT, f08c47fec0942fa0\n"


def ads_party_li(cfg):
    """第三者の一覧に入れる、広告事業者の1行。

    **ここは必ず1行出す。** YouTubeの審査（III.A.2f）は
    「第三者が広告を含むコンテンツを配信することを開示していない」が違反。
    申請中でまだ出していない段階でも、何をどうするつもりかは書いておく。
    """
    m = ads_mode(cfg)
    if m == ADS_NONE:
        return ""
    if m == ADS_PENDING:
        return ("  <li><b>Google AdSense</b> … 広告の配信を申請中です。"
                "<b>現在は広告を表示していません。</b>"
                "掲載を始めるときは、この欄と下の「広告について」を"
                "同じ日に書き換えます</li>\n")
    return ("  <li><b>Google AdSense</b>（Google LLC） … 広告の配信。"
            "Cookieを使用して、利用者の過去のアクセスにもとづく広告を"
            "表示します</li>\n")


def ads_privacy_html(cfg):
    """プライバシーのページに出す、広告についての説明。"""
    m = ads_mode(cfg)
    if m == ADS_NONE:
        return ""
    if m == ADS_PENDING:
        return """
<h3>広告について</h3>
<p>当サイトは現在、Google AdSense による広告の掲載を申請しています。
<b>この文章を書いている時点では、広告は表示していません。</b>
審査を通って広告を出し始めたときは、このページを同時に書き換え、
どのCookieが使われるかをここに明記します。</p>
"""
    return """
<h3>広告について</h3>
<p>当サイトは第三者配信の広告サービス <b>Google AdSense</b> を利用しています。</p>
<p>第三者配信事業者（Googleを含む）は、Cookie を使用して、
利用者が過去に当サイトや他のサイトへアクセスした情報にもとづく広告を配信します。
Google が広告 Cookie を使用することにより、Google やそのパートナーは、
当サイトや他のサイトへのアクセス情報にもとづく広告を利用者に表示できます。</p>
<p>パーソナライズ広告は、
<a href="https://www.google.com/settings/ads" target="_blank" rel="noopener">広告設定</a>
で無効にできます。第三者配信事業者による Cookie の使用を無効にする方法は
<a href="https://www.aboutads.info/choices/" target="_blank" rel="noopener">www.aboutads.info</a>
をご覧ください。</p>
<p>広告の内容は配信事業者が決めており、当サイトが選んでいるものではありません。
ランキングの順位や、コラムで取り上げるゲームの選び方は、
広告とは一切関係ありません。</p>
"""


def terms_html(cfg):
    """利用規約。2026-09-27に作った。

    きっかけはYouTubeのクォータ申請で、**提出書類に「利用規約のドキュメント」が
    必須で入っていた**こと。当サイトには無かった。

    ただ、申請のためだけのものにはしない。数字を出して人の名前を載せる
    サイトなので、**何を保証して何を保証しないか**はもともと書いておくべきもの。
    実際にやっていることだけを書く。書けないことは書かない。
    """
    mail = str(cfg.get("contact_email") or "").strip()
    return f"""
<p class="lead">ハヤリゲー（以下「当サイト」）をご利用いただく際の決まりです。
むずかしい言い回しは避けて、実際にやっていることだけを書いています。</p>

<h2>1. 当サイトは何か</h2>
<p>当サイトは、日本語圏のVTuber・ゲーム実況者がYouTubeに出している配信の
タイトルを毎日集めて、いまどのゲームが配信されているかを数え、
ランキングとして公開している個人運営のサイトです。</p>

<h2>2. 数字の出どころと、保証しないこと</h2>
<p><b>ゲーム名の判定・件数・倍率は、すべて当サイトが独自に作った数字です。</b>
YouTubeが提供している数値や分類ではありません
（再生数だけはYouTubeが返す数字そのものです）。</p>
<p>数えているのは当サイトが登録しているチャンネルの範囲だけで、
日本のゲーム配信のすべてではありません。判定の誤りや取りこぼしもあります。
気づいたものは直していますが、<b>内容の正確性・完全性を保証するものではありません。</b>
当サイトの情報をもとに何かを判断された結果について、責任は負いかねます。</p>

<h2>3. 配信者・権利者の方へ</h2>
<p>当サイトはYouTubeが公開しているデータのみを扱っています。
<b>配信者ごとの評価・採点・収益の推定は一切行いません。</b>
順位を付けているのはゲームであって、人ではありません。</p>
<p>集計に含めてほしくない場合や、コラムでの紹介について気になる点がある場合は、
下の連絡先へご連絡ください。確認のうえ対応します。</p>
<p>配信のタイトル・チャンネル名・サムネイルの権利は、それぞれの権利者に帰属します。
当サイトはこれらを紹介の範囲で表示し、
<b>取得から30日を過ぎたものは削除しています</b>（YouTubeの開発者ポリシーに沿った運用です）。</p>

<h2>4. 引用・転載について</h2>
<p>当サイトが数えた集計値（ランキング、件数、チャンネル数）は、
出典として当サイトの名前とURLを書いていただければ、自由に引用してかまいません。
コラムの本文をそのまま転載することはご遠慮ください。</p>

<h2>5. やめていただきたいこと</h2>
<ul>
  <li>自動化した手段で、当サイトへ過度な回数の接続を行うこと</li>
  <li>当サイトの表示内容を改変して、当サイトの発表として広めること</li>
  <li>法令に反する目的、または第三者の権利を侵害する目的での利用</li>
</ul>

<h2>6. 外部のサイトへのリンク</h2>
<p>ランキングやコラムから、SteamやAmazonの商品ページへリンクしています。
Amazonへのリンクには紹介料の識別子が付いています。
<a href="../privacy/">お問い合わせ・プライバシー</a>に詳しく書いています。
リンク先での購入や登録について、当サイトは責任を負いません。</p>

<h2>7. この規約の変更</h2>
<p>必要になったときに更新します。変更したときは、このページの内容を書き換えます。</p>

<h2>8. 連絡先</h2>
<p>{('<a href="mailto:' + e(mail) + '">' + e(mail) + '</a>') if mail else '準備中です。'}</p>

<p style="color:var(--ink-3);font-size:12.5px;margin-top:22px">
制定 2026年9月27日 ／ 準拠法は日本法とします。</p>
"""


def privacy_html(cfg):
    """プライバシーと問い合わせ先。広告や解析を入れるなら要るページ。

    **2026-10-14 全面改稿。** きっかけは YouTube API Services の
    コンプライアンス審査で、プライバシーポリシーに4点の違反を指摘されたこと
    （ToS Violations Report V.1、Project 1022007135224）。

      III.A.2b … YouTube API サービスを使っていると利用者に知らせていない
      III.A.2d … どんなデータを取得・保存・利用しているか説明していない
      III.A.2f … 第三者が広告などを配信することを開示していない
      III.A.2h … 保存データの削除手順と、Googleのセキュリティ設定ページから
                 アクセスを取り消す方法を書いていない
      III.D.2c.i … 認可の取り消し方法を分かりやすく示していない

    **4つとも「書いていないこと」への指摘で、やっていることを変える必要は
    なかった。** だから内容は実際の動作そのままで、書き方だけ足している。

    ★ **英語の節を最後に置いてある。** 審査しているのは英語話者で、
      機械翻訳で読まれると要件を満たしているかが伝わらない。消さないこと。

    ★ **ここに書いたことは、動いているものと必ず一致させる。**
      AdSenseの審査が通ったとき、取得する項目を増やしたとき、
      保存期間を変えたときは、このページを同じ日に直す。
    """
    mail = str(cfg.get("contact_email") or "").strip()
    mail_html = (f'<p><a href="mailto:{e(mail)}">{e(mail)}</a></p>'
                 if mail else
                 "<p>準備中です。</p>")
    mail_in = (f'<a href="mailto:{e(mail)}">{e(mail)}</a>'
               if mail else "上のお問い合わせ先")
    return f"""
<h2>お問い合わせ</h2>
<p class="lead">数字の間違い、ゲーム名の取り違え、掲載についてのご相談など、
こちらへお願いします。</p>
{mail_html}
<p>配信者・権利者の方へ。当サイトの集計に含めてほしくない場合や、
コラムでの紹介について気になる点がある場合も、同じ窓口へご連絡ください。
確認のうえ対応します。</p>

<h2>YouTube API サービスの利用について</h2>
<p><b>当サイトは YouTube API サービス（YouTube Data API v3）を利用しています。</b>
当サイトのご利用にあたっては、
<a href="https://www.youtube.com/t/terms" target="_blank" rel="noopener">YouTube利用規約</a>
および
<a href="https://policies.google.com/privacy" target="_blank" rel="noopener">Googleプライバシーポリシー</a>
が適用されます。あわせてお読みください。</p>

<h3>当サイトがログインを求めないこと</h3>
<p><b>当サイトには会員登録もログインもありません。</b>
閲覧者のYouTubeアカウントやGoogleアカウントに接続することはなく、
<b>認可（OAuth）を求めたことは一度もありません。</b>
したがって当サイトは、閲覧者のアカウントに属する情報
（視聴履歴、登録チャンネル、非公開の動画、プレイリスト、コメントなど）を
<b>取得も保存もしていません。</b></p>

<h3>当サイトが取得しているもの</h3>
<p>当サイトが YouTube API から取得しているのは、
<b>誰でも見られる形で公開されている動画・チャンネルの情報だけ</b>です。
具体的には次の項目です。</p>
<ul>
  <li>動画ID・動画のタイトル・公開日時・再生回数・動画のサムネイル画像のURL</li>
  <li>チャンネルID・チャンネル名・チャンネルのサムネイル画像のURL・登録者数</li>
  <li>その動画が配信（ライブ）かどうかの区別</li>
</ul>
<p>これらを使って、当サイトは<b>配信タイトルを読んでゲーム名を判定し、
その日に何件・何チャンネルが配信したかを数えています。</b>
この判定と集計は当サイトが独自に行っているもので、
YouTubeが提供する数値や分類ではありません。</p>

<h3>保存している期間と、消し方</h3>
<p>取得したデータは<b>1日2回（日本時間 7:00 と 19:00）に取り直して</b>います。</p>
<p><b>配信タイトル・チャンネル名・サムネイル・動画IDなど、YouTubeから取得した
情報は、取得から30日を過ぎた時点ですべて自動的に削除しています。</b>
30日を過ぎた日の記録に残るのは、当サイトが数えた「その日どのゲームが何件」
という集計値だけで、元のタイトルや動画の情報は残していません。
これは YouTube の開発者ポリシー（III.E.4）に沿った運用です。</p>
<p>個別の削除のご希望にも応じます。{mail_in} へご連絡いただければ、
<b>7日以内に該当するデータを削除</b>します。</p>

<h3>Googleのアカウント側から接続を切る方法</h3>
<p>上に書いたとおり、当サイトは閲覧者のアカウントへの接続を求めていないため、
通常は取り消すものがありません。それでもご自身のGoogleアカウントに
接続されているアプリを確認・解除したい場合は、Googleのセキュリティ設定ページ
から、いつでもご自身で行えます。</p>
<p><a href="https://myaccount.google.com/connections?filters=3,4"
 target="_blank" rel="noopener">https://myaccount.google.com/connections?filters=3,4</a></p>
<p>このページを開き、取り消したいサービスを選んで「アクセス権を削除」を押すと、
そのサービスからアカウントへの接続が解除されます。</p>

<h2>閲覧者について集めていること</h2>
<p>ページの閲覧数を知るために <b>Cloudflare Web Analytics</b> を使っています。
このしくみは <b>Cookieを置きません</b>。閲覧者を個人として識別したり、
サイトをまたいで追いかけたりすることもありません。
分かるのは「どのページが何回見られたか」「どこから来たか」といった
まとまった数字だけです。</p>
<p>当サイトが、閲覧者の氏名・メールアドレス・電話番号などを
入力させて集めることはありません。お問い合わせをメールでいただいた場合、
その内容と差出人のアドレスは、返信と対応のためだけに使います。</p>

<h2>第三者が配信するコンテンツ・広告について</h2>
<p><b>当サイトのページには、当サイト以外の事業者が配信するコンテンツが
含まれています。</b>これらの事業者は、それぞれの方針にもとづいて
Cookieなどの技術を使用することがあります。</p>
<ul>
  <li><b>YouTube（Google LLC）</b> … 配信のサムネイル画像は、
      当サイトが保存したものではなく、YouTubeのサーバーから直接表示しています</li>
  <li><b>Cloudflare, Inc.</b> … サイトの配信とアクセス解析</li>
  <li><b>Amazon</b> … 商品ページへのリンク（紹介料の識別子が付いています）</li>
{ads_party_li(cfg)}</ul>
<p>各事業者がどのような情報を扱うかは、それぞれの事業者の
プライバシーポリシーに従います。</p>
{ads_privacy_html(cfg)}

<h2>外部のサイトへのリンク</h2>
<p>ランキングやコラムから、SteamやAmazonの商品ページへリンクしています。
このうちAmazonへのリンクには紹介料の識別子が付いています。
Amazonのアソシエイトとして、当サイトは適格販売により収入を得ています。</p>
<p>リンク先での購入や登録について、当サイトは責任を負いません。
リンク先のプライバシーの扱いは、それぞれのサイトの方針に従います。</p>

<h2>免責</h2>
<p>掲載している数字は、当サイトが登録しているチャンネルの範囲で数えたものです。
日本のゲーム配信のすべてではありません。判定の誤りや取りこぼしもあります。
気づいたものは直していますが、内容の正確性を保証するものではありません。</p>

<h2 id="en">Privacy Policy (English)</h2>
<p class="lead">This is the English version of the privacy policy above,
provided for readers who do not read Japanese. Both versions describe the
same practices.</p>

<h3>Use of YouTube API Services</h3>
<p><b>This website uses YouTube API Services</b> (YouTube Data API v3).
By using this website you are agreeing to be bound by the
<a href="https://www.youtube.com/t/terms" target="_blank" rel="noopener">YouTube Terms of Service</a>,
and your information is handled in accordance with the
<a href="https://policies.google.com/privacy" target="_blank" rel="noopener">Google Privacy Policy</a>.</p>

<h3>No sign-in, and no Authorized Data</h3>
<p><b>This website has no user accounts and no sign-in.</b> It never connects
to a visitor's YouTube or Google account, and <b>it has never requested OAuth
authorization from any user.</b> It therefore does not access, collect or store
any Authorized Data, including watch history, subscriptions, private videos,
playlists or comments.</p>

<h3>What information this website accesses, collects, stores and uses</h3>
<p>From the YouTube API this website retrieves <b>only publicly available
information about public videos and channels:</b></p>
<ul>
  <li>Video ID, video title, publication time, view count, thumbnail URL</li>
  <li>Channel ID, channel name, channel thumbnail URL, subscriber count</li>
  <li>Whether the video is a live broadcast</li>
</ul>
<p>This website uses that information to identify, from the wording of the
video title, which game is being streamed, and to count how many videos and
how many distinct channels streamed each game on each day. <b>That
identification and those counts are calculated independently by this website.
They are not YouTube metrics and are not provided by YouTube.</b></p>
<p>This website does not ask visitors for any personal information. No name,
e-mail address or telephone number is collected from visitors. If you send us
an e-mail, we use your message and address only to reply and to act on it.</p>

<h3>Refreshing and deleting stored data</h3>
<p>Stored API Data is refreshed <b>twice every day</b> (07:00 and 19:00 Japan
Standard Time). <b>All data retrieved from YouTube — video titles, channel
names, thumbnails and video IDs — is automatically deleted 30 calendar days
after it is retrieved.</b> What remains after 30 days is only this website's
own tally of how many videos and channels were counted for each game on each
day; no YouTube-sourced text or identifiers are kept.</p>
<p>If you would like data relating to you deleted, write to {mail_in} and
<b>we will delete it within 7 calendar days.</b></p>

<h3>Revoking access</h3>
<p>Because this website never requests authorization, there is normally
nothing to revoke. You can nevertheless review and remove any third-party
application's access to your Google account at any time, through the Google
security settings page:</p>
<p><a href="https://myaccount.google.com/connections?filters=3,4"
 target="_blank" rel="noopener">https://myaccount.google.com/connections?filters=3,4</a></p>
<p>Open that page, select the service you wish to disconnect, and choose
"Remove access".</p>

<h3>Third parties serving content, including advertisements</h3>
<p><b>Pages on this website include content served by third parties</b>, which
may use cookies and similar technologies in accordance with their own
policies: <b>YouTube (Google LLC)</b>, whose servers serve the stream
thumbnails directly rather than copies stored by us; <b>Cloudflare, Inc.</b>,
which delivers this site and provides cookieless analytics; <b>Amazon</b>,
through affiliate links; and <b>Google AdSense</b>, for advertising. (Our
AdSense application is still pending and no advertisements are displayed at
this time; this page will be updated on the day serving begins.) Handling of
information by each of these is governed by that company's own privacy
policy.</p>

<h3>Independently calculated figures</h3>
<p>Rankings, video counts, channel counts, multipliers and the daily trend
charts shown on this website are <b>calculated independently by this website
from public video titles.</b> They are clearly labelled as such where they
appear. <b>They are not provided by YouTube and are not YouTube metrics.</b>
View counts shown next to individual videos are the figures returned by the
YouTube API.</p>

<h3>Contact</h3>
<p>{mail_in}</p>

<p style="color:var(--ink-3);font-size:12.5px;margin-top:22px">
最終更新 2026年10月14日 ／ Last updated October 14, 2026</p>
"""


# ---------------------------------------------------------------- ゲームを探す
# 「このゲーム、前はいつランキングに入っていた？」に答えるための索引。
# （2026-09-25 利用者からの要望）
#
# 中身はゲーム名・日付・件数・チャンネル数だけ。**配信タイトルもチャンネル名も
# 入れない。** あれはYouTubeから借りた文字で、30日で消す約束になっている。
# ここに入れると、その約束を破ることになる。
# こちらが数えた集計値は、公開してよいと開発者ポリシーが明示している。
#
# 32日ぶんで10KB。1年ぶんでも0.1MB程度なので、まるごと読み込んで
# 手元で絞り込める。サーバー側の仕掛けは要らない。

GAME_DAYS_MIN = 2      # その日2チャンネル以上が配信したものだけ残す

def day_games(rows):
    """その日の全ゲームを {ゲーム名: [件数, チャンネル数]} にする。

    ランキングのページに残しているのは上位30件まで。だが、このサイトが
    見つけたいのは**まだ小さいゲーム**のほうで、そちらは30位に入らない。
    実際『Feign』は29日間・のべ7チャンネルが配信していたのに、
    一度もランキングに入っていない（2026-09-25、検索を作って気づいた）。

    元になる日別ファイルは30日で消える（YouTubeの規約）。
    **今日ぶんを今日のうちに残しておかないと、あとから作れない。**
    残すのは「どのゲームが何件あったか」という、こちらが数えた集計値だけ。
    配信タイトルもチャンネル名も入れない。
    """
    return {r["game"]: [r["videos"], r["channels"]] for r in rows
            if r.get("channels", 0) >= GAME_DAYS_MIN}


def search_index():
    """site/search.json を書く。

    元にするのは記録ページ（site/d/*/index.html）そのもの。
    その日作り直したぶんだけを見ると、作り直しが走らなかった日が抜ける。
    ページは全期間ぶん残っているので、そちらから読むほうが確実。
    """
    gdays = read_json(DATA / "game_days.json", {}) or {}
    dd = sorted(d.name for d in (SITE / "d").iterdir()
                if d.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name)) \
        if (SITE / "d").is_dir() else []
    at = {d: i for i, d in enumerate(dd)}
    rows, day_streams = {}, {}
    for day in dd:
        f = SITE / "d" / day / "index.html"
        try:
            h = f.read_text(encoding="utf-8")
            i = h.index("const DATA = ") + len("const DATA = ")
            obj, _ = json.JSONDecoder().raw_decode(h[i:])
        except (ValueError, OSError):
            continue
        rank = {r["game"] for r in obj.get("ranking", [])}
        # ★その日の順位も控える（2026-10-31）。ゲーム別ページに
        #   「最高順位は◯月◯日の◯位」と出すため。**全期間の記録を
        #   持っているこのサイトにしか出せない数字**で、1枚ずつ中身が違う。
        best_rank = {r["game"]: i for i, r in enumerate(obj.get("ranking", []), 1)}
        # ゲーム別ページの「最近の配信」用。30日を過ぎた記録ページからは
        # 配信タイトルが外してあるので、ここに入るのは30日以内のものだけ
        for r in obj.get("ranking", []):
            for st in (r.get("streams") or [])[:3]:
                if st.get("t"):
                    day_streams.setdefault(r["game"], []).append(
                        {"t": st["t"], "c": st.get("c", ""),
                         "u": st.get("u", ""), "th": st.get("th", ""),
                         "d": day})
        # その日の全ゲーム（記録があればそちら、無ければ上位30件だけ）
        src = gdays.get(day) or {r["game"]: [r.get("videos", 0), r.get("channels", 0)]
                                 for r in obj.get("ranking", [])}
        for name, (v, c) in src.items():
            g = rows.setdefault(name, {"n": name, "d": [], "v": [], "c": [], "r": []})
            g["d"].append(at[day])
            g["v"].append(v)
            g["c"].append(c)
            if name in rank:
                g["r"].append(at[day])          # ランキングに入った日
                pos = best_rank.get(name)
                if pos and (not g.get("bk") or pos < g["bk"][0]):
                    g["bk"] = [pos, at[day]]    # 最高順位と、その日

    # コラムで取り上げた日。コラムはこちらが書いたものなので、全期間残っている。
    cd = DATA / "columns"
    for f in sorted(cd.glob("*.json")) if cd.is_dir() else []:
        day = f.stem
        if day not in at:
            continue
        c = read_json(f, None) or {}
        if c.get("game"):
            g = rows.setdefault(c["game"], {"n": c["game"], "d": [], "v": [], "c": []})
            g.setdefault("col", []).append({"i": at[day],
                                            "h": str(c.get("headline", ""))})

    # 検索用のキー。手で登録した別名とIGDBの別名を、詰めた形で並べる。
    # 「マイクラ」と打って Minecraft に当たるのは、ここに入れているから。
    al = read_json(DATA / "aliases.json", {}) or {}
    cat = {}
    try:
        for x in M.catalogue():
            cat[x["name"]] = [x.get("jp")] + list(x.get("alias") or [])
    except Exception as err:
        log(f"IGDBの別名を検索キーに入れられませんでした: {err}")
    for name, g in rows.items():
        keys = {M.compact(name)}
        for nm in list(al.get(name) or []) + [x for x in cat.get(name) or [] if x]:
            k = M.compact(str(nm))
            if k:
                keys.add(k)
        g["k"] = " ".join(sorted(keys))
        g["col"] = sorted(g.get("col", []), key=lambda x: x["i"])

    out = {"days": dd,
           "g": sorted(rows.values(), key=lambda x: (-len(x["d"]), x["n"]))}
    write_json(SITE / "search.json", out)
    size = (SITE / "search.json").stat().st_size
    log(f"ゲームの索引を書き出しました: {len(out['g'])} 種 / "
        f"{len(dd)} 日分 / {size // 1024} KB")
    # ゲーム別ページも同じ材料で作る。ここで返しておけば、記録ページを
    # もう一度全部読み直さずに済む
    return dd, out["g"], day_streams


# ---------------------------------------------------------------- ゲーム別ページ
# なぜ作るか（2026-10-01 たろちんさんと数字を見て決めた）
#
# Search Console では **インデックス登録済み10ページ・未登録26ページ**。
# 日別の記録ページはほとんど登録されていない。Cloudflareのアクセス記録でも、
# 見られているのはトップ（77件中73件）だけで、/d/ はほぼ0だった。
#
# 日別ページは中身が似ていて、毎日1枚ずつ増える。これを増やしても
# 検索から人は来ない。**来ている9件/日のGoogle流入は、ゲーム名で
# 探している人のはず**で、その受け皿がサイトに1枚も無い。
#
# ゲーム1本につき1ページなら、ページごとに中身が本当に違う。
# 317種のうち3日以上出たのが186種あり、そこが受け皿になる。
GAME_PAGE_MIN = 3      # 何日以上出たゲームにページを作るか
GAME_PAGE_DAYS = 21    # 表に出す直近の日数
GAME_PAGE_STREAMS = 8  # 「最近の配信」に並べる本数

# ★のべ何本以上のゲームにページを作るか（2026-10-31 たろちんさんと決めた）
#
# なぜ足したか
# ------------
# 2026-10-05にAdSenseが「有用性の低いコンテンツ」で不承認になった。
# そのとき測った数字は「232ページ中184枚（79%）が /g/ のゲームページで、
# その中に人が書いた文が1文字も無い」。10-31に測り直したら
# **404ページ中317枚（79%）で、比率は1%も動かず、枚数だけ増えていた。**
#
# 中身も薄かった。追いかけている478本のうち
#   のべ10本未満 … 258本（53%）
#   出た日が3日以下 … 241本
# 「のべ8本のゲームの、3行しかない表のページ」は、
# **読者にとっても価値が無い。** 文字を足すのではなく、作るのをやめる。
#
#   のべ20本以上 → 162枚 残る
#   のべ30本以上 → 136枚 残る  ← これにした
#
# 30本で切ると、**人が書いた文のあるページ（コラム74＋日別69＋説明4＝147枚）が
# はじめて自動ページを上回る。**
#
# ★**消えたページは、日が経って30本を超えれば自動で戻る。**
#   URLは `data/game_slugs.json` に残してあり、**一度決めた住所は変えない**ので、
#   同じURLで戻る。新しいゲームも、30本たまった日から自動で作られる。
#
# ★数は `data/site_config.json` の `game_page_min_videos` で変えられる
#   （コードを触らずに調整できるようにした）。0 にすると本数の線は無くなる。
GAME_PAGE_MIN_VIDEOS = 30


def page_worthy(g, min_videos=None):
    """このゲームにページを作ってよいか。日数と、のべ本数の両方で見る。"""
    mv = GAME_PAGE_MIN_VIDEOS if min_videos is None else min_videos
    return len(g.get("d") or []) >= GAME_PAGE_MIN and sum(g.get("v") or []) >= mv


def game_slug(name, slugs):
    """ゲーム名 → URLの一部。**一度決めたら変えない。**

    表示名はあとから変わることがある（辞書を畳んだときなど）。そのたびに
    URLが変わると、検索に載ったページが消えて404になる。だから決めた
    組み合わせを data/game_slugs.json に残して、次からはそれを使う。
    """
    if name in slugs:
        return slugs[name]
    t = unicodedata.normalize("NFKC", str(name)).lower()
    t = re.sub(r"[^0-9a-z\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff]+", "-", t)
    t = t.strip("-")[:60] or "game"
    used = set(slugs.values())
    base, i = t, 2
    while t in used:
        t, i = f"{base}-{i}", i + 1
    slugs[name] = t
    return t


# ------------------------------------------------- パンくずと構造化データ
# なぜ要るか（2026-10-09 たろちんさん）
#
# いままで `application/ld+json` が1件も無かった。構造化データは
# **検索結果での見え方**と、**AIがページを読むときの手がかり**になる。
#
# **書いていないことは書かない。** とくに：
#  ・`SearchAction`（サイト内検索）は足していない。/search/ は
#    ページを開いてから絞り込む作りで、`?q=` のURLを持っていない。
#    持っていないものを「ここで検索できます」と宣言すると嘘になる
#  ・ゲーム別ページは `BreadcrumbList` だけ。あれは集計値のページで、
#    `Article` でも `Product` でもない。無理に当てはめない
#  ・記事（`Article`）を出すのは**人が書いた文章があるページだけ**
#    （毎日のコラム、週・月のまとめ）
CRUMB_ROOT = "ハヤリゲー"


def crumb_parts(path, data):
    """(表示名, そのページからの相対URL) の並び。最後の1つが現在地。"""
    sub = str(data.get("subtitle") or "")
    if path == "index.html":
        return []
    if path.startswith("d/"):
        day = path.split("/")[1]
        return [("これまでの記録", "archive/"), (day, "")]
    if path.startswith("g/") and path != "g/index.html":
        return [("ゲーム別", "g/"), (sub or path.split("/")[1], "")]
    if path == "g/index.html":
        return [("ゲーム別", "")]
    if path.startswith(("w/", "m/")):
        return [("週・月のまとめ", "matome/"), (sub or "まとめ", "")]
    fixed = {"about/index.html": "このサイトについて",
             "privacy/index.html": "お問い合わせ・プライバシー",
             "terms/index.html": "利用規約",
             "search/index.html": "ゲームを探す",
             "archive/index.html": "これまでの記録",
             "matome/index.html": "週・月のまとめ"}
    if path in fixed:
        return [(fixed[path], "")]
    return [(sub, "")] if sub else []


def crumb_html(path, data, home):
    """見えるパンくず。最後の1つはリンクにしない（現在地なので）。"""
    parts = crumb_parts(path, data)
    if not parts:
        return ""
    out = [f'<p class="crumb"><a href="{home}">{CRUMB_ROOT}</a>']
    for i, (label, rel) in enumerate(parts):
        out.append("<span>›</span>")
        if i == len(parts) - 1 or not rel:
            out.append(e(label))
        else:
            out.append(f'<a href="{home}{rel}">{e(label)}</a>')
    out.append("</p>")
    return "".join(out)


def jsonld_html(path, data, site_url):
    """<head> に入れる構造化データ。site_url が無いときは何も出さない
    （絶対URLで書けないものは、書かないほうがよい）。"""
    if not site_url:
        return ""
    u = site_url.rstrip("/")
    blocks = []

    # パンくず。どのページにも出す
    parts = crumb_parts(path, data)
    if parts:
        items, acc = [{"@type": "ListItem", "position": 1,
                       "name": CRUMB_ROOT, "item": u + "/"}], ""
        for i, (label, rel) in enumerate(parts, start=2):
            here = (path.replace("index.html", "")
                    if i == len(parts) + 1 else (rel or ""))
            items.append({"@type": "ListItem", "position": i, "name": str(label),
                          "item": f"{u}/{here}"})
        blocks.append({"@context": "https://schema.org",
                       "@type": "BreadcrumbList", "itemListElement": items})

    # トップだけ、サイトそのものの情報
    if path == "index.html":
        cfg = read_json(DATA / "site_config.json", {}) or {}
        same = []
        xh = str(cfg.get("x_handle") or "").strip().lstrip("@")
        bs = str(cfg.get("bluesky_handle") or "").strip().lstrip("@")
        if xh:
            same.append(f"https://x.com/{xh}")
        if bs:
            same.append(f"https://bsky.app/profile/{bs}")
        blocks.append({"@context": "https://schema.org", "@type": "WebSite",
                       "name": "ハヤリゲー", "url": u + "/",
                       "inLanguage": "ja",
                       "description": "VTuber・ゲーム実況者のYouTube配信を"
                                      "毎日数えて、いま配信されているゲームを"
                                      "ランキングにするサイト。",
                       **({"sameAs": same} if same else {})})

    # 人が書いた文章があるページだけ、記事として出す
    col = data.get("column") or {}
    day = str(col.get("date") or data.get("date") or "")
    if path.startswith("d/") and col.get("headline") and len(day) >= 10:
        blocks.append({
            "@context": "https://schema.org", "@type": "Article",
            "headline": str(col["headline"])[:110],
            "datePublished": day, "dateModified": day,
            "inLanguage": "ja",
            "mainEntityOfPage": f"{u}/d/{day}/",
            "author": {"@type": "Organization", "name": "ハヤリゲー",
                       "url": u + "/"},
            "publisher": {"@type": "Organization", "name": "ハヤリゲー",
                          "url": u + "/"},
            **({"about": {"@type": "VideoGame", "name": str(col["game"])}}
               if col.get("game") else {})})
    # まとめのページ。題は meta_og に入っている（page_html が d から
    # 外す前の data を見ているので読める）
    if path.startswith(("w/", "m/")):
        mt = str(data.get("meta_og") or "").strip()
        key = path.split("/")[1] if "/" in path else ""
        pub = key if len(key) == 10 else (key + "-01" if len(key) == 7 else "")
        if mt:
            blocks.append({
                "@context": "https://schema.org", "@type": "Article",
                "headline": mt[:110], "inLanguage": "ja",
                "mainEntityOfPage": u + "/" + path.replace("index.html", ""),
                **({"datePublished": pub, "dateModified": pub} if pub else {}),
                "author": {"@type": "Organization", "name": "ハヤリゲー",
                           "url": u + "/"},
                "publisher": {"@type": "Organization", "name": "ハヤリゲー",
                              "url": u + "/"}})
    if not blocks:
        return ""
    body = json.dumps(blocks[0] if len(blocks) == 1 else blocks,
                      ensure_ascii=False)
    body = body.replace("</", "<\\/")
    return f'<script type="application/ld+json">{body}</script>'


def related_games(g, allg, slugs, n=6):
    """そのゲームと「同じ日に出ていた」ゲーム。手元の記録だけで作れる。

    なぜ要るか（2026-10-09 たろちんさん）: ゲーム別ページが217枚あるのに、
    **ページ同士がつながっていなかった。** 読者も、検索エンジンも、
    1枚ずつ入って1枚ずつ出ていくしかない。

    数え方は**重なりの割合**（Jaccard）。同じ日数で割る。
      重なった日数 ÷（Aの日数 ＋ Bの日数 − 重なった日数）

    単純に「同じ日に出た回数」で並べると、毎日出ているApexとマイクラが
    どのページでも1位になる。割合にすると、**同じ時期に現れて同じ時期に
    消えたゲーム**が上に来る。新作の週に一緒に出たもの、同じ企画で
    並んで遊ばれたものが拾える。
    """
    mine = set(g["d"])
    if len(mine) < 2:
        return []
    out = []
    for o in allg:
        if o["n"] == g["n"] or o["n"] not in slugs:
            continue
        od = set(o["d"])
        co = len(mine & od)
        if co < 2:
            continue
        j = co / (len(mine) + len(od) - co)
        out.append((j, co, o["n"], slugs[o["n"]]))
    out.sort(reverse=True)
    return out[:n]


def day_chart(days, cs, w=680, h=120):
    """1日ごとの配信チャンネル数を、1枚の折れ線にする。**全期間ぶん。**

    サーバー側で作るインラインSVG。JavaScriptは使わない。
    色はサイトの `--accent` をそのまま使う。**ダークはサイト側で
    別の色に差し替えてあるので、ここで反転させる必要がない。**

    決め方（dataviz の手順に沿って）:
      ・やることは「時間に沿った変化」なので折れ線。系列は1つだけなので
        凡例は出さない（見出しが系列の名前を兼ねる）
      ・直接の数字は**いちばん多い日といちばん新しい日だけ**に置く。
        全点に数字を振ると線が読めなくなる
      ・軸と目盛りは引っ込める。主役は線の形
      ・表の代わりは要らない。**このページには日ごとの表が下にある**
      ・マウスを乗せた時の表示は `<title>` で出す（JS無しで効く）
    """
    n = len(cs)
    if n < 2:
        return ""
    pad_l, pad_r, pad_t, pad_b = 6, 44, 16, 18
    iw, ih = w - pad_l - pad_r, h - pad_t - pad_b
    top = max(cs) or 1
    xs = [pad_l + (iw * i / (n - 1)) for i in range(n)]
    ys = [pad_t + ih - (ih * c / top) for c in cs]
    line = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}"
                    for i, (x, y) in enumerate(zip(xs, ys)))
    area = (line + f" L{xs[-1]:.1f},{pad_t + ih:.1f} "
            f"L{xs[0]:.1f},{pad_t + ih:.1f} Z")
    best = max(range(n), key=lambda i: cs[i])
    out = [f'<svg class="gchart" viewBox="0 0 {w} {h}" role="img" '
           f'aria-label="1日ごとの配信チャンネル数の推移。'
           f'いちばん多かったのは{days[best]}の{cs[best]}チャンネル">',
           '<defs><linearGradient id="gcg" x1="0" y1="0" x2="0" y2="1">'
           '<stop offset="0" stop-color="var(--accent)" stop-opacity=".22"/>'
           '<stop offset="1" stop-color="var(--accent)" stop-opacity="0"/>'
           '</linearGradient></defs>',
           f'<line x1="{pad_l}" y1="{pad_t + ih:.1f}" x2="{pad_l + iw}" '
           f'y2="{pad_t + ih:.1f}" stroke="var(--line)" stroke-width="1"/>',
           f'<path d="{area}" fill="url(#gcg)"/>',
           f'<path d="{line}" fill="none" stroke="var(--accent)" '
           f'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>']
    # マウスを乗せたときの表示。見えない広い帯にして、点より当てやすくする
    step = iw / (n - 1)
    for i, (x, y) in enumerate(zip(xs, ys)):
        out.append(f'<rect x="{max(pad_l, x - step / 2):.1f}" y="{pad_t}" '
                   f'width="{step:.1f}" height="{ih:.1f}" fill="transparent">'
                   f'<title>{days[i]}　{cs[i]}チャンネル</title></rect>')
    # 数字を置くのは2点だけ
    for i, anchor in ((best, "middle"), (n - 1, "end")):
        out.append(f'<circle cx="{xs[i]:.1f}" cy="{ys[i]:.1f}" r="3.4" '
                   f'fill="var(--accent)" stroke="var(--card)" stroke-width="2"/>')
    out.append(f'<text x="{xs[best]:.1f}" y="{max(11.0, ys[best] - 8):.1f}" '
               f'text-anchor="middle" font-size="11" font-weight="700" '
               f'fill="var(--ink-2)">{cs[best]}ch</text>')
    out.append(f'<text x="{pad_l + iw + 6:.1f}" y="{ys[-1] + 4:.1f}" '
               f'font-size="11" font-weight="700" fill="var(--ink-2)">'
               f'{cs[-1]}ch</text>')
    out.append(f'<text x="{pad_l}" y="{h - 4}" font-size="10.5" '
               f'fill="var(--ink-3)">{days[0]}</text>')
    out.append(f'<text x="{pad_l + iw:.1f}" y="{h - 4}" text-anchor="end" '
               f'font-size="10.5" fill="var(--ink-3)">{days[-1]}</text>')
    out.append("</svg>")
    return "".join(out)


def game_page_html(name, g, dd, streams, home, plat=None, cfg=None,
                   related=()):
    """ゲーム1本ぶんのページ。

    **出すのは、こちらが数えた集計値が主。** 配信タイトルとチャンネル名は
    YouTubeから借りた文字なので、30日以内のものしか出さない。元にしている
    記録ページ自体が30日で文字を外されるので、ここも自動でそうなる。
    """
    idx = g["d"]
    days = [dd[i] for i in idx]
    vs, cs = g["v"], g["c"]
    first, last = days[0], days[-1]
    fj = f"{int(first[5:7])}月{int(first[8:10])}日"
    lj = f"{int(last[5:7])}月{int(last[8:10])}日"
    best = max(range(len(idx)), key=lambda i: cs[i])
    ranked = len(g.get("r") or [])

    cfg = cfg or {}
    out = []

    # ---- 見た目の手がかり（2026-10-09 たろちんさん）
    # サムネイルは**配信から借りた画像**なので、30日を過ぎると
    # 配信一覧と一緒に外れる。古いゲームのページでは絵が無くなる。
    # だから**グラフのほうを本体**にしてある。あちらはこちらが数えた
    # 数字なので、何年たっても残る。
    th = next((st.get("th") for st in streams if st.get("th")), "")
    chart = day_chart(days, cs)
    if th or chart:
        out.append('<div class="ghero">')
        if th:
            out.append(f'<figure><img src="{e(th)}" alt="" loading="lazy">'
                       f'<figcaption>YouTube ／ '
                       f'{e(next((st.get("c", "") for st in streams if st.get("th")), ""))}'
                       f'</figcaption></figure>')
        if chart:
            # ★ グラフのすぐ横に「独自集計」と出す（2026-10-14）。
            # YouTubeの審査（III.E.4h）で、この折れ線が
            # 「独自に計算した指標」として指摘された。ポリシーは併記を
            # 認めているが、**明確かつ目立つ形での明示**を求めている。
            # フッターの一文だけでは足りない。ここから外さないこと。
            out.append(f'<div class="gchart-wrap">'
                       f'<div class="gchart-t">1日ごとの配信チャンネル数'
                       f'<b class="own">当サイト独自集計</b></div>'
                       f'{chart}'
                       f'<p class="gchart-n">この折れ線は、当サイトが公開中の'
                       f'配信タイトルを読んで数えた独自の集計です。'
                       f'<b>YouTubeが提供する数値・指標ではありません。</b></p>'
                       f'</div>')
        out.append("</div>")

    # ---- 店へのリンク
    st_url, az_url = store_links(name, plat, cfg, force_amazon=True)
    if st_url or az_url:
        b = ['<p class="gbuy">']
        if st_url:
            b.append(f'<a class="st" href="{e(st_url)}" target="_blank" '
                     f'rel="noopener sponsored">Steamで探す</a>')
        if az_url:
            b.append(f'<a class="az" href="{e(az_url)}" target="_blank" '
                     f'rel="noopener sponsored nofollow">Amazonで探す</a>')
        b.append('<span class="gbuy-n">店の検索結果に飛びます。'
                 '商品ページではありません</span></p>')
        out.append("".join(b))

    out += [f"<h2>『{e(name)}』はどれだけ配信されているか</h2>",
            f'<p class="lead">当サイトの集計では、{fj}から{lj}までの間に'
           f"<b>{len(days)}日</b>、『{e(name)}』の配信が見つかりました。"
           f"のべ<b>{sum(vs):,}本</b>・のべ<b>{sum(cs):,}チャンネル</b>です。"
           f"いちばん多かったのは{int(days[best][5:7])}月{int(days[best][8:10])}日で、"
           f"{cs[best]}チャンネルが配信していました。</p>"]
    if ranked:
        bk = g.get("bk")
        extra = ""
        if bk:
            bd = dd[bk[1]]
            extra = (f"最高順位は{int(bd[5:7])}月{int(bd[8:10])}日の"
                     f"<b>{bk[0]}位</b>です。")
        out.append(f"<p>このうち<b>{ranked}日</b>は、その日のランキング"
                   f"（上位30件）に入っています。{extra}</p>")

    # コラムで取り上げた日。こちらが書いた文章なので、全期間残っている
    cols = g.get("col") or []
    if cols:
        # ★2026-12-31: 日付と見出しだけでなく、コラムの本文も載せる（人の文が主役のページにする）
        out.append("<h2>コラムで取り上げた日</h2>")
        for c in cols[-8:][::-1]:
            d = dd[c["i"]]
            cj = read_json(DATA / "columns" / f"{d}.json", {}) or {}
            out.append(f'<h3><a href="{home}d/{d}/">{d}</a>　{e(c["h"])}</h3>')
            for para in str(cj.get("body") or "").split("\n"):
                if para.strip():
                    out.append(f"<p>{e(para.strip())}</p>")

    # ★「次に流行るかもしれないゲーム」で紹介した日（2026-12-23）。コラムとは別に出す
    nx = [p for p in next_picks_all() if p["game"] == name]
    if nx:
        out.append(f"<h2>「{NEXT_TITLE}」で紹介した日</h2><ul>")
        for p in nx:
            d = p["date"]
            txt = f"　{e(p['text'])}" if p.get("text") else ""
            out.append(f'<li><a href="{home}d/{d}/">{d}</a>{txt}</li>')
        out.append(f'</ul><p><a href="{home}next/">{NEXT_MORE}</a></p>')

    # 日ごとの数。多い日が一目で分かるように棒を添える
    out.append(f"<h2>日ごとの配信数（直近{GAME_PAGE_DAYS}日）</h2>")
    tail = list(zip(days, vs, cs))[-GAME_PAGE_DAYS:]
    top = max((c for _, _, c in tail), default=1) or 1
    out.append('<table><tr><th>日</th><th>配信</th><th>チャンネル</th>'
               '<th style="width:38%">　</th></tr>')
    for d, v, c in tail[::-1]:
        w = max(4, round(c / top * 100))
        out.append(f'<tr><td><a href="{home}d/{d}/">{d}</a></td>'
                   f"<td>{v}本</td><td>{c}ch</td>"
                   f'<td><span style="display:block;height:8px;border-radius:4px;'
                   f'background:var(--accent);width:{w}%"></span></td></tr>')
    out.append("</table>")

    if streams:
        out.append("<h2>最近の配信</h2>"
                   "<p>直近30日ぶんだけを出しています。"
                   "それより前の配信タイトルは残していません。</p><ul>")
        for st in streams[:GAME_PAGE_STREAMS]:
            u = e(st.get("u", ""))
            out.append(f'<li><a href="{u}" rel="nofollow">{e(st.get("t", ""))}</a>'
                       f'　<span class="muted">{e(st.get("c", ""))}</span></li>')
        out.append("</ul>")

    if related:
        out.append("<h2>同じ日に、一緒に配信されていたゲーム</h2>"
                   "<p>このゲームが出ていた日に、どれだけ重なって出ていたかの順です。"
                   "毎日出ている定番より、<b>同じ時期に現れて同じ時期に消えたもの</b>が"
                   "上に来ます。</p><ul class=\"grel\">")
        for j, co, rn, rs in related:
            out.append(f'<li><a href="{home}g/{quote(rs)}/">{e(rn)}</a>'
                       f'<span class="muted">同じ日に{co}日</span></li>')
        out.append("</ul>")

    out.append(f'<p class="lead"><a href="{home}search/">ほかのゲームを探す</a>　'
               f'<a href="{home}g/">ゲーム別のページ一覧</a>　'
               f'<a href="{home}">今日のランキングへ</a></p>')
    return "".join(out)


def day_neighbors(day):
    """その日の前後の記録ページの日付。無ければ空。

    なぜ要るか（2026-10-09 たろちんさん）: 10月5日のページから
    10月4日へ行く道が無かった。アーカイブに戻るしかない。
    **読者だけでなくGoogleも同じで、45枚の記録ページが
    アーカイブ1枚からしか辿れていなかった。** 前後がつながれば、
    どの1枚からでも全部に行き着く。

    ※ `<link rel="prev">` は足していない。Googleは2019年に
      インデックス用の手がかりとして使うのをやめたと公表しているので、
      **本文の中の普通のリンクのほうが確実。**
    """
    d = SITE / "d"
    ds = sorted(x.name for x in d.iterdir()
                if x.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", x.name)) \
        if d.is_dir() else []
    if day not in ds:
        ds = sorted(set(ds) | {day})
    i = ds.index(day)
    return {"prev": ds[i - 1] if i > 0 else "",
            "next": ds[i + 1] if i + 1 < len(ds) else ""}


def page_404(site_url):
    """見つからなかったときのページ。**型紙は使わない。**

    404は「存在しないどのURLでも」出る。型紙のナビやフッターは
    `__HOME__` を現在地からの相対で書いているので、
    /g/消えたゲーム/ のような深い住所で出ると、リンクが全部ずれる。
    だからここだけは1枚で完結させて、リンクは `/` から書く。

    なぜ要るか（2026-10-09）: いままで wrangler.jsonc に指定が無く、
    存在しないURLは素のエラーだった。ゲーム名を変えたときに
    古いURLへ来た人が、行き止まりに落ちる。
    """
    u = (site_url or "").rstrip("/")
    return f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>ページが見つかりません ｜ ハヤリゲー</title>
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<style>
:root{{--ground:#F3F5F4;--card:#FFF;--line:#DBE4E2;--ink:#111B1D;--ink-3:#6F8688;
 --accent:#0B6B70}}
@media (prefers-color-scheme:dark){{:root{{--ground:#0E1718;--card:#152122;
 --line:#24383A;--ink:#EAF2F1;--ink-3:#8FA7A8;--accent:#4FB3B8}}}}
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;
 background:var(--ground);color:var(--ink);
 font-family:"Zen Kaku Gothic New","Hiragino Kaku Gothic ProN",system-ui,sans-serif}}
.box{{background:var(--card);border:1px solid var(--line);border-radius:12px;
 padding:28px 24px;max-width:560px;width:100%}}
h1{{font-size:19px;margin:0 0 10px}}
p{{font-size:14px;line-height:1.85;color:var(--ink-3);margin:0 0 18px}}
a{{color:var(--accent);font-weight:700;text-decoration:none;margin-right:14px;
 font-size:13.5px;display:inline-block;margin-bottom:6px}}
a:hover{{text-decoration:underline}}
</style></head><body><div class="box">
<h1>ページが見つかりませんでした</h1>
<p>住所が変わったか、もう無いページです。<br>
ゲーム別のページは、名前の書き方を直したときに住所が変わることがあります。
下から探し直してください。</p>
<a href="/">今日のランキング</a>
<a href="/search/">ゲームを探す</a>
<a href="/g/">ゲーム別のページ一覧</a>
<a href="/archive/">これまでの記録</a>
<a href="/matome/">週・月のまとめ</a>
</div></body></html>
"""


# ---------------------------------------------------------------- RSS
# なぜ作るか（2026-10-01）
#
# X・Blueskyは「流れていく」場所で、その時間に見ていない人には届かない。
# RSSは**読み手の側が取りに来る**ので、一度登録されればずっと届く。
# ニュースをまとめて配る側（個人のまとめ、自動投稿のbot）にとっても、
# RSSがあるかどうかで扱いやすさがまったく違う。作るのは一度きりで、
# あとは毎日の更新に乗る。
#
# 中身は**読みものだけ**にする。毎日のコラムと、週・月のまとめ。
# ランキングは1日2回変わるので、入れると購読者の画面が埋まる。
#
# 配信タイトル・チャンネル名の一覧は入れない。あれはYouTubeから借りた文字で
# 30日で消すものなので、配って歩く形にはしない（コラムの本文中の引用は、
# こちらが書いた記事の一部なのでそのまま）。
RSS_MAX = 40

# 曜日と月の名前は英語で書く決まり（RFC 822）。strftime の %a / %b は
# 動かす場所の言語設定で変わるので、取り違えないよう自分で持つ。
_WD = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MO = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _rfc822(day, hour=7):
    d = datetime.strptime(day, "%Y-%m-%d")
    return (f"{_WD[d.weekday()]}, {d.day:02d} {_MO[d.month - 1]} {d.year} "
            f"{hour:02d}:00:00 +0900")


def rss_xml(site_url, specials):
    """site/feed.xml を作る。新しい順にコラムとまとめを並べる。"""
    items = []
    have = {d.name for d in (SITE / "d").iterdir() if d.is_dir()}         if (SITE / "d").is_dir() else set()
    cd = DATA / "columns"
    for f in sorted(cd.glob("*.json"), reverse=True) if cd.is_dir() else []:
        day = f.stem
        if day not in have or len(items) >= RSS_MAX:
            continue
        c = read_json(f, None) or {}
        game, head = str(c.get("game", "")).strip(), str(c.get("headline", "")).strip()
        if not game or not head:
            continue
        body = str(c.get("body", "")).strip()
        notes = [str(x).strip() for x in (c.get("notes") or []) if str(x).strip()]
        if notes:
            body += "\n\n【今日の見どころ】\n" + "\n".join("・" + n for n in notes)
        items.append({"t": f"『{game}』{head}", "u": f"{site_url}/d/{day}/",
                      "d": _rfc822(day), "b": body, "k": day})
    for x in specials:
        c = x.get("col") or {}
        body = plain(c.get("lead", "")).strip()
        for sec in (c.get("sections") or [])[:1]:
            if isinstance(sec, dict) and sec.get("body"):
                body = (body + "\n\n" + plain(sec["body"])).strip()
        day = (x["key"] if x["kind"] == "weekly"
               else special_period_end(x).strftime("%Y-%m-%d") if x["kind"] == "yearly"
               else x["key"] + "-01")
        items.append({"t": f"【{x['label']}】{x['title']}",
                      "u": f"{site_url}/{x['slug']}/{x['key']}/",
                      "d": _rfc822(day, 9), "b": body, "k": day})
    items.sort(key=lambda i: i["k"], reverse=True)
    items = items[:RSS_MAX]

    body = "".join(
        "<item>"
        f"<title>{e(i['t'])}</title>"
        f"<link>{e(i['u'])}</link>"
        f"<guid isPermaLink=\"true\">{e(i['u'])}</guid>"
        f"<pubDate>{i['d']}</pubDate>"
        f"<description>{e(i['b'])}</description>"
        "</item>" for i in items)
    now = datetime.now(JST)
    built = (f"{_WD[now.weekday()]}, {now.day:02d} {_MO[now.month - 1]} {now.year} "
             f"{now.hour:02d}:{now.minute:02d}:00 +0900")
    (SITE / "feed.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
        "<title>ハヤリゲー</title>"
        f"<link>{site_url}/</link>"
        '<description>VTuber・ゲーム実況者がいま配信しているゲームのランキングと、'
        '毎日のコラム。</description>'
        "<language>ja</language>"
        f"<lastBuildDate>{built}</lastBuildDate>"
        f'<atom:link href="{site_url}/feed.xml" rel="self" '
        'type="application/rss+xml"/>'
        + body + "</channel></rss>", encoding="utf-8")
    log(f"RSSを書き出しました: {len(items)} 件（site/feed.xml）")


def games_index_html(items, home):
    """ゲーム別ページの一覧。ここが無いと、作ったページへの入口が
    サイトマップしか無くなる。"""
    out = ["<h2>ゲーム別のページ</h2>",
           f'<p class="lead">当サイトの集計に{GAME_PAGE_MIN}日以上出て、'
           f"のべ{GAME_PAGE_MIN_VIDEOS}本以上の配信が見つかったゲームを、"
           f"出た日数の多い順に並べています（{len(items)}種）。</p><ul>"]
    for name, slug, n in items:
        out.append(f'<li><a href="{home}g/{slug}/">{e(name)}</a>'
                   f'　<span class="muted">{n}日</span></li>')
    out.append("</ul>")
    return "".join(out)





def search_html(home):
    """ゲームを探すページ。索引を読み込んで、手元で絞り込む。"""
    return """
<h2>ゲームを探す</h2>
<p class="lead">ゲーム名を入れると、そのゲームが<b>いつランキングに入っていたか</b>、
<b>コラムで取り上げた日があるか</b>が出ます。略称でも探せます（「マイクラ」など）。</p>
<div class="sbox">
  <input id="q" type="search" placeholder="ゲーム名を入力（例: マイクラ、スト6、ゴエモン）"
         autocomplete="off" autocapitalize="off" spellcheck="false">
</div>
<p id="shint" class="shint">読み込んでいます…</p>
<p class="slegend"><span class="sday">日付</span>数えた日
  <span class="sday rk">日付</span>ランキング入り
  <span class="sday col">日付</span>コラムで取り上げた日</p>
<div id="sres" class="sres"></div>
<script>
(function(){
  var HOME = "__H__";
  // match.py の compact() と同じ詰め方。全角半角をそろえ、記号と長音を落とす。
  var STRIP = /[\s・:：\-–—ー_'’‘"“”,、.。!！?？~〜/／|｜&＆#＃*＊+＋%％@＠^…♪♡★☆→←※=＝]/g;
  function cp(s){ return String(s||'').normalize('NFKC').toLowerCase().replace(STRIP,''); }
  function esc(s){ return String(s==null?'':s).replace(/[&<>"]/g,
    function(c){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }
  var IX = null, q = document.getElementById('q'),
      hint = document.getElementById('shint'), res = document.getElementById('sres');
  fetch(HOME + 'search.json').then(function(r){ return r.json(); }).then(function(j){
    IX = j;
    hint.textContent = j.g.length.toLocaleString() + '種のゲーム、'
      + j.days.length + '日分の記録から探します。';
    if (q.value) run();
    var h = decodeURIComponent((location.hash||'').replace(/^#/,''));
    if (h){ q.value = h; run(); }
  }).catch(function(){ hint.textContent = '索引を読み込めませんでした。'; });

  function card(g){
    var dd = g.d.map(function(i){ return IX.days[i]; });
    var last = dd[dd.length-1], first = dd[0];
    var cols = {}; (g.col||[]).forEach(function(c){ cols[IX.days[c.i]] = c.h; });
    var peak = 0, peakDay = '';
    g.c.forEach(function(v, n){ if (v > peak){ peak = v; peakDay = dd[n]; } });
    var rank = {}; (g.r||[]).forEach(function(i){ rank[IX.days[i]] = 1; });
    var chips = g.d.map(function(i, n){
      var d = IX.days[i], isCol = cols[d] != null, isR = rank[d] === 1;
      return '<a class="sday' + (isCol ? ' col' : (isR ? ' rk' : '')) + '"'
        + ' href="' + HOME + 'd/' + d + '/"'
        + ' title="' + esc(d + ' ／ ' + g.v[n] + '件 ' + g.c[n] + 'チャンネル'
            + (isR ? ' ／ ランキング入り' : '')
            + (isCol ? ' ／ コラム: ' + cols[d] : '')) + '">'
        + d.slice(5).replace('-', '/') + '</a>';
    }).join('');
    var colList = (g.col||[]).slice().reverse().map(function(c){
      return '<a class="scol" href="' + HOME + 'd/' + IX.days[c.i] + '/">'
        + '<span class="sd">' + IX.days[c.i] + '</span>' + esc(c.h) + '</a>';
    }).join('');
    return '<article class="scard"><h3>' + esc(g.n) + '</h3>'
      + '<div class="smeta">'
      + '<span><i>' + g.d.length + '</i>日、配信が数えられました</span>'
      + ((g.r||[]).length
          ? '<span>うち<i>' + g.r.length + '</i>日はランキング入り</span>'
          : '<span class="nork">ランキング（上位30）には入っていません</span>')
      + '<span>はじめて <i>' + first + '</i></span>'
      + '<span>直近 <i>' + last + '</i></span>'
      + '<span>最多 <i>' + peakDay + '</i>（' + peak + 'チャンネル）</span>'
      + '</div>'
      + (colList ? '<div class="scols"><b>コラムで取り上げた日</b>' + colList + '</div>' : '')
      + '<div class="sdays">' + chips + '</div></article>';
  }

  function run(){
    if (!IX) return;
    var v = cp(q.value);
    if (!v){ res.innerHTML = ''; return; }
    var hit = IX.g.filter(function(g){ return (g.k||'').indexOf(v) >= 0; });
    // 名前そのものが前から一致するものを上に
    hit.sort(function(a, b){
      var pa = cp(a.n).indexOf(v) === 0 ? 0 : 1, pb = cp(b.n).indexOf(v) === 0 ? 0 : 1;
      return pa - pb || b.d.length - a.d.length;
    });
    res.innerHTML = hit.length
      ? hit.slice(0, 40).map(card).join('')
        + (hit.length > 40 ? '<p class="shint">ほか ' + (hit.length - 40) + '件。'
            + 'もう少し詳しく入れてください。</p>' : '')
      : '<div class="empty">「' + esc(q.value) + '」に当たるゲームは、'
        + '記録の中にありませんでした。<br>'
        + '<span style="font-size:12.5px">'
        + '記録が残っているのは ' + IX.days[0] + ' から。'
        + 'それ以前のことは分かりません。</span></div>';
  }
  var t; q.addEventListener('input', function(){ clearTimeout(t); t = setTimeout(run, 120); });
})();
</script>
""".replace("__H__", home)


def _join_ja_lines(html_s):
    """段落の中の改行を消す（2026-11-27）。日本語は改行が空白として出るので、
    「運営しています。 ランキング」のように文のあいだに半角の隙間が空いていた。
    タグの前後の改行はそのまま残す。"""
    return re.sub(r"(?<=[^>\s])\n[ \t]*(?=[^<\s])", "", html_s)


def about_html(cfg, n_channels):
    """このサイトについて。いちばん上に運営者のことば、その下に数字の出どころと、数えていないもの。"""
    lo = int(cfg.get("min_subscribers") or 0)
    jp = float(cfg.get("min_japanese_ratio", 0.5))
    # ★運営者のことば（2026-11-27 たろちんさんが書いた文）。人が作っているサイトだと分かるように、いちばん上に置く。
    #   文は data/site_config.json の about_title・about_statement（段落のリスト）・about_signature。書いていなければ出さない。
    #   ★この下の段は、ことばと重ならないように 11-27 に整理した（「このサイトは何か」「誰が、どう作っているか」は
    #     ことばのほうに入ったので消し、コラムの作り方の細かいところは「コラムについて」に移した）
    st = [str(x).strip() for x in (cfg.get("about_statement") or []) if str(x).strip()]
    sig = str(cfg.get("about_signature") or "").strip()
    ttl = str(cfg.get("about_title") or "").strip()
    head = ""
    if st:
        head = ('<div class="about-me">' + (f"<h2>{e(ttl)}</h2>" if ttl else "")
                + "".join(f"<p>{e(x)}</p>" for x in st)
                + (f'<p class="about-sig">{e(sig)}</p>' if sig else "") + "</div>")
    return _join_ja_lines(head + f"""
<h2>どこから集めているか</h2>
<dl>
  <dt>対象</dt><dd>日本語で配信しているVTuber・ゲーム実況者のYouTubeチャンネル、現在 {n_channels:,} 件</dd>
  <dt>範囲</dt><dd>直近24時間に公開された配信・動画</dd>
  <dt>更新</dt><dd>1日2回（朝と夕方）</dd>
  <dt>判定</dt><dd>配信タイトルの文字列から、約5万本のゲーム名辞書と照合しています</dd>
</dl>
<p>チャンネルは、登録者数 {lo:,} 人以上・1年以内に投稿がある・ゲームの動画を出している、
という条件で自動的に選んでいます。直近の動画タイトルにひらがな・カタカナが
{jp:.0%} 以上出てくるかどうかも見ていて、これを下回るチャンネルは外しています。
日本語圏の視聴者が見ている配信の流行を出すサイトなので、所属ではなく
実際に使っている言語で判断しています。</p>
<p>ゲーム会社の公式チャンネルや、新キャラのPVなどは数に入れず、なるべく純粋な「ゲーム配信」を数えるようにしています。</p>

<h2>どう数えているか</h2>
<p>順位は、次の3つを合わせた独自のスコアで決めています。</p>
<ul>
  <li><b>配信者数</b> ── そのゲームを配信したチャンネルが何件あったか</li>
  <li><b>再生数</b> ── その合計</li>
  <li><b>配信数</b> ── 配信・動画が何本あったか</li>
</ul>
<p>ひとりがたくさん投稿しただけで上位に来ないよう、<b>何人が配信したか</b>をいちばん重く見ています。
そのうえで、<b>同じ人が同じゲームを1日に何本も出した場合、2本目からは半分として数えています</b>
（再生数も同じで、その人のいちばん伸びた1本を丸ごと、残りを半分として足します）。
毎日おなじ顔ぶれが同じゲームを何本も上げると、その人ひとりで順位が積み上がってしまうためです。
「◯件」として出している数は、この割引をしたあとの数です。</p>
<p><b>「今このゲームがアツい」</b>は、直近数日の平均とくらべて配信が増えたゲームを、<b>倍率の大きい順</b>に6つ出しています。
倍率で並べると、ふだんあまり配信されていない小さなゲームが上に来るのがポイントで、
このサイトの目的である「これから流行るゲーム」を見つけやすくなります。
このサイトでいちばん見てほしい欄なので、ランキングより上に置いています。</p>
<p>発売から60日以内の新作だけに絞ったランキング<a href="../new/">「新作ウォッチ」</a>のページもあります。
新しいゲームを発掘したい方は、こちらもぜひのぞいてみてください。</p>

<h2>この数字は誰が作ったものか</h2>
<p><b>ゲーム名の判定も、件数も、倍率も、すべて当サイトが独自に作った数字です。</b>
YouTubeが提供している数値や分類ではありません。</p>
<ul>
  <li><b>ゲーム名</b> ── 配信のタイトルを当サイトの辞書と照らし合わせて判定しています。
      YouTubeが動画に付けている分類とは別のもので、置き換えるものでもありません</li>
  <li><b>件数・チャンネル数・倍率</b> ── YouTubeのAPIから取れる公開情報を、
      当サイトが数え上げたものです</li>
  <li><b>再生数</b> ── これはYouTubeが返す数字そのものです。取得した時点の値なので、
      いま見ている数と差があることがあります</li>
</ul>
<h2>数えていないもの</h2>
<ul>
  <li><b>Shorts</b>（3分以下の動画）── YouTubeは縦向きで3分以内の動画を
      Shortsとして扱うため、それに合わせています</li>
  <li><b>切り抜き</b>（タイトルやチャンネル名から判定）</li>
  <li><b>同時視聴</b> ── アニメ・映画・発表会を視聴者と一緒に見る配信。
      ゲームを遊んでいる配信ではないので数えません</li>
  <li><b>同じ配信者が同じ日に出した続きもの</b> ── 1本の配信を分割した動画などは1件として数えます。
      別の日に続くシリーズは、その日ごとに数えます</li>
  <li><b>日本語以外で配信しているチャンネル</b> ── 事務所は問いません</li>
  <li><b>ゲーム名を判定できなかった配信</b> ── 推測では埋めません</li>
</ul>
<p>配信タイトルにゲーム名が入っていなくても、大会や企画のハッシュタグ（「【#にじ遊戯王祭2026】対抗戦」など）からゲーム名が分かれば、
そのゲームとして数えることがあります。同じタグを使っているほかの人が、ゲーム名を書いた配信を一定数以上出しているときなど、
確かだと判断できる場合にかぎります。</p>


<h2>コラムについて</h2>
<p>「今日の注目ゲーム」と「今日の見どころ」では、その日に特に注目したいゲームをくわしく紹介しています。
その日の配信のタイトル・Steamのレビュー・Xの反応を読み比べ、公式の発表やゲームメディアで裏を取って書いています。
内容はAIとたろちんの二重チェックを経て公開しています。手作業で更新しているので、ときどき更新をお休みする日もあります。</p>
<p>週に1回の<b>「週まとめ」</b>では、その週にあったゲーム大会や配信イベント、ランキングの動きなどの流れを、
月に1回の<b>「月まとめ」</b>では、その月にトレンドになったゲームのベスト3などを紹介しています。</p>

<h2>間違いを見つけたら</h2>
<p>ゲーム名の判定は自動なので、間違えることがあります。見つけしだい直しています。
おかしなものを見つけたら、<a href="https://x.com/hayarige" target="_blank" rel="noopener">X（@hayarige）</a>のDMか、<a href="../privacy/">お問い合わせ</a>から教えてください。</p>

<h2>運営者・使っているデータ</h2>
<p>ゲーム実況者・ライターのたろちん（<a href="https://x.com/tarochinko" target="_blank" rel="noopener">@tarochinko</a>）が
個人で運営しています。データはYouTube Data API、ゲーム名の辞書はIGDBを使っています。</p>
<p>このサイトはAmazonアソシエイト・プログラムの参加者です。商品ページへのリンクから
購入があった場合、紹介料を受け取ることがあります。ランキングの順位は
配信の数字だけで決めていて、紹介料は関係しません。</p>

<h2>アクセス解析について</h2>
<p>どのページがどれくらい見られているかを知るために、Cloudflare Web Analytics を
使っています。<b>この解析は</b>Cookieを置かず、閲覧者を個人として追いかけません。
このサイトが名前・メールアドレスなどの個人情報を集めることはありません。</p>
{"" if ads_mode(cfg) != ADS_ON else
 '<p>ただし、当サイトは Google AdSense による広告を掲載しており、'
 '<b>広告の配信にはCookieが使われます。</b>くわしくは'
 '<a href="../privacy/">お問い合わせ・プライバシー</a>'
 'のページに書いています。</p>'}
<p>集めた配信のデータ（タイトル・チャンネル名など）は、YouTubeの規約に従って
30日を過ぎたら消しています。古い日の記録ページに配信の一覧が出ないのは
そのためです。</p>
""")


def amazon_tagged(url, tag):
    """Amazonの商品URLにアソシエイトIDを付ける。既に付いていればそのまま。"""
    if not url or not tag or "amazon.co.jp" not in url:
        return url
    return url if "tag=" in url else url + ("&" if "?" in url else "?") + "tag=" + quote_plus(tag)


def store_links(name, plat, cfg, force_amazon=False):
    """そのゲームを「実際に売っている店」へのリンクだけを作る。

    Amazonはランキング表には出さない（既定）。ゲーム名でキーワード検索を
    投げるしかなく、その結果が攻略本・フィギュア・パーカーだらけになる。
    Amazonは商品ページを特定するAPI（PA-API）を持っているが、それは
    「過去30日以内に発送済みの売上がある」ことが利用条件なので、
    アクセスが無い時期は使えない。当てにできる土台ではない。

    読者に間違ったリンクを見せる損のほうが、2%の紹介料より大きい。
    出すのは、人が実際に商品ページを確かめたコラムの中だけにする。
    """
    # plat が None なら「機種が分からない」なので、どちらの店も出す。
    # 空のリスト [] は「PCでもゲーム機でも売っていない」（スマホ専用など）。
    on_pc = plat is None or "pc" in plat
    on_console = plat is None or "console" in plat

    steam = ("https://store.steampowered.com/search/?term=" + quote(name)) if on_pc else None
    amazon = None
    tag = (cfg.get("amazon_tag") or "").strip()
    # force_amazon … ゲーム別ページ用（2026-10-09 たろちんさん）。
    #
    #   > Amazonリンクは毎日のコラムと同様にパッケージ版があると思われる
    #   > ものだけ追加してください。間違ってるものに気付いたら
    #   > あとから僕が指摘するので迷ったらとりあえず入れる運用でよいです
    #
    # ランキング（1日2回入れ替わる30行）では出さないままにしてある。
    # あちらは流し読みされる場所で、間違ったリンクが並ぶと目立つ。
    # ゲーム別ページは1ゲーム1枚なので、見つけたら直せる。
    if tag and on_console and (force_amazon or cfg.get("amazon_in_ranking")):
        amazon = ("https://www.amazon.co.jp/s?k=" + quote_plus(name)
                  + "&tag=" + quote_plus(tag))
    return steam, amazon


def hot_facts(rising, gdays):
    """急上昇に入った各ゲームの「書くときに要る事実」を集める。

    なぜ要るか（2026-09-26 たろちんさん）:
      「『このゲームがアツい！』はサムネとタイトルと件数が並んでいるだけ。
        ここに3行サマリーみたいなものを足すのは意味がある」

    その3行を書くのは朝の定期実行（人の目が入る側）だが、**書く材料が
    手元に無いと、書けるのは数字の言い換えだけになる。**
    「2年以上前のゲームが上がっている」「同じ日に懐かしいRPGが2本並んだ」
    のような一文は、発売年とジャンルと過去の登場日が分かって初めて書ける。
    だからここで、判断に要る事実だけを leads.json に書き出しておく。

    **ここでは文章を作らない。** 事実だけ渡して、何を書くかは人に任せる。
    機械に「懐かしRPGが人気」と言わせると、当たっている日はよいが、
    外した日にサイトが嘘をつくことになる。
    """
    cat = {}
    for g in M.catalogue():
        cat.setdefault(g["name"], g)
    out = []
    for r in rising or []:
        # カタログは正式名で引く。日ごとの記録（game_days.json）は
        # **画面に出している表記**で保存されているので、そちらは r["game"]。
        # ここを取り違えると、前にも出ているゲームが毎日「初登場」になる。
        meta = cat.get(r.get("canonical") or r["game"]) or {}
        prev = sorted(d for d, games in (gdays or {}).items()
                      if r["game"] in games and d < today())
        out.append({
            "game": r["game"],
            "growth": r.get("growth"), "videos": r["videos"],
            "base": r.get("base"),
            "channels": r["channels"], "views": r["views"],
            # 誰が配信したか。1行に固有名詞が1つあるだけで読み物になる
            "who": [s["c"] for s in (r.get("streams") or [])][:5],
            "titles": [s["t"] for s in (r.get("streams") or [])][:3],
            "genres": meta.get("g") or [],
            # IGDBの発売年。辞書を作り直したあとから入る（古い辞書には無い）
            "year": meta.get("y"),
            "platforms": meta.get("p") or [],
            # 当サイトの記録。何日出たか・前はいつか・今日が初めてか
            "days_seen": len(prev),
            "last_seen": prev[-1] if prev else None,
            "first_here": not prev,
        })
    return out


def pick_rising(rows, momentum_ready, n=None):
    """急上昇に出す行を選ぶ。今日のページでも過去の記録ページでも同じ基準を使う。

    倍率の大きい順。小さくて誰も知らないゲームが上に来るようにする
    （2026-09-19 たろちんさん）。品質は本数ではなく「何人が別々に始めたか」で取る。
    """
    if not momentum_ready:
        return []
    return sorted(
        [r for r in rows
         if r["videos"] >= MIN_FOR_MOMENTUM
         and r["channels"] >= RISING_MIN_CHANNELS
         and (r["growth"] or 0) > 1.25],
        key=lambda r: -r["growth"])[:(n or RISING_N)]


ARCH_HOT_N = 3        # これまでの記録の一覧に、その日の急上昇を何本並べるか


def arch_hot(rising):
    """これまでの記録の一覧に出す、その日の急上昇。名前と倍率だけ。"""
    return [{"game": r["game"], "growth": r.get("growth"),
             "channels": r["channels"]} for r in (rising or [])[:ARCH_HOT_N]]


def compute_rows(videos, idx, disp, override, hist, day_names, momentum_ready,
                 plats=None, cfg=None):
    """その日の動画リストから、ランキングの行を作る。"""
    plats, cfg = plats or {}, cfg or {}
    games, unknown = tally(videos, idx, per_channel(cfg))
    rows = []
    for name, e in games.items():
        # n は連投を割り引いた件数（小数になる）。順位はこちらで決め、
        # 画面には四捨五入した整数を出す。raw は割引前の実数で、参考用。
        rows.append({"game": choose_name(name, disp.get(name), e["titles"], override),
                     "canonical": name, "videos": round(e["n"]), "n": round(e["n"], 1),
                     "raw": e["raw"],
                     "channels": len(e["channels"]), "views": e["views"],
                     "streams": sorted(e["streams"], key=lambda s: -s["v"])[:8],
                     "orgs": dict(sorted(e["orgs"].items(), key=lambda x: -x[1])),
                     "spark": [hist[d].get(name, 0) if d in hist else None
                               for d in day_names]})
    if rows:
        mx_v = max(r["n"] for r in rows) or 1
        mx_c = max(r["channels"] for r in rows) or 1
        logs_ = [math.log10(1 + r["views"]) for r in rows]
        lo, hi = min(logs_), max(logs_)
        for r in rows:
            r["p_videos"] = round(r["n"] / mx_v * 100)
            r["p_channels"] = round(r["channels"] / mx_c * 100)
            r["p_views"] = round((math.log10(1 + r["views"]) - lo) / max(1e-9, hi - lo) * 100)
            r["score"] = round(r["p_videos"] * W["videos"] + r["p_channels"] * W["channels"]
                               + r["p_views"] * W["views"], 1)
            # 急上昇は「実データのある過去の日」とだけ比べる
            past = [v for d, v in zip(day_names, r["spark"])
                    if d in hist and d != day_names[-1] and v is not None]
            if momentum_ready and past:
                # 「ふだん何件だったか」も持たせる。倍率だけだと、1件が3件に
                # なっただけでも ×3 と出てしまい、読む側が大きさを測れない。
                r["base"] = round(sum(past) / len(past), 1)
                r["growth"] = round(r["videos"] / max(0.8, r["base"]), 2)
            else:
                r["growth"] = r["base"] = None
            r["steam"], r["amazon"] = store_links(
                r["game"], plats.get(r["canonical"]), cfg)
        rows.sort(key=lambda r: -r["score"])
        for i, r in enumerate(rows, 1):
            r["rank"] = i
    return rows, unknown


MOVE_DEPTH = 30        # 公開している順位表の深さ。これより下は「圏外」あつかい
MOVE_HOT = 10          # これだけ上がったら目立たせる（1日1.8件。下に数えた）
MOVE_MIN_SHARE = 0.6   # 窓の本数が中央値のこれを割る日は、矢印を出さない


def top30_ledger(rows):
    """「30位に入ったことがあるゲーム」の台帳を読み、今日のぶんを足して返す。

    返すのは**今日より前に30位へ入ったことがあるゲームの正式名**の集合。

    なぜ要るか（2026-10-24 たろちんさん）
    ------------------------------------

        > 初めて30位以内のランキングに登場したときに🆕マークがつく形にして、
        > 一度30位以下に落ちてまた30位以内に復帰した場合は↑の矢印で表記する
        > 形になってる？（…）最初のPVなどをゲーム名として拾って100位とかに
        > 実は初登場していて、発売日に盛り上がったときは再登場、みたいな
        > 判定だと本質とちょっとズレる

    **そのとおりだった。** それまでは `game_days.json`（2チャンネル以上あった
    全ゲーム。順位は見ない）と7日ぶんの推移で「前に見たか」を決めていた。
    読者が見ているのは**公開している30位**なので、ここがズレていた。

    実際にズレていた例:

        ARC Raiders        game_days 10-09 から / 初めて30位 10-11
        ファイナルファンタジー レゾナンス  game_days 10-13 から / 初めて30位 **10-20（発売日）**

    FFレゾナンスは、体験版やPVが1〜2チャンネルに拾われていたせいで、
    **いちばん大事な発売日に「🆕」ではなく「↑（圏外から）」**が出ていた。

    記録ページ（site/d/*/index.html）は全期間ぶん残っていて、各日の30位を
    `canonical` 付きで持っている。**それが「30位に入った履歴」そのもの**なので、
    初回だけそこから台帳を作り、以降は毎日1行ずつ足していく。
    毎回61ファイル読み直すより軽く、clone しても失われない。

    ★**鍵は `canonical`。** 表示名は `display_names.json` で変わるので、
      表示名で持つと名前を変えた翌日に全部「初登場」になる。

    ★**今日のぶんは「前」に数えない。** 1日2回まわるので、朝の回が書いたあと
      夜の回が走る。日付を持たせて `< 今日` で切らないと、朝だけ🆕が出て
      夜は消える、という形になる。
    """
    path = DATA / "top30.json"
    led = read_json(path, {}) or {}
    if not led and (SITE / "d").is_dir():
        # 初回だけ、記録ページから作る
        for d in sorted(x.name for x in (SITE / "d").iterdir() if x.is_dir()):
            f = SITE / "d" / d / "index.html"
            if not f.is_file():
                continue
            try:
                h = f.read_text(encoding="utf-8")
                i = h.index("const DATA = ") + len("const DATA = ")
                obj, _ = json.JSONDecoder().raw_decode(h[i:])
            except Exception:
                continue
            for r in (obj.get("ranking") or [])[:MOVE_DEPTH]:
                k = r.get("canonical") or r.get("game")
                if k and k not in led:
                    led[k] = d
        log(f"30位の台帳を記録ページから作りました: {len(led)} ゲーム")
    t0 = today()
    before = {k for k, d in led.items() if str(d) < t0}
    for r in rows[:MOVE_DEPTH]:
        k = r.get("canonical") or r.get("game")
        if k:
            led.setdefault(k, t0)
    write_json(path, dict(sorted(led.items())))
    return before


def rank_moves(rows, days, idx, disp, override, hist, day_names,
               momentum_ready, plats, cfg, seen30):
    """1〜30位に「前の24時間と比べてどう動いたか」を持たせる。

    なぜ要るか（2026-10-19 たろちんさん）
    ------------------------------------

        > 1～30位までのランキングに順位アップやダウンがわかる
        > 「↑（赤い矢印）」「↓（青い矢印）」みたいな表示をつけられないだろうか？
        > （…）急上昇スコアを示す「▲ ×2.6」はその役割に近いけど、
        > タブを押さないと見えない

    ★**比べる相手は「前日の記録ページ」ではなく「前の24時間の窓」。**
      トップの順位表は `windows()` が切る**24時間ずつの窓**で作っていて、
      記録ページ（site/d/…）は**暦の1日**で作っている。作り方が違うものを
      引き算すると、動いていないゲームまで動いたように出る。
      だから前の窓を `compute_rows()` に通し直して、**同じ作り方の順位**と比べる。

    ★**鍵は表示名ではなく `canonical`。** 表示名は `display_names.json` で
      変わる（2026-10-18に Brawl Stars → ブロスタ など5件変わった）。
      表示名で引くと、名前を変えた翌日に全部「圏外から」になる。

    ★**クォータ切れの日は、矢印を出さない。** 2026-08-29に、朝は242本しか
      取れず『みんなのGOLF』が6位、夜に876本で作り直したら圏外だった。
      あの日の矢印は全部でたらめになる。実際の日ごとの本数は中央値2,653本で、
      ふだんの前日比は最小0.68。クォータ切れの日は0.3を割る。
      **中央値の6割**を線にすれば、ふだんのゆれ（0.68）は通って事故は止まる。

    「初登場」の数え方（2026-10-24に入れ替えた）
    -------------------------------------------

    **「30位に入るのが初めて」かどうかだけで決める。** 台帳は
    `top30_ledger()` が持っている（そちらに経緯を書いた）。

    入れ替える前は `game_days.json`（順位を見ない。2チャンネル以上の全ゲーム）と
    7日ぶんの推移で「前に見たか」を決めていた。そのせいで、体験版やPVが
    1〜2チャンネルに拾われていたゲームは、**初めて30位に入った日**＝
    いちばん大事な日に「🆕」ではなく「↑（圏外から）」が出ていた。
    『ファイナルファンタジー レゾナンス』の発売日がちょうどこれだった。

    入れ替えても**🆕は増えすぎない。** 61日ぶんの記録ページで数えると
    1日あたり1.9件（前のやり方では1.6件）。印として特別なままでいられる。

    **出す印は5つだけ。** 1日あたりの件数は56日ぶんの記録ページで数えた。

      ↑n   30位の中で上がった      9.5件/日
      ↓n   30位の中で下がった      9.6件/日
      −    同じ順位               2.8件/日
      ↑    30位より下から入った    6.5件/日（数は出さない。読者が見ていない順位なので）
      NEW  当サイトで初登場         1.1件/日

    `↑n` が10以上のときだけ色を塗る（1.8件/日）。たろちんさんの言う
    「hot（大きく順位を上げたゲーム）」を、別の言葉を増やさずに同じ印で出す。
    """
    top = rows[:MOVE_DEPTH]
    if not top:
        return
    ok_days = [(d, v) for d, v, ok in days if ok]
    if len(ok_days) < 2:
        log("順位の上下は出しません（比べられる窓が足りません）")
        return
    sizes = sorted(len(v) for _, v in ok_days)
    med = sizes[len(sizes) // 2] or 1
    now_n = len(days[-1][1])
    prev_label, prev_vids = ok_days[-2]
    if not days[-2][2]:
        log("順位の上下は出しません（前の24時間にデータがありません）")
        return
    for who, n in (("今日", now_n), (f"前の窓（{prev_label}）", len(prev_vids))):
        if n < med * MOVE_MIN_SHARE:
            log(f"順位の上下は出しません（{who}の本数 {n} 本が、"
                f"ふだんの中央値 {med} 本の{MOVE_MIN_SHARE:.0%}を下回っています。"
                "クォータ切れの日に矢印を出すと全部でたらめになります）")
            return

    prev_rows, _ = compute_rows(prev_vids, idx, disp, override, hist,
                                day_names, momentum_ready, plats, cfg)
    was = {r["canonical"]: r["rank"] for r in prev_rows if r.get("canonical")}

    up = hot = 0
    for r in top:
        prev = was.get(r.get("canonical"))
        if prev is not None and prev <= MOVE_DEPTH:
            d = prev - r["rank"]
            r["mv"] = {"t": "up" if d > 0 else ("down" if d < 0 else "same"),
                       "d": abs(d), "p": prev}
            if d >= MOVE_HOT:
                r["mv"]["hot"] = 1
                hot += 1
            if d > 0:
                up += 1
            continue
        # ★「🆕」は**30位に入るのが初めて**という意味（2026-10-24）。
        #   2チャンネルに拾われただけの日があっても、30位に入っていなければ
        #   初登場のまま。読者が見ているのは公開している30位なので。
        if (r.get("canonical") or r["game"]) in seen30:
            # 前の順位は**吹き出しにだけ**出す。順位表に出しているのは30位
            # までなので、「47位から」と数字で並べても読者は見ていない。
            # でも知りたい人のために、持ってはおく。
            r["mv"] = {"t": "in"}
            if prev is not None:
                r["mv"]["p"] = prev
        else:
            r["mv"] = {"t": "new"}
    kinds = Counter(r["mv"]["t"] for r in top if r.get("mv"))
    log("順位の上下: " + " ".join(
        f"{k}={kinds.get(k, 0)}" for k in ("up", "down", "same", "in", "new"))
        + f"（{prev_label} の窓と比べました／大きく上がった {hot} 件）")


def main():
    global GAME_PAGE_MIN_VIDEOS
    idx = M.build_index()
    disp = M.load_display()
    plats = M.load_platforms()
    cfg = read_json(DATA / "site_config.json", {}) or {}
    # ★ゲーム別ページを作る線は、コードを触らずに変えられるようにしてある。
    #   data/site_config.json の `game_page_min_videos` に数を書くと、そちらが勝つ。
    try:
        _mv = cfg.get("game_page_min_videos")
        if _mv is not None and str(_mv).strip() != "":
            GAME_PAGE_MIN_VIDEOS = max(0, int(_mv))
            log(f"ゲーム別ページの線を site_config で変えました: "
                f"のべ{GAME_PAGE_MIN_VIDEOS}本以上")
    except (TypeError, ValueError):
        log("site_config の game_page_min_videos が数字ではありません。"
            f"既定の {GAME_PAGE_MIN_VIDEOS} を使います")
    override = read_json(DATA / "display_names.json", {}) or {}
    if not cfg.get("amazon_tag"):
        log("AmazonアソシエイトIDが未設定です（data/site_config.json）。"
            "Amazonのリンクは出しません。")
    if not plats:
        log("対応機種の情報がありません。ワークフロー2をゲーム辞書ありで動かすと、"
            "PC専用ゲームにAmazonリンクを出さないようになります。")
    all_videos, runs = load_all()
    days = windows(all_videos, runs)
    day_names = [d for d, _, _ in days]
    have = [d for d, _, ok in days if ok]
    today_videos = days[-1][1]
    log(f"収集ファイル {len(runs)} 個 / 重複を除いた動画 {len(all_videos)} 本")
    log("直近7×24時間: " + " ".join(f"{d}={len(v) if ok else '-'}"
                                    for d, v, ok in days))
    log(f"データのある区間: {len(have)} / 急上昇の表示には {MIN_HISTORY} 区間必要")

    # 区間ごとのゲーム別本数（推移と急上昇に使う）
    hist = {}
    for day, vids, ok in days:
        if not ok:
            continue
        g, _ = tally(vids, idx, per_channel(cfg))
        hist[day] = {k: round(v["n"], 1) for k, v in g.items()}
    momentum_ready = len(have) >= MIN_HISTORY

    rows, unknown = compute_rows(today_videos, idx, disp, override,
                                 hist, day_names, momentum_ready, plats, cfg)
    if not rows:
        log("今日のデータからゲームを検出できませんでした。処理を続けます。")
    # ★台帳は**矢印を出さない日でも必ず更新する**。クォータ切れの日に
    #   飛ばすと、その日30位に入ったゲームが翌日「初登場」に戻ってしまう。
    seen30 = top30_ledger(rows)
    rank_moves(rows, days, idx, disp, override, hist, day_names,
               momentum_ready, plats, cfg, seen30)

    # 急上昇は「倍率の大きい順」。小さくて誰も知らないゲームが出るようにする。
    #
    # このサイトを作ったきっかけが「まだ誰も配信していないゲームを掘り出したい」
    # なので、ここは大きいゲームに譲らない（2026-09-19 たろちんさん）。
    # 倍率順なら自然と小さいものが上に来る。大きいゲームは、よほどの企画が
    # 立ったときだけ高い倍率になって入ってくる。特別扱いはしない。
    #
    # 品質の担保は本数ではなく「何人が別々に始めたか」で取る。
    # 1〜2人だと、ひとりの思いつきや連番の区切り方のブレが混ざる。
    # 3人が同じ日に別々に触っているなら、それは見つけてよい兆しである。
    # 26日ぶんで数えたところ、3人以上の候補は1日あたり37件あり、6件出しても
    # 毎日3.5件が入れ替わる（22日間で68種類、件数の中央値4.5件）。
    rising = pick_rising(rows, momentum_ready)
    # 急上昇が出せない間は「今日いちばん多くの配信者が触ったゲーム」を代わりに出す
    spread = sorted(rows, key=lambda r: (-r["channels"], -r["videos"]))[:3]

    # 検証を通らないコラムは載せない。無理に載せるより、無いほうがいい。
    #
    # ただし「今日の分がまだ無い」あいだ、コラム欄ごと消えてしまうのは避ける。
    # ここはサイトの顔なので、常に何か載っているほうがいい。
    # 今日の分が用意できるまでは、直近に書いたものをそのまま出す。
    # そのかわり見出しに日付を入れて、いつ書いたものかを必ず示す
    # （今日のことのように見せない）。
    warn_bad_column_names()
    column, column_day = None, today()
    for back in range(0, COLUMN_FALLBACK_DAYS + 1):
        day = (datetime.now(JST) - timedelta(days=back)).strftime("%Y-%m-%d")
        # 今日の分だけは、落ちた理由をログに出す。過去の分は静かに探す。
        c = load_valid(DATA / "columns" / f"{day}.json",
                       log if back == 0 else (lambda *a, **k: None))
        if c:
            column, column_day = c, day
            if back:
                log(f"今日のコラムがないため、{day} のコラムを表示します")
            break
    if column and column.get("buy"):
        column["buy"] = dict(column["buy"],
                             u=amazon_tagged(column["buy"].get("u", ""),
                                             (cfg.get("amazon_tag") or "").strip()))
    if column:
        enrich_column(column, rows)

    if column:
        column["date"] = column_day

    # 週・月のまとめ。トップにも出すので、payload を作る前に読んでおく。
    specials = load_specials()
    matome = top_specials(specials)

    # ★いま伸びてるゲーム・いま盛り上がってる企画（2027-01-02。scripts/hot2.py・kikaku.py）
    #   今日の「ゲーム→配信したチャンネル」を data/game_ch/ に残し、14日の新顔（じわじわ）を数える
    import hot2
    import kikaku as KK
    import new_watch as _nw_mod
    _tal, _ = tally(today_videos, idx, per_channel(cfg))
    hot2.save_game_ch(today(), _tal)
    _gd_all0 = read_json(DATA / "game_days.json", {}) or {}
    _first0 = {}
    for _d0 in sorted(_gd_all0):
        for _g0 in _gd_all0[_d0]:
            _first0.setdefault(_g0, _d0)
    _rel0 = _nw_mod.release_dates()
    hot_list = hot2.pick(rows, rising, today(), _first0, _rel0) if momentum_ready else []
    try:
        _kd, _ki, _kn = KK.tally()
        kikaku_list = KK.games_for_tags(_kd, _ki, KK.today_list(_kd, _ki, _kn))
        for _k in kikaku_list:        # 表示名にそろえ、同じゲームの重なりを消す
            _seen = []
            for _g in _k.get("games") or []:
                _g = disp.get(_g) or _g
                if _g not in _seen:
                    _seen.append(_g)
            _k["games"] = _seen[:5]
    except Exception as _ex:          # 企画の枠がこけても、サイトの更新は止めない
        log(f"企画の集計に失敗: {_ex}")
        kikaku_list = []
    if column:
        _cl = hot2.label_for(column.get("game"), hot_list, rows, today(), _first0, _rel0)
        if _cl:
            column["kind"], column["kind_label"] = _cl

    payload = {
        "mode": "day",
        "date": today(),
        "column": column,
        "hot2": hot_list,
        "kikaku": kikaku_list,
        "matome": matome,
        "generated": datetime.now(JST).strftime("%Y-%m-%d %H:%M"),
        "range": "直近24時間",
        "days": list(day_names),
        "totals": {"videos": len(today_videos), "games": len(rows),
                   "channels": len({v["channel_id"] for v in today_videos})},
        "rising": rising,
        "spread": spread,
        "momentum": {"ready": momentum_ready, "days": len(have), "need": MIN_HISTORY},
        "ranking": rows[:30],
        # 判定できなかったタイトルは公開ページには出さない。
        # ランキングに混ぜない方針は変えず、辞書を育てるための材料として
        # site/admin/ 側にだけ置く。
    }
    write_json(SITE / "data.json", payload)

    import json
    tpl = (SITE / "template.html").read_text(encoding="utf-8")

    # XやDiscordにURLを貼ったときのカード（OGP）は、相対パスでは出ない。
    # 画像もページのURLも「https://…」から書く必要があるので、
    # サイトの住所を data/site_config.json から持ってくる。
    site_url = (cfg.get("site_url") or "").strip().rstrip("/")

    # ランキングから、そのゲームのページへ行く道（2026-10-09 たろちんさん）。
    #
    # **ページが在るときだけリンクを出す。** ゲーム別ページは
    # 「3日以上出たゲーム」にしか作らない（GAME_PAGE_MIN）ので、
    # 発売初日の新作にはまだ無い。無いところへリンクすると404になる。
    #
    # 在るかどうかは game_days.json（全期間の日ごとの記録）の日数と、
    # game_slugs.json（住所の台帳）の両方が揃っているかで決める。
    # HTMLを読み直す必要がなく、**ページを書き出す前に分かる。**
    # 今日ちょうど3日目になったゲームは、住所がこの回で決まるので
    # 明日からリンクが出る（404を作らないほうを選んだ）。
    # ★のべ本数の線も同じにそろえる（2026-10-31）。ここと下のページ作りで
    #   条件が食い違うと、**ページが無いところへリンクして404になる。**
    _gd = read_json(DATA / "game_days.json", {}) or {}
    _seen, _vids = Counter(), Counter()
    for _games_of_day in _gd.values():
        for _n, _row in _games_of_day.items():
            _seen[_n] += 1
            _vids[_n] += (_row[0] if isinstance(_row, list) and _row else 0)
    _slugs_now = read_json(DATA / "game_slugs.json", {}) or {}
    gslug_all = {n: _slugs_now[n] for n, c in _seen.items()
                 if c >= GAME_PAGE_MIN and _vids[n] >= GAME_PAGE_MIN_VIDEOS
                 and n in _slugs_now}
    log(f"ゲーム別ページへのリンクを出せるゲーム: {len(gslug_all)}件")

    def render(path, data, depth):
        # そのページの順位表に出ているゲームぶんだけ渡す。
        # 全部（200件超）を毎ページに埋めると、276ページぶんで無駄に重くなる
        gs = {r["game"]: gslug_all[r["game"]]
              for r in (data.get("ranking") or []) if r.get("game") in gslug_all}
        render_page(path, dict(data, gslug=gs) if gs else data, depth, site_url)

    # 見つからなかったときのページ。型紙を通さないので render は使わない
    (SITE / "404.html").write_text(page_404(site_url), encoding="utf-8")

    _adj = day_neighbors(today())
    render("index.html", dict(payload, adj=_adj), 0)
    # その日の記録を、消えない住所に残す
    render(f"d/{today()}/index.html",
           dict(payload, view="archive", adj=_adj), 2)

    # ---- 管理用ページ（トップからはリンクしない） ----
    # よく出るタイトルを data/aliases.json に足していくための作業台。
    # 未判定のタイトルは「【】に書かれていたゲーム名」でまとめる。
    #
    # 以前は1本ずつ並べ、同じ題名が何本あったかで並べていた。だが新作は
    # 配信者ごとに題名が違うので、8人が配信していても n=1 の行が8つに散り、
    # 200件の中に埋もれていた。2026-09-20に『デスゲームの報告書』が
    # 19日間ずっと見落とされていたのが分かったのは、これが原因だった
    # （最大で1日8チャンネル、のべ17チャンネルが配信していた）。
    #
    # 何人が配信したかで並べれば、新作ほど上に来る。辞書に足すべきものが
    # 一番上に出る、という当たり前の形にする。
    groups = defaultdict(lambda: {"name": "", "chs": set(), "n": 0, "ex": []})
    for u in unknown:
        key = M.compact(u.get("guess") or u["title"])[:24]
        g = groups[key]
        g["name"] = g["name"] or (u.get("guess") or u["title"])
        g["chs"].add(u.get("channel") or "")
        g["n"] += 1
        if len(g["ex"]) < 3:
            g["ex"].append({"t": u["title"], "c": u.get("channel") or "", "u": u["u"]})
    unk_rows = [{"guess": g["name"], "channels": len(g["chs"]), "n": g["n"],
                 "examples": g["ex"]} for g in groups.values()]
    unk_rows.sort(key=lambda u: (-u["channels"], -u["n"]))
    for u in unk_rows:
        if u["channels"] >= UNKNOWN_ALERT:
            log(f"辞書に無いかもしれません: 「{u['guess']}」を "
                f"{u['channels']}チャンネルが配信しています（{u['n']}本）。"
                "ゲームなら data/aliases.json に足してください")
    leads = find_leads(today_videos, rows, hist, day_names)
    drift = find_drift(today_videos, idx)
    _, tagnotes = tag_games(today_videos, idx)
    # 見落とし候補。1日だけだと2人ずつに散って埋もれるので、直近7日をまとめて数える。
    # 『デスゲームの報告書』が19日間気付かれなかったのは、1日ぶんだけ見ていたため。
    miss_win = {}
    for _d, _vs, _ok in days[-MISS_DAYS:]:
        for _v in _vs:
            miss_win[_v["id"]] = _v
    misses = find_misses(list(miss_win.values()), idx,
                         tag_games(list(miss_win.values()), idx)[0])
    for m in misses:
        if m["kind"] == "near":
            log(f"辞書に無いかもしれません（候補あり）: 「{m['word']}」"
                f"{m['channels']}ch／{m['n']}本 → カタログの"
                f"「{m['suggest'][0]}」かもしれません（data/aliases.json）")
        else:
            log(f"辞書に無いかもしれません（{MISS_DAYS}日で{m['channels']}ch）: "
                f"「{m['word']}」{m['n']}本。ゲームなら data/aliases.json に、"
                "配信のラベルや事務所名なら data/miss_blocklist.json に足してください")
    for t in tagnotes:
        log(f"企画タグ #{t['tag']} から {t['added']} 本を「{t['game']}」として数えました"
            f"（{t['channels']}人が使用、うち{t['evidence']}本にゲーム名の記載あり）")
    for d in drift:
        log(f"辞書に足りない続編かもしれません: 「{d['written']}」を"
            f"{d['channels']}人が書いていますが、"
            f"「{d['game']}」として数えています（data/aliases.json）")
    recent_cols = []
    # 日付の名前のものだけ。`column-2026-10-15.json` のような名前は
    # 並べ替えで後ろに回り、14件の枠を食ってしまう（2026-10-15）
    _cols = [f for f in sorted((DATA / "columns").glob("*.json"))
             if re.fullmatch(r"\d{4}-\d{2}-\d{2}", f.stem)]
    for f in _cols[-14:]:
        c = read_json(f, None) or {}
        if c.get("game"):
            recent_cols.append({"date": f.stem, "game": c["game"],
                                "headline": c.get("headline", "")})
    admin = {"mode": "admin", "date": today(),
             "generated": payload["generated"], "unknown": unk_rows,
             "leads": leads, "drift": drift, "tags": tagnotes,
             "misses": misses, "miss_days": MISS_DAYS,
             # robots.txt で検索避けしてあるが、題まで同じにしておく理由はない
             "meta_title": "管理用 ｜ ハヤリゲー",
             "meta_og": "管理用",
             "meta_desc": "判定できなかった配信と、コラムの種。公開ページではありません。",
             "recent_columns": recent_cols[::-1]}
    render("admin/index.html", admin, 1)
    write_json(SITE / "admin" / "unknown.json", admin)
    # robots.txt で /admin/ を検索避けしているが、それだと外から読む手段まで
    # 塞がってしまう。中身は公開データの集計でしかないので、機械で読む用は
    # 直下にも置く（トップからはリンクしない）。
    # 「今日の見どころ」を書くための材料。文章はここでは作らない（hot_facts の説明）
    hfacts = hot_facts(rising, read_json(DATA / "game_days.json", {}) or {})
    # ★コラムの窓に、その日の題を**全部**渡す（2026-11-08 たろちんさん）。
    #
    # それまで渡していたのは hot_facts の3本と、data.json の8本だけだった。
    # しかも data.json の8本は**再生数の多い順**なので、大きいチャンネルに
    # 偏った標本になる。この材料で「どんな声が多いか」を書こうとすると、
    # 必ず上澄みだけを見ることになる。
    #
    #   2026-11-07 のスプラトゥーン3 … 実際は 140本/64ch、渡っていたのは 8本
    #   2026-11-05 の Potato Please … 実際は   5本/5ch、渡っていたのは 5本（足りていた）
    #
    # 「概ねの気持ちは、全部読んでから割合で書く」という決まり（EDITORIAL の E）を
    # 入れたので、材料のほうを揃える。**判定は何も変わらない。**
    # tally をもう一度通しているのは、compute_rows の中の集計に
    # 手を入れずに済ませるため。今日のぶん（数千本）だけなので数秒で終わる。
    all_titles = {}
    for r in list(rows[:LEADS_TITLE_GAMES]) + list(rising or []):
        if r["game"] in all_titles:
            continue
        t = (_tal.get(r.get("canonical") or r["game"]) or {}).get("titles") or []
        if t:
            all_titles[r["game"]] = t[:LEADS_TITLE_MAX]

    # ★コメントを取りにいく動画を、ここで選んでおく（2026-11-08 たろちんさん）。
    #
    #   > 毎日のコラムはその日の**急上昇ゲーム**について書くことが多い。
    #   > 上位30ゲームのコメントをとってもほとんど無駄になる。
    #   > **急上昇率が高いゲーム上位10本**の中から「1時間以下・非ライブ」で
    #   > 絞ったなかの**再生数上位2本**、にしてはどうか
    #
    # そのとおりで、この日の急上昇6件のうち**5件は30位の中に入っていなかった。**
    # 30位を見ても、コラムが書く相手には当たらない。
    #
    # 「1時間以下・非ライブ」で絞るのは、**生配信のアーカイブより、
    # 最初から動画の形で上がる切り抜き・編集動画のほうが、
    # コメント欄に中身のある声が付きやすい**から（たろちんさん）。
    # 2026-11-08のデータで数えたところ、全体の長さの中央値は118分、62%が生配信で、
    # それでも**上位30ゲームの30件すべてで「1時間以下・非ライブ」が2本以上**取れた。
    #
    # ここでは選ぶだけ。取りに行くのは scripts/youtube_comments.py。
    vmap = {v["id"]: v for v in today_videos}
    ctargets = []
    for r in pick_rising(rows, momentum_ready, COMMENT_GAMES):
        vids = (_tal.get(r.get("canonical") or r["game"]) or {}).get("vids") or []
        cand = [vmap[i] for i in vids if i in vmap]
        cand = [v for v in cand
                if not v.get("is_live")
                and 0 < (v.get("secs") or 0) <= COMMENT_MAX_SECS]
        # ★並べ替えは「コメント数 → 再生数」の順に見る。
        #   コメント数は**動画どうしの人気の比較には使えない**
        #   （「高評価してね」と言う人・コメント稼ぎがうまい人がいる。
        #     2026-11-08 たろちんさん）。使うのは
        #   **「どの動画にコメントが付いているか」を知るときだけ。**
        #   付いていない動画に取りに行っても1ユニット捨てるだけなので、ここで弾く。
        #   comments は 2026-11-08 に保存を始めた項目なので、
        #   それ以前のデータでは入っていない。無ければ再生数で決める。
        cand = [v for v in cand
                if (v.get("comments") or 0) >= 5
                or (v.get("views") or 0) >= COMMENT_MIN_VIEWS]
        cand.sort(key=lambda v: (-(v.get("comments") or 0), -(v.get("views") or 0)))
        if not cand:
            continue
        ctargets.append({
            "game": r["game"],
            "growth": r.get("growth"),
            "videos": [{"id": v["id"], "t": v["title"], "c": v.get("channel"),
                        "views": v.get("views"), "secs": v.get("secs"),
                        "ncomments": v.get("comments")}
                       for v in cand[:COMMENT_VIDEOS]]})
    write_json(SITE / "leads.json",
               {"date": today(), "generated": payload["generated"],
                "leads": leads, "drift": drift, "tags": tagnotes,
                "misses": misses, "miss_days": MISS_DAYS,
                "hot_facts": hfacts, "all_titles": all_titles,
                "comment_targets": ctargets,
                "notes_written": bool((column or {}).get("notes")),
                "recent_columns": recent_cols[::-1]})

    # ---- アーカイブ一覧を更新する ----
    idx_path = DATA / "archive_index.json"
    entries = {e["date"]: e for e in (read_json(idx_path, []) or [])}
    entries[today()] = {
        "date": today(),
        "videos": payload["totals"]["videos"],
        "channels": payload["totals"]["channels"],
        "games": payload["totals"]["games"],
        "hot": arch_hot(rising),
        "top": [{"game": r["game"], "videos": r["videos"], "channels": r["channels"]}
                for r in rows[:5]],
        "column": {"game": column["game"], "headline": column["headline"]} if column else None,
    }
    # アーカイブの仕組みを入れる前に集めた日を、あとから記録に足す。
    # 更新が1日こけたときの穴埋めにもなる。
    # 直近1週間は毎回作り直す（デザインを直したときに反映されるように）。
    # それより古い日は、ページが無いときだけ作る。毎日全部作り直すと、
    # 記録がたまるほど処理時間が伸びてしまうため。
    buckets = by_calendar_day(all_videos)
    # 辞書を直した日は、手元に残っている日ぶん全部を作り直す。
    #
    # 2026-09-20に「デスゲームの報告書」「トルネコの大冒険」など14タイトルを
    # 足したとき、その日から先は直るのに、過去の記録ページは古い判定のまま
    # 残ることに気づいた。同じ日の同じ配信なのに、ページによって数字が違う
    # のはおかしい。辞書を直したら過去にも反映する、を既定の動きにする。
    #
    # 作り直せるのは data/daily に元データが残っている30日ぶんだけ。
    # それより前は元データを消してある（YouTubeの規約）ので直せない。
    # だから、辞書に足すのは早いほうがよい。
    gdays = read_json(DATA / "game_days.json", {}) or {}
    # ★名前の付け替え（2027-01-01）。辞書の正式名が替わると、台帳はその日から新しい名前で
    #   記録され、同じゲームが2つの名前に割れる（「フォートナイト」8/26〜11/22 と「Fortnite」11/23〜。
    #   月まとめの窓が「+1.28ポイント伸びた」と誤って出た）。data/名前の付け替え.json の
    #   {"古い名前": "今の名前"} に従って、古い日の記録を今の名前に寄せる（同じ日に両方あれば足す）
    _ren = {k: v for k, v in (read_json(DATA / "名前の付け替え.json", {}) or {}).items()
            if not str(k).startswith("_") and isinstance(v, str) and v}
    if _ren:
        _moved = 0
        for _d, _gs in gdays.items():
            for _old, _new in _ren.items():
                if _old in _gs and _old != _new:
                    _v = _gs.pop(_old)
                    if _new in _gs and isinstance(_v, list) and isinstance(_gs[_new], list):
                        _gs[_new] = [a + b for a, b in zip(_gs[_new], _v)]
                    else:
                        _gs[_new] = _v
                    _moved += 1
        if _moved:
            log(f"台帳の名前を付け替えました: {_moved}件（data/名前の付け替え.json）")
    state = read_json(DATA / "build_state.json", {}) or {}
    fingerprint = matcher_fingerprint()
    remake_all = state.get("fingerprint") != fingerprint
    # 記録（game_days.json）が無い日は、元データが残っているうちに作り直す。
    # 日別ファイルは30日で消えるので、取りこぼすと二度と作れない。
    missing = [d for d in sorted(buckets) if d not in gdays]
    recent = sorted(buckets) if remake_all else sorted(
        set(sorted(buckets)[-7:]) | set(missing))
    if missing and not remake_all:
        log(f"ゲームの記録が無い日が {len(missing)} 日ありました。"
            f"元データが残っているうちに作り直します")
    if remake_all:
        log(f"辞書まわりに変更がありました。手元に残っている "
            f"{len(buckets)} 日分の記録ページを作り直します")
    # 収集を始める前の日は「その日の記録」として不完全なので載せない。
    # 収集は48時間ぶんを取るが、控えめに1日ぶんだけ信用する。
    cover_from = ((datetime.strptime(runs[0], "%Y-%m-%d") - timedelta(days=1))
                  .strftime("%Y-%m-%d") if runs else "9999-12-31")

    # 記録のページにも「アツい！」（急上昇）を残す（2026-09-26 たろちんさん）
    #
    #   「このサイトの核は『次に流行るゲーム』で、それはランキングよりも
    #     毎日のコラムと急上昇の観測なのだから」
    #
    # これまで、過去の日のページは rising を空にして作り直していた。
    # そのため辞書を直すたびに全ページが作り直され、**その日いちばん大事だった
    # 情報だけが毎回消えていた。** 代わりに「いちばん広がったゲーム」（配信者数順）
    # が出ていたが、それは順位表の言い換えでしかなく、兆しの記録にならない。
    #
    # 倍率は「その日の件数 ÷ 直前6日の平均」なので、手元に日別データが残って
    # いれば後から同じ数字を出せる。前の日の集計は使い回す（下の cal_hist）。
    cal_cache = {}

    def cal_hist(d):
        """その日のゲーム別本数。何度も呼ばれるので覚えておく。"""
        if d not in cal_cache:
            g, _ = tally(buckets.get(d, []), idx, per_channel(cfg))
            cal_cache[d] = {k: round(v["n"], 1) for k, v in g.items()}
        return cal_cache[d]

    def past_window(d):
        """(その日までの7日, 実データのある日の集計) を返す。"""
        base = datetime.strptime(d, "%Y-%m-%d")
        names = [(base - timedelta(days=k)).strftime("%Y-%m-%d")
                 for k in range(DAYS - 1, -1, -1)]
        return names, {n: cal_hist(n) for n in names if buckets.get(n)}

    added = 0
    for day in sorted(buckets):
        if day == today() or day < cover_from:
            continue
        fresh = day in recent or not (SITE / "d" / day / "index.html").exists()
        if day in entries and not fresh:
            continue
        vids = buckets[day]
        if not vids:
            continue
        # 今日のページと同じ形で倍率を出す。日別データが足りない古い日は
        # momentum_ready が False になり、これまでどおり「広がり」を出す。
        win, whist = past_window(day)
        ready = len(whist) >= MIN_HISTORY
        past_rows, _ = compute_rows(vids, idx, disp, override, whist, win, ready,
                                    plats, cfg)
        if not past_rows:
            continue
        past_rising = pick_rising(past_rows, ready)
        col = read_json(DATA / "columns" / f"{day}.json", None)
        # 記録のページでも、今日のページと同じようにサムネイルを出す
        enrich_column(col, past_rows)
        entries[day] = {
            "date": day, "videos": len(vids), "games": len(past_rows),
            "channels": len({v["channel_id"] for v in vids}),
            "hot": arch_hot(past_rising),
            "top": [{"game": r["game"], "videos": r["videos"], "channels": r["channels"]}
                    for r in past_rows[:5]],
            "column": {"game": col["game"], "headline": col["headline"]} if col else None,
        }
        render(f"d/{day}/index.html",
               {"mode": "day", "view": "archive", "date": day, "column": col,
                "generated": "", "days": [], "rising": past_rising,
                "spread": past_rows[:3],
                "momentum": {"ready": ready, "days": len(whist),
                             "need": MIN_HISTORY},
                "totals": {"videos": entries[day]["videos"], "games": len(past_rows),
                           "channels": entries[day]["channels"]},
                "adj": day_neighbors(day),
                "ranking": past_rows[:30],
                # コラムの無い日は検索に出さない（2026-11-27。ゲーム別ページと同じ理由）
                # ★2026-12-31: コラムのある日も検索に出さない（AdSense 2回目も「有用性の低いコンテンツ」）。
                #   記録のページは約3,000字のうちコラムが約330字で、9割が自動の表。コラムは週まとめ（/w/）に
                #   7本まとめて載せ、そちらを検索に出す。ページは今までどおり見られる（noindex,follow）
                "noindex": True}, 2)
        gdays[day] = day_games(past_rows)
        added += 1
    if added:
        log(f"過去 {added} 日分のページを作り直しました")
    # 今日ぶんの全ゲームを記録に残す。日別ファイルは30日で消えるので、
    # ここで残しておかないと、あとから数え直せない。
    gdays[today()] = day_games(rows)
    keep_days = {d.name for d in (SITE / "d").iterdir() if d.is_dir()} \
        if (SITE / "d").is_dir() else set(gdays)
    gdays = {k: v for k, v in gdays.items() if k in keep_days or k >= min(keep_days or {k})}
    write_json(DATA / "game_days.json", dict(sorted(gdays.items())))
    log(f"ゲームの日ごとの記録: {len(gdays)} 日分 "
        f"／ 今日は {len(gdays[today()])} 種（2チャンネル以上）")

    # ★答え合わせの候補（2026-11-19）。今日の記録を書いたあとでないと
    #   今日伸びたぶんが入らないので、ここで leads.json に足す。
    #   判断の物差しは scripts/answer_check.py の頭に書いてある。
    try:
        import answer_check
        _ans = answer_check.find(today())
        _ld = read_json(SITE / "leads.json", {}) or {}
        _ld["答え合わせ"] = _ans
        write_json(SITE / "leads.json", _ld)
        for _a in _ans:
            log(f"答え合わせの候補: {_a['game']}（{_a['取り上げた日']}に"
                f"{_a['その日のチャンネル数']}ch → {_a['伸びた日']}に{_a['伸びた日のチャンネル数']}ch）")
    except Exception as ex:          # 候補が出なくても、サイトの更新は止めない
        log(f"答え合わせの候補を出せませんでした: {ex}")
    write_json(DATA / "build_state.json",
               {"_説明": "辞書まわりのファイルが変わったかどうかを見るための印です。"
                         "変わっていれば、過去の記録ページも作り直します。"
                         "中身に意味はないので、消しても次回また作られます。",
                "fingerprint": fingerprint, "updated": today()})

    archive = sorted(entries.values(), key=lambda e: e["date"], reverse=True)
    write_json(idx_path, archive)
    render("archive/index.html",
           {"mode": "archive", "date": today(), "archive": archive}, 1)

    # ---- 週・月のまとめ --------------------------------------------------
    # 読みものがこのサイトの本体なので、Xに流して消えるのはもったいない。
    for x in specials:
        _t = plain((x.get("col") or {}).get("title") or x["heading"])
        _l = plain((x.get("col") or {}).get("lead") or "")
        # Xやnoteに貼ったときの画像。そのまとめのカードがあればそれを使う。
        # 共通の ogp.png だと、どのまとめを貼っても同じ絵になってしまう。
        _card = SITE / x["slug"] / x["key"] / "card.png"
        render(f'{x["slug"]}/{x["key"]}/index.html',
               {"mode": "page", "date": today(), "subtitle": x["heading"],
                "generated": payload["generated"],
                "meta_title": f'{_t} ｜ {x["heading"]} ｜ ハヤリゲー',
                "meta_og": _t,
                "meta_desc": _l or f'{x["heading"]}のまとめ。'
                                   "VTuber・ゲーム実況者のYouTube配信から。",
                "og_image": (f'{x["slug"]}/{x["key"]}/card.png'
                             if _card.is_file() else ""),
                "page_body": special_html(x)}, 2)
    render("matome/index.html",
           {"mode": "page", "date": today(), "subtitle": "週・月のまとめ",
            "generated": payload["generated"],
            "meta_title": "週・月のまとめ ｜ ハヤリゲー",
            "meta_og": "週・月のまとめ",
            "meta_desc": "1日を見ているだけでは分からないことを書いた読みもの。"
                         "その週・その月に配信界隈で何が起きたか。",
            "page_body": specials_index_html(specials)}, 1)
    if specials:
        log(f"週・月のまとめを {len(specials)} 本書き出しました")

    # ---- 説明ページ ----------------------------------------------------
    # 数字を出すサイトなので、どう数えているかが読めることが信用に直結する。
    # 「Shortsと切り抜きは除く」「連番は1件」などは、書いていなければ
    # 誰にも伝わらない。
    render("privacy/index.html",
           {"mode": "page", "date": today(), "subtitle": "お問い合わせ・プライバシー",
            "generated": payload["generated"],
            "meta_title": "お問い合わせ・プライバシー ｜ ハヤリゲー",
            "meta_og": "お問い合わせ・プライバシー",
            "meta_desc": "連絡先と、アクセス解析・外部リンク・集めているデータの扱いについて。",
            "page_body": privacy_html(cfg)}, 1)

    render("terms/index.html",
           {"mode": "page", "date": today(), "subtitle": "利用規約",
            "generated": payload["generated"],
            "meta_title": "利用規約 ｜ ハヤリゲー",
            "meta_og": "利用規約",
            "meta_desc": "当サイトの数字の出どころ、保証しないこと、"
                         "配信者・権利者の方への案内、引用について。",
            "page_body": terms_html(cfg)}, 1)

    render("about/index.html",
           {"mode": "page", "date": today(), "subtitle": "このサイトについて",
            "generated": payload["generated"],
            "meta_title": "このサイトについて ｜ ハヤリゲー",
            "meta_og": "ハヤリゲーの作り方",
            "meta_desc": "どのチャンネルを、どう数えて、どう順位を付けているか。"
                         "集計の範囲と、数に入れていないものについて書いています。",
            "page_body": about_html(cfg, watched_channels())}, 1)

    # ★次に流行るかもしれないゲーム（2026-12-23）。紹介ツイートのアーカイブ
    render("next/index.html",
           {"mode": "page", "date": today(), "subtitle": NEXT_TITLE,
            "generated": payload["generated"],
            "meta_title": f"{NEXT_TITLE} ｜ ハヤリゲー",
            "meta_og": NEXT_TITLE,
            "meta_desc": "ツギクルゲーム：気になる新作や次に流行るかもしれないゲームの紹介。"
                         "これまで紹介したゲームと、そのあと配信が伸びたかをまとめています。",
            "page_body": next_index_html("../")}, 1)

    # ---- ゲームを探す ----------------------------------------------------
    # 「このゲーム、前はいつ入ってた？」に答える。記録が増えるほど価値が出る。
    # 表示名 → 正式名。機種（platforms）は正式名で持っているので、
    # 表示名しか持っていないゲーム別ページから引くために要る
    _canon = {}
    for _c, _d in list(disp.items()) + list(override.items()):
        _canon.setdefault(str(_d), _c)

    _dd, _games, _streams = search_index()
    render("search/index.html",
           {"mode": "page", "date": today(), "subtitle": "ゲームを探す",
            "generated": payload["generated"],
            "meta_title": "ゲームを探す ｜ ハヤリゲー",
            "meta_og": "ゲームを探す",
            "meta_desc": "ゲーム名を入れると、そのゲームがいつランキングに入っていたか、"
                         "コラムで取り上げた日があるかが分かります。",
            "page_body": search_html("../"),
            # 検索の道具だけのページなので検索に出さない（2026-11-27）
            "noindex": True}, 1)

    # ---- ゲーム別ページ --------------------------------------------------
    # 「風来のシレン6 実況」のように、**ゲーム名で探している人**の受け皿。
    # 日別ページは毎日ほぼ同じ形で、Googleもほとんど登録していなかった
    # （2026-10-01の時点で登録済み10・未登録26）。ページごとに中身が
    # 本当に違うものを増やす。
    slugs = read_json(DATA / "game_slugs.json", {}) or {}
    slugs.pop("_説明", None)
    # 今回ページを作るゲームの住所だけを集めた台帳。「一緒に配信された
    # ゲーム」のリンク先をここに限る（404を作らないため）。
    _slugs_live = {g["n"]: slugs[g["n"]] for g in _games
                   if page_worthy(g) and g["n"] in slugs}
    # ★コラムで取り上げたゲームのページだけを検索に出す（2026-11-27 たろちんさんと決めた）。
    #   2026-11-27 にAdSenseが3回目の「有用性の低いコンテンツ」。検索に出していた308ページのうち
    #   191枚がゲーム別ページで、127枚は人が書いた文の無い自動のページだった。
    #   10-31 の「のべ30本未満のゲームはページを作らない」は、消したページが404になり
    #   （Search Console で167件）、30本の線を行き来するゲームのページが出たり消えたりした。
    #   そこで **ページは全部作る（読む人には見える・404を作らない）が、コラムの無いものは
    #   noindex にして、サイトマップにも載せない。** Googleに見せるのは、人が書いた文のあるページだけ。
    _col_games = set()
    _col_count = {}
    for _f in (DATA / "columns").glob("20??-??-??.json"):
        _c = read_json(_f, None) or {}
        _gn = str(_c.get("game") or "").strip()
        if _gn:
            _col_count[_gn] = _col_count.get(_gn, 0) + 1
            _col_games.add(_gn)
            _col_games.add(str(disp.get(_gn) or override.get(_gn) or _gn))
    indexed_slugs = set()
    _multi_col = set()
    for _gn, _n in _col_count.items():
        if _n >= 2:
            _multi_col.add(_gn)
            _multi_col.add(str(disp.get(_gn) or override.get(_gn) or _gn))
    made, index_items = 0, []
    for g in _games:
        # ★日数だけでなく、のべ本数も見る（2026-10-31）。定数のところに理由。
        if not page_worthy(g):
            continue
        name = g["n"]
        slug = game_slug(name, slugs)
        st = sorted(_streams.get(name, []), key=lambda x: x["d"], reverse=True)
        # ★渡すのは**ページが在るゲームの台帳だけ。** 全部渡すと、
        #   本数が足りなくてページを作らなかったゲームへリンクして404になる。
        rel = related_games(g, _games, _slugs_live)
        # **機種は正式名で引く。** ゲーム別ページの name は画面に出している
        # 表示名なので、そのまま引くと空になり「機種が分からない」扱いで
        # PC専用でないゲームにSteamのリンクが出てしまう（2026-09-19に
        # スプラトゥーン3で起きたのと同じ形）。
        _plat = plats.get(_canon.get(name, name))
        n_days, n_ch = len(g["d"]), sum(g["c"])
        render(f"g/{slug}/index.html",
               {"mode": "page", "date": today(), "subtitle": f"『{name}』の配信",
                "generated": payload["generated"],
                "meta_title": f"『{name}』を配信しているVTuber・ゲーム実況者 ｜ ハヤリゲー",
                "meta_og": f"『{name}』の配信",
                "meta_desc": f"当サイトの集計では、『{name}』の配信が{n_days}日・"
                             f"のべ{n_ch:,}チャンネル見つかっています。"
                             "日ごとの配信数と、取り上げたコラムをまとめています。",
                "page_body": game_page_html(name, g, _dd, st, "../../",
                                            _plat, cfg, rel),
                "noindex": name not in _multi_col}, 2)
        # ★2026-12-31: 検索に出すのは、コラムで2回以上取り上げたゲームだけ（本文を載せるので人の文が主役になる）。
        #   1回だけのゲームは本文が約350字で残りは自動の表、ツギクルだけのゲームは紹介文60字ほどなので出さない
        #   （12-23 に「ツギクルのゲームも出す」としたのは戻した）。加筆して濃くしたら昇格させる
        if name in _multi_col:
            indexed_slugs.add(slug)
        index_items.append((name, slug, n_days))
        made += 1
    write_json(DATA / "game_slugs.json",
               dict({"_説明": "ゲーム名 → ページのURL。**一度決めたら変えません。**"
                             "表示名を直したときにURLまで変わると、検索に載った"
                             "ページが消えて404になるためです。"}, **slugs))
    render("g/index.html",
           {"mode": "page", "date": today(), "subtitle": "ゲーム別のページ",
            "generated": payload["generated"],
            "meta_title": "ゲーム別のページ ｜ ハヤリゲー",
            "meta_og": "ゲーム別のページ",
            "meta_desc": "VTuber・ゲーム実況者がどのゲームを何日配信したか。"
                         "ゲームごとのページを一覧にしています。",
            "page_body": games_index_html(index_items, "../")}, 1)
    log(f"ゲーム別のページのうち検索に出すもの（コラム2回以上）: {len(indexed_slugs)} 枚。ほかは noindex")
    log(f"ゲーム別のページを {made} 枚書き出しました"
        f"（{GAME_PAGE_MIN}日以上・のべ{GAME_PAGE_MIN_VIDEOS}本以上）")

    # ---- 新作ウォッチ（2026-11-19）---------------------------------------
    # 発売から60日以内の新作だけのランキング。中身と「新作」の決め方は
    # scripts/new_watch.py の頭に書いてある。
    import new_watch
    _gd_all = read_json(DATA / "game_days.json", {}) or {}
    _first = {}
    for _day in sorted(_gd_all):
        for _gname in _gd_all[_day]:
            _first.setdefault(_gname, _day)
    _nw_html, _nw_new, _nw_soon = new_watch.page_html(
        rows, today(), "../", _slugs_live, _first, payload.get("range") or "",
        # 店へのリンク（2026-11-27）。ゲーム別ページと同じく Amazon も出す（force_amazon）
        links=lambda r: store_links(r.get("game"), plats.get(r.get("canonical") or r.get("game")),
                                    cfg, force_amazon=True))
    render("new/index.html",
           {"mode": "page", "date": today(), "subtitle": "新作ウォッチ",
            "generated": payload["generated"],
            "meta_title": "新作ウォッチ ── 配信されている新作ゲームのランキング ｜ ハヤリゲー",
            "meta_og": "新作ウォッチ ── いま配信されている新作ゲーム",
            "meta_desc": "発売から60日以内の新作ゲームだけを、VTuber・ゲーム実況者の"
                         "配信チャンネル数の多い順に並べています。毎日更新。",
            "page_body": _nw_html,
            # ★2026-12-31: 自動のランキングだけのページなので検索には出さない（AdSense の見直し）
            "noindex": True}, 1)
    log(f"新作ウォッチ: 発売後 {len(_nw_new)} 本 ／ 発売前 {len(_nw_soon)} 本")
    # 朝の窓と steam_media.py（紹介ツイートの画像の候補）が読む（2026-11-19）
    _ld = read_json(SITE / "leads.json", {}) or {}
    _ld["新作ウォッチ"] = {
        "発売後": [{"game": r["game"], "channels": r.get("channels"),
                    "発売日": r["_rel"].isoformat() if r.get("_rel") else None}
                   for r in _nw_new[:15]],
        "発売前": [{"game": r["game"], "channels": r.get("channels"),
                    "発売日": r["_rel"].isoformat() if r.get("_rel") else "未発売"}
                   for r in _nw_soon[:5]]}
    write_json(SITE / "leads.json", _ld)

    # ---- ★使われなくなったゲームページを消す（2026-10-31）--------------
    #
    # 条件を厳しくしても、**前に作ったHTMLは site/g/ に残ったまま**で、
    # 公開され続ける。それでは薄いページを減らしたことにならない。
    #
    # 消すのは site/g/ の直下のフォルダだけ。今回作った住所の一覧に
    # 無いものを畳む。**`made` が 0 のときは何もしない**
    # （作りそこねた回に全部消してしまわないための保険）。
    #
    # ※ URLの台帳（game_slugs.json）からは消さない。**一度決めた住所は
    #   変えない**ので、本数が増えて線を越えた日に、同じURLで戻ってくる。
    if made:
        _live = {sl for _n, sl, _d in index_items}
        _gone = []
        for _d in sorted((SITE / "g").iterdir()) if (SITE / "g").is_dir() else []:
            if _d.is_dir() and _d.name not in _live:
                shutil.rmtree(_d, ignore_errors=True)
                _gone.append(_d.name)
        if _gone:
            log(f"使われなくなったゲームページを {len(_gone)} 枚畳みました"
                f"（本数が増えれば同じURLで戻ります）")

    # ---- /d/ と /w/ の入口 ----------------------------------------------
    # 記録は /d/2026-09-24/ に、まとめは /w/2026-09-14/ に置いてあるが、
    # 親の /d/ と /w/ には何も無かった。人がURLを削って試すこともあるし、
    # 検索エンジンは親の階層をたどりに来る。そこが404を返していた。
    # 中身のある一覧（/archive/ と /matome/）へ送る。
    # 検索結果には出さない（そこに出すべきは送り先のほうなので）。
    for src, dst, name in (("d", "archive", "日ごとの記録"),
                           ("w", "matome", "週・月のまとめ")):
        to = f"{site_url}/{dst}/" if site_url else f"/{dst}/"
        d = SITE / src
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(
            f'<!doctype html><html lang="ja"><head><meta charset="utf-8">'
            f'<meta name="robots" content="noindex">'
            f'<link rel="canonical" href="{to}">'
            f'<meta http-equiv="refresh" content="0; url={to}">'
            f'<title>{name}｜ハヤリゲー</title></head>'
            f'<body><p><a href="{to}">{name}の一覧へ</a></p></body></html>\n',
            encoding="utf-8")

    # ---- RSS -----------------------------------------------------------
    if site_url:
        rss_xml(site_url, specials)

    # ---- sitemap.xml ---------------------------------------------------
    # 日付ごとの記録は日が経つほど増える資産だが、たどり着く道が
    # トップからのリンクしかない。存在をまとめて知らせる。
    if site_url:
        urls = [(f"{site_url}/", "daily", "1.0"),
                (f"{site_url}/about/", "monthly", "0.5"),
                (f"{site_url}/privacy/", "yearly", "0.3"),
                (f"{site_url}/terms/", "yearly", "0.3"),
                (f"{site_url}/archive/", "daily", "0.6"),
                (f"{site_url}/matome/", "weekly", "0.8"),
                (f"{site_url}/next/", "daily", "0.7")]
        urls += [(f"{site_url}/{x['slug']}/{x['key']}/", "monthly", "0.7")
                 for x in specials]
        # 記録のページ（/d/）は載せない（2026-12-31。週まとめにコラムを載せて、そちらを出す）
        # ゲーム別ページ。日本語のURLはそのままだと読めないので符号化する
        urls += [(f"{site_url}/g/", "weekly", "0.7")]
        urls += [(f"{site_url}/g/{quote(sl)}/", "weekly", "0.6")
                 for _n, sl, _d in index_items if sl in indexed_slugs]   # noindex のページは載せない（2026-11-27）
        body = "".join(
            f"<url><loc>{u}</loc><changefreq>{f}</changefreq><priority>{pr}</priority></url>"
            for u, f, pr in urls)
        (SITE / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + body + "</urlset>", encoding="utf-8")
        # robots.txt の Sitemap 行は、毎回いまの住所で書き直す。
        # 「無いときだけ足す」にしていたため、独自ドメインに移したあとも
        # 古いURLが残っていた（2026-09-21に気づいた）。
        rb = SITE / "robots.txt"
        txt = rb.read_text(encoding="utf-8") if rb.exists() else "User-agent: *\nAllow: /\n"
        keep = [ln for ln in txt.splitlines() if not ln.startswith("Sitemap:")]
        # tweet.txt はXに貼る文の置き場。読み物ではないので検索には出さない。
        if not any(ln.strip() == "Disallow: /tweet.txt" for ln in keep):
            for i, ln in enumerate(keep):
                if ln.startswith("Disallow: /admin/"):
                    keep.insert(i + 1, "Disallow: /tweet.txt")
                    break
            else:
                keep.append("Disallow: /tweet.txt")
        rb.write_text("\n".join(keep).rstrip()
                      + f"\n\nSitemap: {site_url}/sitemap.xml\n", encoding="utf-8")
        log(f"sitemap.xml を書き出しました（{len(urls)} ページ）")

    # ---- ads.txt（AdSenseのサイトIDを入れたときだけ出す） ----
    at, atp = ads_txt(cfg), SITE / "ads.txt"
    if at:
        if not atp.exists() or atp.read_text(encoding="utf-8") != at:
            atp.write_text(at, encoding="utf-8")
            log("ads.txt を書き出しました（AdSenseの広告枠の持ち主を宣言するファイル）")
    elif atp.exists():
        atp.unlink()
        log("ads.txt を消しました（site_config.json の adsense_pub_id が空です）")
    if ads_mode(cfg) == ADS_ON and not at:
        log("広告を『掲載中』にしていますが、adsense_pub_id が空なので "
            "ads.txt が出ません（data/site_config.json）")

    # YouTubeの規約で、配信タイトルなどを持てるのは30日まで
    purge_old(site_url)

    log(f"サイトを書き出しました: {len(rows)} タイトル / 急上昇 {len(rising)} 件 "
        f"/ 確認待ち {len(unknown)} 件 / 見落とし候補 {len(misses)} 件")
    log(f"アーカイブ: {len(archive)} 日分（site/d/{today()}/ に本日分を保存）")


if __name__ == "__main__":
    main()
