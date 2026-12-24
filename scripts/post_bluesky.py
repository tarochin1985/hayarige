#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""その日のコラムと、週まとめ・月まとめを Bluesky に自動で投稿する。

    python3 scripts/post_bluesky.py --dry-run   # 送る中身を見るだけ（鍵が無くても動く）
    python3 scripts/post_bluesky.py             # 本当に投稿する

投稿するもの
------------
文   … site/tweet.txt（Xに貼るものと同じ。make_card.py が書き出す）
画像 … site/card.png（同じく make_card.py が作る）

XとBlueskyで同じ文を使う。別々に書き分けると、片方だけ直したときに
食い違うし、そもそも「その日いちばん言いたいこと」は1つしかない。

鍵の置き場所
------------
GitHubの Settings → Secrets and variables → Actions に2つ登録する。
**このプログラムは環境変数からしか読まない。ファイルには絶対に書かない。**

  BLUESKY_HANDLE        … hayarige.com のようなハンドル（@は付けない）
  BLUESKY_APP_PASSWORD  … Blueskyの「アプリパスワード」

※ **本体のパスワードは使わないこと。** Blueskyには用途ごとに作って
  いつでも取り消せる「アプリパスワード」の仕組みがある。万一もれても
  そこだけ消せばよい。本体のパスワードを入れると、もれたとき
  アカウントごと乗っ取られる。

二重投稿をどう防ぐか
--------------------
「3. 毎日の更新」は1日2回動く。素朴に書くと同じ話を2回投稿してしまう。

そこで **コラムの日付**（site/data.json の column.date）を鍵にして、
投稿済みのものを data/bluesky_posted.json に残す。この記録は
ワークフローが git に積むので、次の回でも残っている。

コラムの日付を使うのがきもで、「今日の日付」ではない。今日のコラムが
まだ無い日は、サイトは前の日のコラムを出し続ける。今日の日付で数えると、
**同じコラムを日付だけ変えて何度も投稿してしまう。**

週まとめ・月まとめ（2026-12-07 たろちんさん「週まとめ・月まとめもBlueskyに自動投稿するようにしよう」）
------------------------------------------------------------------------------
毎日のコラムのあとに、**いちばん新しい週まとめ・月まとめを1本ずつ**見る。
  文   … make_week_card.py の tweet_text（Xに貼る週まとめ・月まとめの投稿文と同じ）
  画像 … site/card_w.png・card_m.png（投稿用。サムネイル入り）が**そのまとめのもの**ならそれ。
         違えば site/w/<key>/card.png（アーカイブ。サムネイル無し）。どちらも無ければ文だけ
  鍵   … 「w/2026-11-30」「m/2026-11」。data/bluesky_posted.json の「まとめ」に残す
**期間の終わりから MATOME_DAYS 日を過ぎたものは投稿しない**（仕組みを入れた日に、
昔のまとめを全部投稿しないため。上がるのが遅れた週でも間に合うように7日）。

次に流行るかもしれないゲーム（2026-12-23 たろちんさん「これからは次に流行るかもしれないゲームの
投稿もブルースカイに自動投稿するようにしたい」）
------------------------------------------------------------------------------
data/紹介ツイート.json のうち、**紹介文（"文"）つきで、紹介した日から NEXT_DAYS 日以内**のものを1本ずつ。
  文   … X と同じ形（1行目「ツギクルゲーム👀」・『ゲーム名』・紹介文・タグ・URL）。@ は付けない
  リンク … 記録の "url"。無ければ data/steam_media.json の Steam のページ。リンクのカード（画像は Steam のヘッダー）
  鍵   … 「2026-12-24/表示名」。data/bluesky_posted.json の「紹介」に残す
**紹介文の無い記録（2026-12-22 までの名前だけのもの）や、あとから足した昔の紹介文は投稿しない。**
"""
import argparse
import json
import mimetypes
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import DATA, SITE, log, read_json, write_json, MENTION_HEAD  # noqa: E402

HOST = "https://bsky.social"
BLOB_MAX = 1000000          # 画像の上限（1,000,000バイト）。Blueskyの仕様
POST_MAX = 300              # 本文の上限（書記素で300）
DONE = DATA / "bluesky_posted.json"
MATOME_DAYS = 7             # 週まとめ・月まとめは、期間の終わりからこの日数までだけ投稿する
NEXT_DAYS = 3               # 次に流行るかもしれないゲームは、紹介した日からこの日数までだけ投稿する
NEXT_HEAD = "ツギクルゲーム👀"          # 2026-12-23〜（前は「次に流行るかもしれないゲーム👀」。X と同じ）
JST = timezone(timedelta(hours=9))

# タグの切れ目になる文字。全角の括弧やかぎかっこで終わらないと
# 「ハヤリゲー（9/30）🎮」まで丸ごとタグにしてしまう。
TAG_STOP = r"\s#＃…、。，．！？!?,.()（）\[\]【】「」『』〈〉《》〖〗｜|/／:：;；\"'“”"
TAG_RE = re.compile(rf"[#＃]([^{TAG_STOP}]{{1,64}})")
# URLに使える文字はASCIIだけ。ここを「空白以外」にすると、
# 「https://hayarige.com。つづき」の句点から先までURLに含めてしまう。
URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")


def api(path, body=None, token=None, blob=None, ctype=None):
    """Blueskyのサーバーに1回話しかける。requests を入れずに済ませる。"""
    url = f"{HOST}/xrpc/{path}"
    if blob is not None:
        data, headers = blob, {"Content-Type": ctype or "application/octet-stream"}
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"}
    else:
        data, headers = None, {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        # 合言葉そのものは出さない。返ってきた説明文だけを出す
        raise RuntimeError(f"Blueskyが {e.code} を返しました: {detail}") from None


def strip_x_mentions(text):
    """投稿文から「公式: @…」の行を外す（2026-11-19）。

    あれは **X のアカウント名**。Bluesky で同じ名前が同じ人とは限らず、
    違う人に届いたり、ただの文字として残ったりする。前後の空行も1つにまとめる。"""
    lines = [ln for ln in text.splitlines() if not ln.startswith(MENTION_HEAD + "@")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def facets(text):
    """本文の中のURLとタグに、押せる印を付ける。

    Blueskyは本文を見て勝手にリンクにはしてくれない。**何バイト目から
    何バイト目までがURLか**を、こちらが数えて渡す必要がある。
    ここで「文字数」を渡すと日本語の投稿がまるごとずれる（UTF-8では
    ひらがな1文字が3バイト）。必ずUTF-8にしてから数える。
    """
    out = []
    bs = lambda i: len(text[:i].encode("utf-8"))   # noqa: E731
    for m in URL_RE.finditer(text):
        uri = m.group(0).rstrip(".,;:!?")
        out.append({"index": {"byteStart": bs(m.start()),
                              "byteEnd": bs(m.start() + len(uri))},
                    "features": [{"$type": "app.bsky.richtext.facet#link",
                                  "uri": uri}]})
    for m in TAG_RE.finditer(text):
        out.append({"index": {"byteStart": bs(m.start()),
                              "byteEnd": bs(m.end())},
                    "features": [{"$type": "app.bsky.richtext.facet#tag",
                                  "tag": m.group(1)}]})
    out.sort(key=lambda f: f["index"]["byteStart"])
    return out


def alt_text(data):
    """画像の説明。目の見えない人にも中身が伝わるようにする。
    画像に書いてあることを、そのまま文にするだけでよい。"""
    col = data.get("column") or {}
    d = str(col.get("date") or data.get("date") or "")
    jp = f"{int(d[5:7])}月{int(d[8:10])}日" if len(d) >= 10 else ""
    rows = [r.get("game") for r in (data.get("ranking") or [])[:3] if r.get("game")]
    rising = (data.get("rising") or [{}])[0].get("game")
    parts = [f"ハヤリゲー{jp}のまとめ画像。"]
    if col.get("game"):
        parts.append(f"注目ゲームは『{col['game']}』。{col.get('headline', '')}。")
    if rows:
        parts.append("この日の上位は" + "、".join(rows) + "。")
    if rising:
        parts.append(f"いちばん伸びたのは『{rising}』。")
    return "".join(parts)[:1000]


def load_image():
    """カードの画像を読む。無い日や大きすぎる日は None を返して、文だけ投稿する。"""
    p = SITE / "card.png"
    if not p.is_file():
        log("site/card.png がありません。文だけ投稿します")
        return None, None
    raw = p.read_bytes()
    if len(raw) > BLOB_MAX:
        log(f"⚠️ 画像が大きすぎます（{len(raw):,}バイト／上限 {BLOB_MAX:,}）。"
            "文だけ投稿します")
        return None, None
    return raw, mimetypes.guess_type(p.name)[0] or "image/png"


def login():
    """鍵が無ければ (None, None, None)。"""
    handle = (os.environ.get("BLUESKY_HANDLE") or "").strip()
    pw = os.environ.get("BLUESKY_APP_PASSWORD") or ""
    if not handle:
        handle = (read_json(DATA / "site_config.json", {}) or {}).get(
            "bluesky_handle", "").strip()
    if not handle or not pw:
        log("BLUESKY_HANDLE と BLUESKY_APP_PASSWORD が入っていません。投稿しません。"
            "（GitHubの Settings → Secrets and variables → Actions で登録します）")
        return None, None, None
    ses = api("com.atproto.server.createSession",
              {"identifier": handle, "password": pw})
    log(f"Blueskyにログインしました（{handle}）")
    return handle, ses["accessJwt"], ses["did"]


def send(sess, text, raw, ctype, alt):
    """1本投稿して、その投稿のURLを返す。"""
    handle, token, did = sess
    embed = None
    if raw:
        blob = api("com.atproto.repo.uploadBlob", token=token, blob=raw, ctype=ctype)
        embed = {"$type": "app.bsky.embed.images",
                 "images": [{"alt": alt, "image": blob["blob"],
                             "aspectRatio": {"width": 1600, "height": 900}}]}
    record = {"$type": "app.bsky.feed.post", "text": text,
              "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
              "langs": ["ja"]}
    fac = facets(text)
    if fac:
        record["facets"] = fac
    if embed:
        record["embed"] = embed
    res = api("com.atproto.repo.createRecord",
              {"repo": did, "collection": "app.bsky.feed.post", "record": record},
              token=token)
    uri = res.get("uri", "")
    rkey = uri.rsplit("/", 1)[-1]
    link = f"https://bsky.app/profile/{handle}/post/{rkey}" if rkey else uri
    log(f"投稿しました: {link}")
    return link


def matome_todo(done, today=None):
    """まだ投稿していない、いちばん新しい週まとめ・月まとめ。[(鍵, 種類, Path, 期間の終わり), …]"""
    import make_week_card as W
    today = today or datetime.now(JST).date()
    latest = {}
    for _kind, slug, f in W.all_columns():
        try:
            end = W.period(f.stem)[1].date()
        except ValueError:
            continue
        if slug not in latest or end > latest[slug][2]:
            latest[slug] = (f, slug, end)
    out = []
    posted = done.get("まとめ") or {}
    for slug, (f, _s, end) in sorted(latest.items()):
        key = f"{slug}/{f.stem}"
        if key in posted:
            continue
        late = (today - end).days
        if late > MATOME_DAYS:
            log(f"{key} は期間の終わりから{late}日たっているので、Blueskyには投稿しません")
            continue
        out.append((key, slug, f, end))
    return out


def matome_post(key, slug, f):
    """週まとめ・月まとめ1本ぶんの (本文, 画像, 種類, 画像の説明)。本文が作れなければ None。"""
    import make_week_card as W
    col = read_json(f, None)
    if not isinstance(col, dict):
        return None
    text = W.tweet_text(col, f.stem)
    if not text:
        log(f"{key}: title が無いので投稿しません")
        return None
    if len(text) > POST_MAX:
        log(f"⚠️ {key}: 本文が長すぎます（{len(text)}字／上限 {POST_MAX}）。投稿しません")
        return None
    ledger = read_json(DATA / "matome_card.json", {}) or {}
    p = SITE / f"card_{slug}.png"
    if not (p.is_file() and (ledger.get(slug) or {}).get("key") == f.stem):
        p = SITE / slug / f.stem / "card.png"
    raw, ctype = None, None
    if p.is_file():
        raw = p.read_bytes()
        ctype = "image/png"
        if len(raw) > BLOB_MAX:
            log(f"⚠️ {key}: 画像が大きすぎます（{len(raw):,}バイト）。文だけ投稿します")
            raw, ctype = None, None
    else:
        log(f"{key}: 画像がありません。文だけ投稿します")
    label = "月まとめ" if slug == "m" else "週まとめ"
    alt = f"ハヤリゲーの{label}（{f.stem}）の画像。{str(col.get('title') or '').lstrip('★')}"[:1000]
    return text, raw, ctype, alt, p if raw else None


def next_todo(done, today=None):
    """まだ Bluesky に出していない「次に流行るかもしれないゲーム」。[(鍵, 記録), …]"""
    today = today or datetime.now(JST).date()
    posted = done.get("紹介") or {}
    raw = read_json(DATA / "紹介ツイート.json", {}) or {}
    out = []
    for d, items in sorted(raw.items()):
        if not str(d)[:1].isdigit():
            continue
        try:
            late = (today - datetime.strptime(d, "%Y-%m-%d").date()).days
        except ValueError:
            continue
        if late > NEXT_DAYS or late < 0:
            continue
        for it in items or []:
            if not isinstance(it, dict) or not str(it.get("文") or "").strip():
                continue
            k = f"{d}/{it.get('g')}"
            if k not in posted:
                out.append((k, it))
    return out


def next_post(it):
    """1本ぶんの (本文, 埋め込み用の情報)。本文が長すぎれば None。"""
    name = str(it.get("g") or "").strip()
    media = (read_json(DATA / "steam_media.json", {}) or {}).get(name) or {}
    url = str(it.get("url") or media.get("store") or "").strip()
    tags = " ".join("#" + str(t).lstrip("#＃") for t in (it.get("tags") or []) if str(t).strip())
    parts = [f"{NEXT_HEAD}\n『{name}』", str(it["文"]).strip()]
    if tags:
        parts.append(tags)
    if url:
        parts.append(url)
    text = "\n\n".join(parts)
    if len(text) > POST_MAX:
        log(f"⚠️ {name}: 本文が長すぎます（{len(text)}字／上限 {POST_MAX}）。投稿しません")
        return None
    card = {"uri": url, "title": f"『{name}』", "description": str(it["文"]).strip()[:300],
            "thumb_url": str(media.get("header") or "")} if url else None
    return text, card


def fetch(url):
    """画像を取ってくる。取れなければ (None, None)。"""
    try:
        with urllib.request.urlopen(urllib.request.Request(
                url, headers={"User-Agent": "hayarige"}), timeout=20) as r:
            raw = r.read(BLOB_MAX + 1)
            ctype = r.headers.get_content_type()
    except Exception as e:  # noqa: BLE001
        log(f"画像を取れませんでした（{e}）。画像なしのカードにします")
        return None, None
    if len(raw) > BLOB_MAX or not ctype.startswith("image/"):
        return None, None
    return raw, ctype


def send_card(sess, text, card):
    """リンクのカードつきで1本投稿して、その投稿のURLを返す。card が None なら文だけ。"""
    handle, token, did = sess
    record = {"$type": "app.bsky.feed.post", "text": text,
              "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
              "langs": ["ja"]}
    fac = facets(text)
    if fac:
        record["facets"] = fac
    if card:
        ext = {"uri": card["uri"], "title": card["title"], "description": card["description"]}
        if card.get("thumb_url"):
            raw, ctype = fetch(card["thumb_url"])
            if raw:
                ext["thumb"] = api("com.atproto.repo.uploadBlob", token=token,
                                   blob=raw, ctype=ctype)["blob"]
        record["embed"] = {"$type": "app.bsky.embed.external", "external": ext}
    res = api("com.atproto.repo.createRecord",
              {"repo": did, "collection": "app.bsky.feed.post", "record": record},
              token=token)
    rkey = res.get("uri", "").rsplit("/", 1)[-1]
    link = f"https://bsky.app/profile/{handle}/post/{rkey}" if rkey else res.get("uri", "")
    log(f"投稿しました: {link}")
    return link


def main():
    ap = argparse.ArgumentParser(description="その日のコラムをBlueskyに投稿する")
    ap.add_argument("--dry-run", action="store_true",
                    help="投稿せず、送る中身だけ見せる")
    ap.add_argument("--force", action="store_true",
                    help="投稿済みでももう一度投稿する（ふだんは使わない）")
    a = ap.parse_args()

    done = read_json(DONE, {}) or {}
    done.setdefault("_説明", "Blueskyに投稿済みのコラムの日付（投稿済み）と、週まとめ・月まとめの鍵（まとめ）、次に流行るかもしれないゲーム（紹介）。"
                             "同じものを2回投稿しないために使います。"
                             "消すと、次の更新でもう一度投稿されます。")
    sess = None
    code = 0

    # ---- 毎日のコラム（2026-12-07 より前と同じ動き）
    data = read_json(SITE / "data.json", None)
    col = (data or {}).get("column") or {} if isinstance(data, dict) else {}
    key = str(col.get("date") or "")
    text = None
    if not isinstance(data, dict):
        log("site/data.json がありません。先に build_site.py を回してください")
        code = 1
    elif not key:
        log("コラムがまだありません。投稿しません")
    elif key in (done.get("投稿済み") or {}) and not a.force:
        log(f"{key} のコラムは投稿済みです（{done['投稿済み'][key]}）。何もしません")
    elif not (SITE / "tweet.txt").is_file():
        log("site/tweet.txt がありません。先に make_card.py を回してください")
        code = 1
    else:
        text = strip_x_mentions((SITE / "tweet.txt").read_text(encoding="utf-8").strip())
        if len(text) > POST_MAX:
            log(f"⚠️ 本文が長すぎます（{len(text)}字／上限 {POST_MAX}）。投稿しません")
            text, code = None, 1
    if text:
        fac = facets(text)
        raw, ctype = load_image()
        alt = alt_text(data)
        log(f"コラムの日付: {key}")
        log("---- 本文 ----")
        log(text)
        log("--------------")
        log(f"押せる印: {len(fac)} 個 "
            + "／ ".join(f["features"][0]["$type"].split("#")[-1] for f in fac))
        log(f"画像: {'あり（' + format(len(raw), ',') + 'バイト）' if raw else 'なし'}")
        log(f"画像の説明: {alt[:60]}…")
        if a.dry_run:
            log("--dry-run なので、投稿していません")
        else:
            sess = login()
            if sess[0] is None:
                return 0
            done.setdefault("投稿済み", {})[key] = send(sess, text, raw, ctype, alt)
            # 古いものは残しておいても意味がないので、直近60件だけ持つ
            done["投稿済み"] = dict(sorted(done["投稿済み"].items())[-60:])
            write_json(DONE, done)

    # ---- 週まとめ・月まとめ（2026-12-07〜）
    # ここが失敗しても、毎日のコラムの投稿と記録には響かない（上で書き終えている）
    try:
        todo = matome_todo(done)
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ 週まとめ・月まとめを見られませんでした: {e}")
        todo = []
    for mkey, slug, f, _end in todo:
        try:
            got = matome_post(mkey, slug, f)
        except Exception as e:  # noqa: BLE001
            log(f"⚠️ {mkey}: 投稿文を作れませんでした: {e}")
            continue
        if not got:
            continue
        mtext, raw, ctype, alt, img = got
        log(f"---- {mkey} ----")
        log(mtext)
        log("--------------")
        log(f"画像: {img.relative_to(SITE.parent) if img else 'なし'}")
        if a.dry_run:
            log("--dry-run なので、投稿していません")
            continue
        if sess is None:
            sess = login()
        if sess[0] is None:
            return code
        done.setdefault("まとめ", {})[mkey] = send(sess, mtext, raw, ctype, alt)
        done["まとめ"] = dict(sorted(done["まとめ"].items())[-30:])
        write_json(DONE, done)

    # ---- 次に流行るかもしれないゲーム（2026-12-23〜）
    try:
        ntodo = next_todo(done)
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ 次に流行るかもしれないゲームを見られませんでした: {e}")
        ntodo = []
    for nkey, it in ntodo:
        got = next_post(it)
        if not got:
            continue
        ntext, card = got
        log(f"---- 紹介 {nkey} ----")
        log(ntext)
        log("--------------")
        log(f"カード: {card['uri'] if card else 'なし'}／画像: {'あり' if card and card.get('thumb_url') else 'なし'}")
        if a.dry_run:
            log("--dry-run なので、投稿していません")
            continue
        if sess is None:
            sess = login()
        if sess[0] is None:
            return code
        try:
            done.setdefault("紹介", {})[nkey] = send_card(sess, ntext, card)
        except Exception as e:  # noqa: BLE001
            log(f"⚠️ {nkey}: 投稿できませんでした: {e}")
            continue
        done["紹介"] = dict(sorted(done["紹介"].items())[-60:])
        write_json(DONE, done)
    return code

if __name__ == "__main__":
    sys.exit(main())
