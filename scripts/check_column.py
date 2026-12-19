#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""コラムの品質チェック。

このサイトで一番読まれる部分なので、機械で守れるところは機械で守る。
ここを通らなかったコラムは、サイトに出ない（その日はコラム無しになる）。
出さない日があるのは失敗ではない。書くことが無い日に無理に書くほうが失敗。

単体でも動く:  python scripts/check_column.py data/columns/2026-08-27.json
"""
import json
import re
import sys
from pathlib import Path

# 記録ページの置き場所。「初めて」を確かめるのに使う。
SITE_D = Path(__file__).resolve().parent.parent / "site" / "d"
# 集めた配信そのもの。見出しに付けた企画のタグが実在するかを確かめるのに使う。
DATA = Path(__file__).resolve().parent.parent / "data"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import FRAMES as _FRAMES, X_HANDLE_RE as _X_HANDLE_RE, tail_emoji as _tail_emoji  # noqa: E402

# 「当サイトの集計に入ったのは今日が初めて」と書いてよいのは、
# 本当に過去1日も出ていないときだけ。
# 2026-09-12に、直近3日ぶんしか見ずに How to Fish を「初めて」と書いて間違えた。
# 実際には 8/26・8/27・8/28・9/1・9/6 にも入っていた。
# 人が数え忘れる種類の間違いなので、機械で確かめる。
FIRST_RE = re.compile(
    r"(当サイト|集計|ランキング)[^。]{0,40}?(初めて|初登場|今回が初)"
    r"|(初めて|初登場|今回が初)[^。]{0,40}?(集計|ランキング)")


# 出典の見せ方（2026-10-16 たろちんさん）。EDITORIAL.md 5章
# 「出典の見せ方 ── 毎日・週・月のすべてに共通」に決まりがある。
#
#   ✗ 公式サイトは、…と説明している。
#   ○ シリーズの象徴である鞭のアクションがさらに進化し、…している。
#
# 引用元を主語にした文を作ると、**肝心のゲームの話が後ろにずれて、
# 紹介文ではなく報告書の口調になる。** 2026-10-16のコラムを直したら、
# 内容を減らさずに414字→364字（50字減）になった。
#
# ★**1つなら出さない。** 「誰が言ったか」が中身になる文は正しい書き方で
#   （引用型の見出しを本文で受けるときなど）、そこまで止めると書けなくなる。
#   2つ以上並んだら、それは口調の問題。
SRC_END_RE = re.compile(
    r"(?:と(?:説明|紹介|記載|明記)している|と書(?:いている|かれている)|"
    r"と(?:ある|されている)|によると)[。、]")
# 本文に出典の名前が何度も出てくるのも同じ症状。URLは sources に入っている。
SRC_NAME_RE = re.compile(
    r"公式サイト|公式ページ|ストアページ|Steam|4Gamer|AUTOMATON|ファミ通|"
    r"電ファミ|プレスリリース|ねとらぼ|Game\*Spark")


def _today():
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d")


def seen_days(game, before):
    """そのゲームがランキングに入った日を古い順に返す（before より前だけ）。

    記録ページに埋め込んである当日ぶんのデータを読む。30日を過ぎた日でも
    ゲーム名と件数は残っているので、全期間を数えられる。
    """
    out = []
    if not game or not SITE_D.is_dir():
        return out
    for d in sorted(SITE_D.iterdir()):
        if not d.is_dir() or (before and d.name >= before):
            continue
        f = d / "index.html"
        if not f.is_file():
            continue
        try:
            h = f.read_text(encoding="utf-8")
            i = h.index("const DATA = ") + len("const DATA = ")
            obj, _ = json.JSONDecoder().raw_decode(h[i:])
        except (ValueError, OSError):
            continue
        if any(r.get("game") == game for r in (obj.get("ranking") or [])):
            out.append(d.name)
    return out

# 裏が取れていないことを、取れているように見せてしまう言い回し。
# 「〜という事実」だけを書くルールを、言葉のレベルで縛る。
#
# ★2026-11-12に2つに割った。**ここに残したのは「不合格にする」ものだけ。**
#
#   それまでは `だろう` `かもしれない` `らしい。` `が話題` `という声も` まで
#   ここに入っていて、**書いた瞬間にコラムがサイトに出なくなっていた。**
#   ところが EDITORIAL.md のほうは
#     11-04（5章C）「推測だと分かる形で書く ── 〜かもしれない／〜のだろう／〜らしい」
#     11-08（5章E・F）「好評・不評・賛否両論は書いてよい」「〜が話題に、とぼかす」
#     11-12（5章G）「ユーザーの声を軸に書く」
#   と、たろちんさんが3回かけて広げていた。**決まりは広がったのに、
#   機械のほうが10月29日のまま弾いていた。** 11月のコラムを数えたら、
#   この言い回しを使った日は1日も無い。使えなかったから。
#
# 残したのは**伝聞の受け身**（誰が思っているのか分からない形）と、うわさ。
# これは「書き手の推測だと分かる形」ではなく、**推測をよその誰かの見立てに
# 見せる形**なので、いまも事実のふりになる。
HEDGE = [
    "と思われる", "と見られる", "とみられる", "considered", "推測",
    "うわさ", "噂", "とされる",
]

# 書き手の推測だと分かる形（5章C）。**使ってよい。** ただし1本に2〜3文まで
# という決まりなので、3つを超えたら知らせる（不合格にはしない）。
GUESS_OK = [
    "だろう", "かもしれない", "のようだ", "らしい。", "おそらく",
    "ではないだろうか",
]

# 評判の言い回し（5章E・F・G）。**声を読んだうえでなら使ってよい。**
# 読んだ印が JSON の `声` 欄。欄が無いのに使っていたら知らせる（不合格にはしない）。
BUZZ = [
    "話題を呼んで", "が話題", "注目を集めて", "盛り上がりを見せて",
    "人気が高まって", "という声も",
]

# 出典に使ってはいけない場所。まとめサイトは話題の当たりをつけるためだけに使い、
# 根拠には必ず一次ソース（公式・ゲームメディア・実際の配信）を当てる。
BAD_SOURCE = [
    "matome", "blog.livedoor", "2ch", "5ch", "openwork", "togetter",
    "hatenablog", "note.com/", "wikiwiki", "seesaa", "fc2", "ameblo",
    "search.yahoo.co.jp/realtime", "vtuber-matome", "vtubermatome",
]


def is_bad_source(u):
    """出典のURLが BAD_SOURCE に当たるか。

    記事IDのような長い英数字の並びは外してから見る。Yahoo!ニュースの
    記事ID「…afd32fc2955…」に「fc2」が入っていて、まとめ扱いされ
    週まとめがサイトに載らなかった（2026-12-14）。
    """
    x = re.sub(r"[0-9a-z]{16,}", "", u.lower())
    return any(ng in x for ng in BAD_SOURCE)

MIN_BODY, MAX_BODY = 120, 480
# 「今日の見どころ」（notes）。急上昇のカードの上に並ぶ短い行。
# 長くすると、そこだけで読み終わってしまってカードを見なくなる。
# 1行で1つのことだけ書く長さに抑える（2026-09-26）。
NOTES_MAX, MIN_NOTE, MAX_NOTE = 4, 12, 80


# 見出しの先頭に付ける企画のタグ。「#タグ名」でも「『#タグ名』」でも拾う。
HEAD_TAG = re.compile(r"^[「『【]?\s*[#＃]([^\s　」』】#＃]{2,40})\s*[」』】]?[\s　]*")


def head_tag(head):
    """見出しの先頭の「#タグ名」を (タグ, 残りの見出し) に分ける。

    （2026-10-04 たろちんさんと決めました）
    企画・大会の回は、見出しの頭に「#マイクラ肝試し2026」のように付けます。
    Xの投稿文にはこの見出しがそのまま載るので、**そこでハッシュタグとして効く**。
    タグを追っている人の目に入るのがねらいで、同時に読む人にも
    何の企画の話かがすぐ伝わります。
    """
    m = HEAD_TAG.match(str(head or ""))
    return (m.group(1), head[m.end():].strip()) if m else ("", str(head or "").strip())


def tag_check(tag, day):
    """そのタグが、その日の配信タイトルで本当に使われているかを数える。

    **思い出して書いたタグは、たいてい少し違う。** 年号が違う、「！」が余る、
    略されている。少し違うだけで、Xでは誰も居ないタグに投稿することになり、
    付けないより悪い。そこで**その日集めたタイトルの中に実際にあるか**を見る。

    data/daily/ は直近30日ぶんしか残らないので、その日のファイルが無ければ
    何も言わない（古いコラムを後から確かめ直すときに、嘘の警告を出さないため）。
    """
    f = DATA / "daily" / f"{day}.json"
    if not f.is_file():
        return []
    try:
        vids = (json.loads(f.read_text(encoding="utf-8")) or {}).get("videos") or []
    except (ValueError, OSError):
        return []
    low = tag.lower()
    chans = {v.get("channel") for v in vids if low in str(v.get("title", "")).lower()}
    if not chans:
        return [f"「#{tag}」は、その日の配信タイトルに1件も出てきません。"
                "綴りを配信タイトルからそのまま写してください"
                "（居ないタグに投稿すると、付けないより悪くなります）"]
    if len(chans) < 2:
        return [f"「#{tag}」を使っているのは {len(chans)} チャンネルだけです。"
                "企画のタグとして正しいか、配信タイトルで確かめてください"]
    return []


# ------------------------------------------------------------ 見出しの形
# なぜ要るか（2026-10-08 たろちんさん）
#
#   > 「圧縮型」と「落差型」は型としてはいいけど、例として出しているものが
#   > 単純に面白くない。理由としてはワードチョイスが硬すぎて
#   > せっかくの面白さが消えている。構文や文体のせいかもしれない。
#
# 42本を数えたら、**38本（90%）が「A、B」の対句**だった。
# 口語の縮約は9%、読者への話しかけは4%で、その4%は両方たろちんさんの指定。
# **こちらが自分で出したものは0本。** 知らないのではなく、毎朝まっさらな状態から
# 同じ安全な形に落ちている。朝の窓は前日に何を書いたかを知らないので、
# **直近の見出しを並べて見せるのが、いちばん効く手当てになる。**
# 「てる」「てた」だけを見ると、『建てる』『捨てた』のような普通の動詞まで
# 口語と数えてしまう（2026-10-08に「まず工場を建てる」で出た）。
# 縮約だと言い切れる形だけを見る。拾い逃しは害にならないが、
# **札が嘘をつくのは害になる。**
SHUKU = re.compile(r"って[たるん]|んでる|んでた|じゃ|ちゃ|とか|っぽい|すぎ|なきゃ|ねえ|やべ")
YOBI = re.compile(r"[?？]$|[のねよなぞ]$|んだ$|かも$|でしょ$")
IIKIRI = re.compile(r"(う|く|ぐ|す|つ|ぬ|ぶ|む|る|た|だ|ない|ます|ません)$")


def head_shape(head):
    """見出しの文の形を、短い札にする。中身の良し悪しは見ない。"""
    _, body = head_tag(str(head or ""))
    f = []
    f.append("対句" if "、" in body else "一文")
    if re.search(r"[「『]", body):
        f.append("引用")
    if YOBI.search(body):
        f.append("話しかけ")
    elif IIKIRI.search(body):
        f.append("言い切り")
    else:
        f.append("体言止め")
    if SHUKU.search(body):
        f.append("口語")
    return "＋".join(f)


def recent_heads(day, n=5):
    """直近の見出しを (日付, 見出し, 形) で返す。その日より前だけ。"""
    out = []
    d = DATA / "columns"
    for f in sorted(d.glob("2026-*.json"), reverse=True) if d.is_dir() else []:
        if f.stem >= str(day):
            continue
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        h = str(c.get("headline") or "").strip()
        if h:
            out.append((f.stem, h, head_shape(h)))
        if len(out) >= n:
            break
    return out


# ★2026-12-17 たろちんさん: 見出しの「形」が続くのは問題ではない。
#   > 適切なボキャブラリーを選択できていれば形自体は被っていてもいいし、
#   > メディアごとの特色ってむしろそういう文体が統一されているところにある
#   なので形の ⚠️ はやめて、**同じ言葉（決まり文句）を直近の見出しで使い回していないか**を見る。
#   形の札（head_shape）は直近の見出しを並べるときの目安としてだけ残す。
HEAD_WORD = re.compile(r"[一-龥々]{2,}|[ァ-ヴー]{3,}|[A-Za-z]{3,}")
# どの日にも出てきて当たり前の語と、ゲームの種類・事実を言う語。使い回しとは数えない
# （「ホラー」「無料」はそのゲームを言うのに要る。見たいのは「ワンオペ」「スローライフ」のような決まり文句）
HEAD_WORD_SKIP = {"配信", "配信者", "ゲーム", "プレイ", "みんな", "新作", "無料", "協力", "対戦", "発売",
                  "ホラー", "アクション", "シミュレーション", "パズル", "ローグライク", "サバイバル",
                  "RPG", "FPS", "TPS", "MMO", "DLC", "スマホ"}


def head_words(head):
    """見出しの中の、漢字2字以上・カタカナ3字以上・英字3字以上の語。
    「」『』の中（配信者の言葉の引用）は数えない。"""
    _, body = head_tag(str(head or ""))
    body = re.sub(r"[「『][^」』]*[」』]", "", body)
    return set(HEAD_WORD.findall(body)) - HEAD_WORD_SKIP


SHOW_WORD_REPEAT = False


def shape_check(head, day):
    """直近7日の見出しと同じ言葉を使い回していないかを見る（関数の名前は昔のまま）。
    11/19〜12/18 の30本で試して、引っかかったのは「ワンオペ」「スローライフ」「新作」「無料」の4回。"""
    # ★2026-12-19 たろちんさん: 言葉の使い回しも ⚠️ にしない。
    #   > 同じ決まり文句でも適切な語彙なら別にいい。「スローライフ」はむしろ一言でジャンルが伝わる
    #   合う言葉かどうかは機械では決められないので、直近の見出しを並べて見せる（head_history）だけにする。
    #   下は残しておく（使うときは SHOW_WORD_REPEAT = True）。
    if not SHOW_WORD_REPEAT or not head or not day:
        return []
    mine = head_words(head)
    out = []
    for d, h, _ in recent_heads(day, n=7):
        same = sorted(mine & head_words(h))
        if same:
            out.append(f"見出しの「{'」「'.join(same)}」が、{d[5:]} の見出し「{h}」でも使われています。"
                       "その日のゲームならではの言葉に換えられないか見てください（そのゲームを言うのにいちばん合う言葉なら、そのままでよい）")
    return out


def word_fix_check(text):
    """data/columns/言い換え.json に当たる言葉があれば知らせる（不合格にはしない）。"""
    try:
        t = json.loads((DATA / "columns" / "言い換え.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for r in t.get("表") or []:
        try:
            ms = [m.group(0) for m in re.finditer(r["✗"], text)]
        except (re.error, KeyError):
            continue
        if not ms or any(w in text for w in (r.get("ok_if") or [])):
            continue
        out.append(f"「{ms[0]}」と書いています（{len(ms)}か所）。「{r.get('○', '')}」にしてください。"
                   f"なぜ: {r.get('なぜ', '')}（data/columns/言い換え.json）")
    return out


def voice_words(col):
    """JSON の `声` 欄に書き残した「そのまま使った言葉」を返す（5章G）。"""
    v = (col or {}).get("声") if isinstance(col, dict) else None
    if not isinstance(v, dict):
        return {}
    out = {}
    for w in (v.get("そのまま使った言葉") or []):
        if isinstance(w, dict) and str(w.get("言葉") or "").strip():
            out[str(w["言葉"]).strip()] = str(w.get("出どころ") or "")
    return out


def quote_check(head, day, col=None):
    """見出しの鍵括弧の中が、その日の配信タイトルに実在するかを見る。

    ★2026-11-12: 配信タイトルに無くても、**JSON の `声` 欄に書き残してあれば通す。**
    Xの投稿やSteamのレビューから取った言葉は、配信タイトルには無くて当たり前なので。
    見ているのは今までと同じ「その字が本当に誰かの言葉として在るか」だけ。

    **チャンネル数は条件にしない**（2026-10-08 たろちんさん）。

      > 多数派の凡庸なコメント、フレーズよりもむしろ
      > 12人中1人のパンチラインを引用するほうが強い

    だから数では測らない。見るのは「その字が本当に在るか」だけ。
    在れば誰の言葉かを出して、本文で明かせるようにする。
    """
    _, body = head_tag(str(head or ""))
    qs = [q for q in re.findall(r"[「『]([^」』]{3,40})[」』]", body)]
    if not qs or not day:
        return [], []
    f = DATA / "daily" / f"{day}.json"
    if not f.exists():
        return [], []
    try:
        vids = (json.loads(f.read_text(encoding="utf-8")) or {}).get("videos", [])
    except (ValueError, OSError):
        return [], []
    warn, note = [], []
    voices = voice_words(col)
    for q in qs:
        hit = [v for v in vids if q in str(v.get("title") or "")]
        vhit = [(w, src) for w, src in voices.items() if q in w or w in q]
        if not hit and vhit:
            note.append(f"「{q}」は `声` 欄にあります（出どころ: {vhit[0][1] or '書いていません'}）")
            continue
        if hit:
            chs = sorted({str(v.get("channel") or "") for v in hit})
            note.append(f"「{q}」は{chs[0]}さんの題にあります"
                        + (f"（ほか{len(chs) - 1}チャンネルも同じ字）" if len(chs) > 1 else "")
                        + "。本文で誰の言葉か分かるように書いてください")
        else:
            warn.append(f"見出しの「{q}」が、その日の配信タイトルに見つかりません。"
                        "引用のつもりなら綴りを確かめてください。"
                        "Xの投稿やSteamのレビューから取った言葉なら、"
                        "JSONの `声` 欄の「そのまま使った言葉」に書いてください（5章G）。"
                        "ネタ（ミーム）として使っているなら、"
                        "その土台になる事実が本文にあるか確かめてください")
    return warn, note


def style(col, day=""):
    """書き方の注意を返す。**これがあってもサイトには出す。**

    validate() のほうは「出してはいけない」ものだけを見ている（裏取り・出典・
    リンクの正しさ）。見出しの長さのような書き方の話でその日のコラムが
    まるごと消えるのは、直したい問題よりも大きな損になる。
    だから警告として分け、書いている最中に気づける形にしてある。
    """
    if not isinstance(col, dict):
        return []
    out = []
    # 見出しは短いキャッチコピー。説明の一文になっていると、
    # Xの画像で2〜3行を食いつぶして本文が小さくなる。
    head = str(col.get("headline", "")).strip()
    if head:
        # 先頭の「#タグ名」は見出しの本体ではないので、長さに数えない。
        # 「上限を30字から45字に上げる」ではなく**タグのぶんだけ外す**形にしてある。
        # 上げてしまうと、タグが無い日まで長い見出しが通るようになる（2026-10-04）。
        tag, body = head_tag(head)
        if not (8 <= len(body) <= 30):
            out.append(f"見出しが {len(body)} 字です（8〜30字のキャッチコピーにしてください）"
                       + ("。先頭の「#タグ」は数えていません" if tag else ""))
        if head.endswith("。"):
            out.append("見出しが説明の一文になっています。句点で終わらない短い言葉にしてください")
        # ゲーム名の重複はタグを外した本体だけで見る。企画のタグには
        # 「#マイクラ肝試し2026」のようにゲーム名が入っていることがあり、
        # それは企画の正式な名前なので直す必要がない。
        game = str(col.get("game", "")).strip()
        if game and game in body:
            out.append(f"見出しにゲーム名が入っています（「{game}」）。"
                       "見出しのすぐ上にゲーム名が大きく出るので、重ねないでください")
        if tag:
            out += tag_check(tag, day or str(col.get("date", "")) or _today())
        _day = day or str(col.get("date", "")) or _today()
        out += shape_check(head, _day)
        out += quote_check(head, _day, col)[0]

    # 「初めて」と書いているなら、本当に初めてかを数えて確かめる。
    # 書いていない日は記録ページを読みに行かないので、普段の負担はない。
    text = str(col.get("body", "")) + " " + str(col.get("headline", ""))
    if FIRST_RE.search(text):
        # day はコラムの日付（ファイル名から取る）。その日より前だけを数える。
        # ここを空にすると当日の記録ページまで数えてしまい、本当に初めての
        # ゲームを「前にも出ている」と誤って弾いてしまう。
        days = seen_days(str(col.get("game", "")).strip(),
                         day or str(col.get("date", "")) or _today())
        if days:
            # ここは「間違い」と断定しない。「昨日が初めて」のように、
            # 過去に出ていても正しい書き方があるため。事実だけを出して、
            # 書いた本人に確かめさせる。
            last = f"{int(days[-1][5:7])}月{int(days[-1][8:10])}日"
            first = f"{int(days[0][5:7])}月{int(days[0][8:10])}日"
            out.append(
                f"「初めて」と書いています。このゲームがランキングに入った日は"
                f"{first}が最初で、直近は{last}、全部で{len(days)}日あります。"
                "書いた内容と合っているか確かめてください"
                "（本当に今日が初めてなら、この行は出ません）")

    # ---- 出典の見せ方（2026-10-16 たろちんさん）
    body = str(col.get("body", ""))
    ends = SRC_END_RE.findall(body)
    if len(ends) >= 2:
        out.append(
            f"「{'」「'.join(sorted(set(x.rstrip('。、') for x in ends)))}」"
            f"で終わる文が{len(ends)}つあります。"
            "引用元を主語にすると、ゲームの話が後ろにずれて報告書の口調になります。"
            "公式サイトやSteamの文は地の文に直して、"
            "出典は sources のURLに任せてください（EDITORIAL.md 5章）")
    names = SRC_NAME_RE.findall(body)
    if len(names) >= 3:
        out.append(
            f"本文に出典の名前が{len(names)}回出ています"
            f"（{'・'.join(sorted(set(names)))}）。"
            "多くて2つまで。3つ以上要るなら、それは sources の仕事です"
            "（EDITORIAL.md 5章）")

    # ---- 推測と評判の言い回し（2026-11-12。不合格にはしない）
    _all = body + " " + str(col.get("headline", "")) + " " + \
        " ".join(str(n) for n in (col.get("notes") or []))
    g = [w for w in GUESS_OK if w in _all]
    n_guess = sum(_all.count(w) for w in GUESS_OK)
    if n_guess > 3:
        out.append(
            f"書き手の推測の言い回しが{n_guess}か所あります（{'・'.join(g)}）。"
            "1本に2〜3文までが決まりです（EDITORIAL.md 5章C）。"
            "言い切れるところは言い切ってください")
    # ---- 言い換え表（2026-12-19 たろちんさん）
    # 「その言葉遣いは違和感ある」と直された言葉を、毎日コツコツ外していく。
    # EDITORIAL.md に1行ずつ足すと長くなるので、言葉の直しは表にして機械で見る。
    out += word_fix_check(_all)
    b = [w for w in BUZZ if w in _all]
    if b and not isinstance(col.get("声"), dict):
        out.append(
            f"評判の言い回しがあります（{'・'.join(b)}）。"
            "X・Steamのレビュー・コメント欄の声を読んだうえで書いたなら、"
            "JSONに `声` 欄を足して、何を読んだかを残してください（EDITORIAL.md 5章G）。"
            "読んでいないなら、この言い回しは使えません")

    # ---- `声` の形（2026-11-12）
    v = col.get("声")
    if v is not None:
        if not isinstance(v, dict):
            out.append("`声` は {\"出どころ\": [...], \"そのまま使った言葉\": [...]} "
                       "の形にしてください（EDITORIAL.md 7-1-2章）")
        else:
            if not v.get("出どころ"):
                out.append("`声` に「出どころ」がありません。"
                           "何を読んだか（X(Grok)・Steamレビュー・コメント欄）を書いてください")
            for w in (v.get("そのまま使った言葉") or []):
                if not isinstance(w, dict) or not str(w.get("言葉") or "").strip():
                    out.append("`声` の「そのまま使った言葉」は "
                               "{\"言葉\": \"…\", \"出どころ\": \"X\"} の形にしてください")
                    break

    # 「直し」の形（2026-10-17 追加）。**警告であって不合格ではない。**
    # あれはリポジトリの中だけの覚え書きで、読者には出ない。
    # 形が崩れていてもコラムは出してよい（validate() ではなくこちら）。
    try:
        from column_fixes import check as _fix_check
        out += _fix_check(col)
    except ImportError:
        pass
    return out


def info(col, day=""):
    """止めるほどではないが、書く前に知っておきたいこと。

    いまのところ1つだけ。そのゲームが過去に何日ランキングに入っていたか。
    本文を「どんなゲームか」から始めるか「何が起きたか」から始めるかは、
    読者がそのゲームを知っているかで決まる（EDITORIAL.md 5章）。
    その判断材料になる。
    """
    if not isinstance(col, dict):
        return []
    game = str(col.get("game", "")).strip()
    days = seen_days(game, day or str(col.get("date", "")) or _today())
    _day = day or str(col.get("date", "")) or _today()
    # 見出しの手当て（直近の見出し・引用の裏取り）は、**初登場の日にも必ず出す。**
    # 初登場の日はいちばん形が固まりやすいのに、ここで早く返していたため
    # 出ていなかった（2026-10-08）。
    # 公式Xは、公式サイトかストアのページから**リンクされているもの**だけ（2026-11-19）
    remind = []
    hs = [str(x).strip().lstrip("@＠") for x in
          (col.get("公式X") if isinstance(col.get("公式X"), list) else [col.get("公式X")])
          if x]
    if hs:
        remind.append("公式X: " + " ".join("@" + h for h in hs)
                      + " … 公式サイト・Steamのページのリンクか、ニュース記事（開発元のアカウントとして紹介・"
                      "告知ツイートの埋め込み）で確かめましたか。名前の似た非公式アカウントに届くと、取り返しがつきません")
    if not _tail_emoji(col):
        remind.append("絵文字 … 投稿文の本文の最後に1つ付けられます（\"絵文字\": \"🎨\" の形。ゲームに合うものが"
                      "思いついたら。2026-11-25 たろちんさん）")
    if str(col.get("枠") or "").strip() == "推し":
        remind.append("枠「推し」… 推す理由は事実で書く。「流行る」「ヒット確実」と言い切らない"
                      "（EDITORIAL.md 5章H）。配信者の動きの根拠を最低1つ本文に入れる")
    tail = remind + (past_columns(col.get("game"), _day)
            + tag_hint(col, _day)
            + quote_check(str(col.get("headline") or ""), _day, col)[1]
            + head_history(_day))
    if not days:
        return [f"「{game}」が当サイトのランキングに入るのは今日が初めてです。"
                "読者も知らない可能性が高いので、どんなゲームかの説明から始めるのが無難です"
                ] + tail
    first = f"{int(days[0][5:7])}月{int(days[0][8:10])}日"
    if len(days) <= 3:
        add = "まだ数日しか出ていません。どんなゲームかの説明から始めるのが無難です"
    elif len(days) >= 10:
        add = "常連です。読者も知っている前提で、何が起きたかから書き始めてよいです"
    else:
        add = "ときどき出てきます。どちらから書くかは中身で決めてください"
    return [f"「{game}」は過去{len(days)}日ランキングに入っています"
            f"（最初は{first}）。{add}"] + tail


def past_columns(game, day):
    """**同じゲームを前にもコラムの主役にしていないか。**

    なぜ要るか（2026-10-13 たろちんさん）
    ------------------------------------
        > このゲームの場合は「ラーメン屋の経営シム」という点が魅力であり、
        > **先月末もコラムに取り上げていたけどまた盛り上がりがきている**
        > という点のほうが重要かなと自分は思った

    10月13日の『Japanese Ramen Simulator』は、**9月28日にも主役にしていた**
    （見出し「発売の3日前から、厨房はもう回っていた」）。
    朝の窓はそれを知らないまま10本の見出しを作り、**10本とも
    「ワンオペか4人か」という、その日の題の割れ方だけ**を見ていた。

    `info()` は「過去何日ランキングに入っていたか」は出していたが、
    **「前にも書いたか」は出していなかった。** 一度書いたゲームが戻ってくるのは
    それ自体が出来事なので、必ず出す。
    """
    game = str(game or "").strip()
    if not game:
        return []
    from datetime import datetime
    out = []
    for f in sorted((DATA / "columns").glob("*.json")):
        if f.stem >= str(day):
            continue
        try:
            c = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(c, dict) or str(c.get("game", "")).strip() != game:
            continue
        out.append((f.stem, str(c.get("headline") or "")))
    if not out:
        return []
    lines = [f"⚠️ 「{game}」は**前にもコラムの主役にしています**"
             f"（{len(out)}回）。**戻ってきたこと自体が今日の材料**です。"
             "前の回と同じ角度で書かないこと"]
    for d, h in out[-3:]:
        lines.append(f"      {d} 「{h}」")
    if len(out) >= 1:
        gap = (datetime.strptime(str(day), "%Y-%m-%d")
               - datetime.strptime(out[-1][0], "%Y-%m-%d")).days
        lines.append(f"      前回から {gap}日。"
                     "「一度落ち着いたものが戻ってきた」と書けるかを確かめる")
    return lines


def head_history(day):
    """直近5日の見出しを並べる。**毎回必ず出す。**

    朝の窓は前の日に何を書いたかを知らない。だから見本も注意書きも無しで
    毎日書くと、同じ形に戻る（42本で90%が「A、B」になっていた）。
    **並べて見せるだけで、少なくとも「また同じだ」には気づける。**
    """
    rec = recent_heads(day)
    if not rec:
        return []
    out = ["直近の見出し:"]
    for d, h, sh in rec:
        out.append(f"      {d[5:]} {h}")
    out.append("      （参考。形や言葉がそろうのは構わない。その日のゲームにいちばん合う言葉を選ぶ）")
    return out


# 一般語のタグ。企画の名前ではないので、見出しに付けても意味がない。
TAG_SKIP = {"vtuber", "新人vtuber", "個人勢", "ゲーム実況", "ゲーム配信", "切り抜き",
            "shorts", "live", "参加型", "視聴者参加型", "雑談", "初見歓迎", "顔出し",
            "ホロライブ", "にじさんじ", "ぶいすぽ", "ななしいんく", "pr", "ゲーム",
            "実況", "生配信", "配信", "ライブ", "歌枠", "作業用bgm"}
TAG_FIND = re.compile(r"[#＃]([^\s　#＃、。，．！？!?,.()（）\[\]【】「」『』/／|｜:：]{3,40})")


def tag_hint(col, day):
    """その日いちばん使われている企画のタグを教える（2026-10-04 たろちんさん）。

    企画・大会の回は、見出しの頭に「#タグ名」を付ける決まりにした
    （EDITORIAL.md 5章）。Xの投稿文でハッシュタグとして効かせるため。

    ただ**決まりを文章で書いただけでは、書く人が毎回思い出せない。**
    その日の配信タイトルからタグを数えて、使えるものがあるときだけ
    ここで名前を出す。綴りも実物をそのまま写したものになる。
    """
    head = str(col.get("headline", "")).strip()
    if head_tag(head)[0]:
        return []                      # もう付いている
    f = DATA / "daily" / f"{day}.json"
    if not f.is_file():
        return []
    try:
        vids = (json.loads(f.read_text(encoding="utf-8")) or {}).get("videos") or []
    except (ValueError, OSError):
        return []
    use = {}
    for v in vids:
        for t in set(TAG_FIND.findall(str(v.get("title", "")))):
            if t.lower() in TAG_SKIP:
                continue
            use.setdefault(t, set()).add(v.get("channel"))
    # 3チャンネル以上が同じタグを使っていれば、企画の可能性が高い
    top = sorted(((len(c), t) for t, c in use.items() if len(c) >= 3), reverse=True)
    if not top:
        return []
    names = "／".join(f"#{t}（{n}ch）" for n, t in top[:3])
    return ["その日よく使われていたタグ: " + names
            + "。企画の回なら、見出しの頭に「#タグ名」を付けてください"
            + "（EDITORIAL.md 5章。Xでハッシュタグとして効きます）"]


def drift_notes():
    """辞書の穴を、コラムを書く人にも見せる。

    2つある。ひとつは続編が前作と同じ行に数えられている疑い。
    もうひとつは「何人もが配信しているのに、ゲーム名と判定できていない名前」。
    後者は2026-09-20に『デスゲームの報告書』を19日間見落としていたのが
    分かって足した。管理ページを毎日開く運用になっていないので、
    コラムを書く前に必ず通るここにも出す。

    もとの説明（続編の件）:

    build_site.py が毎回調べて site/admin/unknown.json に書いている。
    ただし管理ページを毎日開く運用にはなっていないので、コラムを書く前に
    必ず通るここにも出す。順位そのものが狂っている可能性がある話なので、
    その日のコラムを書く前に気づけたほうがよい。
    """
    f = SITE_D.parent / "admin" / "unknown.json"
    if not f.is_file():
        return []
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return []
    out = []
    # 辞書に無いかもしれない新作。何人が配信しているかの多い順で上位だけ。
    for x in (d.get("unknown") or [])[:5]:
        if (x.get("channels") or 0) >= 3:
            out.append(
                f"「{x.get('guess')}」を {x.get('channels')}チャンネルが配信していますが、"
                f"ゲーム名として判定できていません（{x.get('n')}本）。"
                "ゲームなら data/aliases.json に足すと、次から数に入ります")
    for x in (d.get("drift") or []):
        out.append(
            f"「{x.get('written')}」と書いている配信者が {x.get('channels')}人／"
            f"{x.get('of')}人いますが、いまは「{x.get('game')}」として数えています。"
            "別のゲームなら data/aliases.json に足す必要があります"
            "（順位が前作と合算されています）")
    return out


def validate(col):
    """出してはいけない理由のリストを返す。空なら掲載してよい。"""
    bad = []
    if not isinstance(col, dict):
        return ["JSONの形が違います（オブジェクトではありません）"]

    for k in ("game", "headline", "body"):
        if not str(col.get(k, "")).strip():
            bad.append(f"{k} が空です")

    body = str(col.get("body", ""))
    if body and not (MIN_BODY <= len(body) <= MAX_BODY):
        bad.append(f"本文が {len(body)} 字です（{MIN_BODY}〜{MAX_BODY} 字にしてください）")

    notes = col.get("notes")
    if notes is not None:
        if not isinstance(notes, list):
            bad.append("notes はリストにしてください（[\"…\", \"…\"]）")
            notes = []
        elif len(notes) > NOTES_MAX:
            bad.append(f"notes が {len(notes)} 行あります（{NOTES_MAX} 行までにしてください）")
        for n in (notes or []):
            n = str(n)
            if not (MIN_NOTE <= len(n) <= MAX_NOTE):
                bad.append(f"notes の行が {len(n)} 字です"
                           f"（{MIN_NOTE}〜{MAX_NOTE} 字にしてください）: {n[:24]}")
    note_text = " ".join(str(n) for n in (col.get("notes") or []))

    for w in HEDGE:
        if w in body or w in note_text or w in str(col.get("headline", "")):
            bad.append(f"推測を含む言い回しがあります: 「{w}」")

    buy = col.get("buy")
    if buy is not None:
        u = str((buy or {}).get("u", ""))
        if "amazon.co.jp" not in u and "store.steampowered.com" not in u:
            bad.append(f"buy のURLはAmazonかSteamの商品ページにしてください: {u!r}")
        elif "amazon.co.jp/s?" in u or "/s?k=" in u:
            bad.append("buy に検索結果のURLは使えません。商品ページ（/dp/...）を指定してください")

    # summary（3行要約）はツイート画像に使う。無くてもよいが、
    # 入れるなら短く。長い行は画像の中で読めない。
    sm = col.get("summary")
    if sm is not None:
        if not isinstance(sm, list) or len(sm) > 3:
            bad.append("summary は3行までのリストにしてください")
        else:
            for i, line in enumerate(sm, 1):
                n = len(str(line))
                if n < 8 or n > 42:
                    bad.append(f"summary の{i}行目が {n} 字です（8〜42字にしてください）")

    # ---- 枠（2026-11-19）。JSONに書いてよい値は common.py の FRAMES のキーだけ
    fr = col.get("枠")
    if fr is not None and str(fr).strip() not in _FRAMES:
        bad.append(f"枠 は {'／'.join(_FRAMES)} のどれかにしてください"
                   f"（ふだんのコラムなら欄ごと書かない）: {fr!r}")

    # ---- 公式X（2026-11-19）。@なしのアカウント名。2つまでならリスト
    if col.get("公式X") is not None:
        v = col.get("公式X")
        vals = v if isinstance(v, list) else [v]
        if len(vals) > 2:
            bad.append("公式X は2つまでにしてください")
        for x in vals:
            h = str(x).strip().lstrip("@＠")
            if not _X_HANDLE_RE.match(h):
                bad.append(f"公式X のアカウント名の形が違います（英数字と _ で15字まで）: {x!r}")

    # ---- 絵文字（2026-11-25）。投稿文の本文の最後に付く。1つだけ。body には書かない
    if col.get("絵文字") is not None and not _tail_emoji(col):
        bad.append(f"絵文字 は絵文字1つだけにしてください（字や数字は入れない）: {col.get('絵文字')!r}")

    srcs = col.get("sources") or []
    if not srcs:
        bad.append("出典がありません。一次ソースを最低1つ付けてください")
    for s in srcs:
        u = str((s or {}).get("u", ""))
        if not re.match(r"^https?://", u):
            bad.append(f"出典のURLが不正です: {u!r}")
            continue
        if is_bad_source(u):
            bad.append(f"まとめ・二次情報を出典にしています: {u}")
    return bad


def load_valid(path, log=print):
    """検証を通ったコラムだけを返す。通らなければ None。"""
    p = Path(path)
    if not p.exists():
        return None
    try:
        col = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        log(f"コラムのJSONが壊れています（{p.name}）: {e}")
        return None
    bad = validate(col)
    if bad:
        log(f"コラムを掲載しません（{p.name}）。理由:")
        for b in bad:
            log(f"  - {b}")
        return None
    for w in style(col, p.stem):
        log(f"コラムの書き方の注意（{p.name}）: {w}")
    return col


DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def name_problem(arg):
    """ファイル名が「その日の日付」になっているかを見る（2026-10-15 追加）。

    たろちんさん ──

      > 毎朝のコラムを書く窓が「column-2026-10-15.json」といった
      > githubで読めないファイル名でコラムのファイルを出力してきた。
      > ここ数日何度かそういうことがある

    **これは「アップしづらい」だけの話ではない。** 2つ壊れる。

    1. `build_site.py` は `data/columns/<日付>.json` を**決め打ちで開く**。
       名前が違うファイルは黙って無視され、前の日のコラムがそのまま出る。
       **エラーも出ないので、見た目では気づけない。**
    2. このチェック自体が狂う。下の `day` はファイル名から取っていて、
       「初めて」の数え直しも、過去のコラム探しも、タグの実在確認も、
       全部この日付で日々のファイルを引いている。
       `column-2026-10-15` のままだと、どれも違うものを見る。

    だから警告ではなく**不合格**にする。渡す前にここで止める。
    """
    stem = Path(arg).stem
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", stem):
        return None
    m = DAY_RE.search(stem)
    fix = f"{m.group(0)}.json" if m else "（その日の日付）.json"
    return (f"ファイル名が日付だけになっていません: {Path(arg).name}"
            f" → {fix} に変えてから渡してください。"
            "サイトは data/columns/<日付>.json しか読まないので、"
            "この名前のまま上げても、その日はコラム無しになります")


def main():
    if len(sys.argv) < 2:
        print("使い方: python scripts/check_column.py <コラムのJSON>")
        return 2
    ok = True
    for arg in sys.argv[1:]:
        col = json.loads(Path(arg).read_text(encoding="utf-8"))
        day = Path(arg).stem
        bad, warn = validate(col), style(col, day)
        nm = name_problem(arg)
        if nm:
            bad = [nm] + list(bad)
            m = DAY_RE.search(day)
            if m:                      # 以降の確認は正しい日付で続ける
                day = m.group(0)
                bad = [nm] + list(validate(col))
                warn = style(col, day)
        if bad or warn:
            ok = False
            print(("❌ " if bad else "⚠️  ") + arg)
            for b in bad:
                print(f"   - {b}")
            for w in warn:
                print(f"   ※ {w}（サイトには出ますが、直したほうがよいです）")
        else:
            print(f"✅ {arg}")
        # 合否とは関係のない参考情報。書き出しをどちらから始めるかの判断に使う
        for i in info(col, day):
            print(f"   ℹ️  {i}")
    # 辞書の穴。コラムの合否とは関係ないが、順位のほうが狂っている話なので出す
    for d in drift_notes():
        print(f"🔧 {d}")
    # 文字数を数えても、サイトでどう見えるかは分からない。
    # とくに「今日の見どころ」（notes）は、急上昇のカードと並んで初めて形になる。
    print(f"👀 見え方の確認: python3 scripts/preview_column.py {sys.argv[1]}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
