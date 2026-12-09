#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""パソコンへの反映の「裏方」（照合と、書き込む版の用意）。画面操作と OK はここではやらない。

使う順番（くわしくは data/パソコンから反映する手順.md）:

    # 1. device_stage_files でパソコンの今のファイルを取ったあと
    python3 scripts/pc_sync.py check data/aliases.json data/反映待ち.md
        → それぞれ「GitHub の最新と同じ／違う／パソコンに無い」を出す。
          違う＝ほかの窓が置いた直しがある。パソコンのほうに自分の直しを当て直す（上書きしない）

    # 2. 作業用の写しで直したあと、書き込む版を新しいフォルダに用意する
    python3 scripts/pc_sync.py prepare data/aliases.json data/直し/2026-12-05.json
        → /mnt/user-data/outputs/pMMDDx/ に置き、device_commit_files に渡す一覧を出す
          （改行の形は、パソコンの今のファイルに合わせる）

    # 反映待ち.md に1行足す／（いまは無し）に戻す（パソコンの今の中身をもとに、同じフォルダに置く）
    python3 scripts/pc_sync.py hanei-add --out pMMDDx "- 2026-12-05 …（開発用のチャット）" "  - `data/…`"
    python3 scripts/pc_sync.py hanei-clear --out pMMDDx "最後に反映: 2026-12-05（…）"

    # 3. device_commit_files のあと、もう一度 device_stage_files してから
    python3 scripts/pc_sync.py verify pMMDDx
        → 書き込んだ中身がパソコンに入ったか（改行の違いは無視）

    # 4. Push したあと
    python3 scripts/pc_sync.py pushed pMMDDx
        → GitHub の最新に、その中身が入ったか

    # 5. 窓を終える前（いちばん最後）
    python3 scripts/pc_sync.py tidy
        → 写しに残った変更を片づける（「commit して push して」の自動の案内が出なくなる）

なぜ作ったか（2026-12-05 たろちんさん「使用量を減らす」）
------------------------------------------------------
反映のたびに、取る → 比べる → 置く → 書く → 取り直す → 比べる を手で回していた。
どれも決まった手順なので、ここにまとめた。決まりは前と同じ:
  ・直した版は毎回新しい名前のフォルダに置く（同じ住所に置き直すと前の中身が書かれることがある）
  ・パソコンのファイルは CRLF のことがある。比べるときは \\r を外す
  ・パソコンの今のファイルが GitHub と違うときは、ほかの窓の直しを消さない
"""
import argparse
import datetime as dt
import json
import string
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPLOADS = Path("/mnt/user-data/uploads")


def find_staged():
    """device_stage_files が置くフォルダ。名前は窓によって違う（2026-12-08 朝の窓の報告）。

    その窓でつないでいるパソコンのフォルダの名前で決まる。1つだけなら「hayarige」、
    同じ名前のフォルダを2つつないでいると「hayarige--hayarige」になる。
    決め打ちしていたので、朝の窓では verify がいつも NG になっていた。
    hayarige で始まり data/ か scripts/ を持つもののうち、いちばん最近さわったものを使う。
    環境変数 PC_SYNC_STAGED で指定もできる。"""
    import os
    if os.environ.get("PC_SYNC_STAGED"):
        return Path(os.environ["PC_SYNC_STAGED"])
    cands = [d for d in UPLOADS.glob("hayarige*") if d.is_dir() and ((d / "data").is_dir() or (d / "scripts").is_dir())]
    if not cands:
        return UPLOADS / "hayarige"

    def newest(d):
        return max((f.stat().st_mtime for f in d.rglob("*") if f.is_file()), default=0)
    return max(cands, key=newest)


STAGED = find_staged()
OUTS = Path("/mnt/user-data/outputs")
PC = "D:\\GitHub\\hayarige\\hayarige"
HANEI = "data/反映待ち.md"


def git_show(rev, path):
    r = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=ROOT, capture_output=True)
    return r.stdout if r.returncode == 0 else None


def nocr(b):
    return b.replace(b"\r", b"") if b is not None else None


def staged(path):
    p = STAGED / path
    return p.read_bytes() if p.exists() else None


def pc_path(path):
    return PC + "\\" + path.replace("/", "\\")


def new_out():
    tag = "p" + dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%m%d")
    for c in string.ascii_lowercase:
        d = OUTS / f"{tag}{c}"
        if not d.exists():
            d.mkdir(parents=True)
            return d
    sys.exit("フォルダ名を使い切りました")


def manifest(out):
    m = out / ".manifest.json"
    return json.loads(m.read_text(encoding="utf-8")) if m.exists() else []


def save_manifest(out, items):
    (out / ".manifest.json").write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")


def ours(path, body):
    """パソコンの版が、このスクリプトで前に書き込んだ版そのものか（それなら、ほかの窓の直しではない）。"""
    for m in OUTS.glob("*/.manifest.json"):
        for i in json.loads(m.read_text(encoding="utf-8")):
            q = Path(i["stagedPath"])
            if i["path"] == path and q.exists() and nocr(q.read_bytes()) == nocr(body):
                return True
    return False


def cmd_check(paths):
    for p in paths:
        s = staged(p)
        h = git_show("HEAD", p)
        if s is None:
            print(f"{p}: パソコンにまだ取っていない／無い" + ("（GitHub には在る）" if h is not None else "（新しいファイル）"))
        elif h is None:
            print(f"{p}: GitHub に無い（パソコンにだけ在る）")
        elif nocr(s) == nocr(h):
            print(f"{p}: GitHub の最新と同じ" + ("（CRLF）" if b"\r\n" in s else ""))
        elif ours(p, s):
            print(f"{p}: 前にこのスクリプトで書き込んだ版（まだ Push していない自分の直し）")
        else:
            print(f"{p}: ★違う（ほかの窓の直しが置いてある）。パソコンの版に自分の直しを当て直すこと")


def place(out, path, body):
    """書き込む版を out に置く。改行はパソコンの今のファイルに合わせる。"""
    s = staged(path)
    body = nocr(body)
    if s is not None and b"\r\n" in s:
        body = body.replace(b"\n", b"\r\n")
    dst = out / path
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(body)
    items = [i for i in manifest(out) if i["path"] != path]
    items.append({"path": path, "devicePath": pc_path(path), "stagedPath": str(dst)})
    save_manifest(out, items)


def print_commit(out):
    print(f"書き込む版: {out}")
    print("device_commit_files に渡す（expectedMtimeMs は device_stage_files の mtimeMs。新しいファイルは付けない）:")
    print(json.dumps([{"devicePath": i["devicePath"], "stagedPath": i["stagedPath"]} for i in manifest(out)],
                     ensure_ascii=False, indent=1))


def resolve_out(name):
    d = OUTS / name if not name.startswith("/") else Path(name)
    if not d.exists():
        sys.exit(f"{d} がありません")
    return d


def cmd_prepare(paths, out_name):
    out = resolve_out(out_name) if out_name else new_out()
    for p in paths:
        src = ROOT / p
        if not src.exists():
            sys.exit(f"{p} が作業用の写しにありません")
        s, h = staged(p), git_show("HEAD", p)
        if s is not None and h is not None and nocr(s) != nocr(h) and not ours(p, s):
            print(f"⚠️ {p}: パソコンの版が GitHub と違うので置かない。パソコンの版に当て直してから prepare する")
            continue
        place(out, p, src.read_bytes())
    print_commit(out)


def hanei_base():
    s = staged(HANEI)
    if s is None:
        sys.exit("先に device_stage_files で data/反映待ち.md を取ってください")
    return nocr(s).decode("utf-8")


def cmd_hanei_add(out_name, lines):
    out = resolve_out(out_name)
    cur = (out / HANEI).read_bytes().decode("utf-8").replace("\r", "") if (out / HANEI).exists() else hanei_base()
    head, sep, rest = cur.partition("## 待っているもの")
    if not sep:
        sys.exit("「## 待っているもの」が見つかりません")
    body, k, last = rest.partition("最後に反映:")
    body = body.replace("（いまは無し）", "").rstrip() + "\n\n" + "\n".join(lines) + "\n\n"
    place(out, HANEI, (head + sep + "\n\n" + body.lstrip("\n") + k + last).encode("utf-8"))
    print_commit(out)


def cmd_hanei_clear(out_name, last_line):
    out = resolve_out(out_name)
    cur = hanei_base()
    head, sep, rest = cur.partition("## 待っているもの")
    place(out, HANEI, (head + sep + "\n\n（いまは無し）\n\n" + last_line.strip() + "\n").encode("utf-8"))
    print_commit(out)


def cmd_verify(out_name):
    out = resolve_out(out_name)
    bad = 0
    for i in manifest(out):
        s = staged(i["path"])
        ok = s is not None and nocr(s) == nocr(Path(i["stagedPath"]).read_bytes())
        bad += not ok
        print(("OK " if ok else "NG ") + i["path"] + ("" if ok else "（取り直したか、書き込みが反映されたか確かめる）"))
    print("全部入っています" if not bad else f"{bad}件が合いません")


def cmd_pushed(out_name):
    out = resolve_out(out_name)
    subprocess.run(["git", "fetch", "-q", "origin"], cwd=ROOT)
    log = subprocess.run(["git", "log", "-1", "--format=%h %an %cd %s", "origin/main"], cwd=ROOT,
                         capture_output=True, text=True).stdout.strip()
    print("GitHub の最新:", log)
    for i in manifest(out):
        g = git_show("origin/main", i["path"])
        ok = g is not None and nocr(g) == nocr(Path(i["stagedPath"]).read_bytes())
        print(("OK " if ok else "NG ") + i["path"])


def cmd_tidy():
    """作業用の写し（clone）に残った変更を片づける（2026-12-08）。

    写しに書きかけのファイルが残ったまま窓が終わろうとすると、作業の場所の側から
    「commit して push して」という決まった案内が出る。ハヤリゲーは写しから Push しない
    決まりなので、窓は毎回それを断ることになり、その1往復ぶん使用量がかかっていた。
    消さずに stash に入れるだけ（git stash list で戻せる）。パソコンと GitHub には何もしない。
    """
    st = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout
    if not st.strip():
        print("写しに残った変更はありません")
        return
    subprocess.run(["git", "stash", "push", "-u", "-q", "-m", "作業の写しの片づけ（pc_sync.py tidy）"], cwd=ROOT)
    print(f"写しに残った変更 {len(st.splitlines())} 件を片づけました（git stash list で戻せます。パソコンと GitHub には何もしていません）")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check"); a.add_argument("paths", nargs="+")
    a = sub.add_parser("prepare"); a.add_argument("paths", nargs="+"); a.add_argument("--out")
    a = sub.add_parser("hanei-add"); a.add_argument("--out", required=True); a.add_argument("lines", nargs="+")
    a = sub.add_parser("hanei-clear"); a.add_argument("--out", required=True); a.add_argument("last")
    a = sub.add_parser("verify"); a.add_argument("out")
    a = sub.add_parser("pushed"); a.add_argument("out")
    sub.add_parser("tidy")
    x = ap.parse_args()
    if x.cmd == "check":
        cmd_check(x.paths)
    elif x.cmd == "prepare":
        cmd_prepare(x.paths, x.out)
    elif x.cmd == "hanei-add":
        cmd_hanei_add(x.out, x.lines)
    elif x.cmd == "hanei-clear":
        cmd_hanei_clear(x.out, x.last)
    elif x.cmd == "verify":
        cmd_verify(x.out)
    elif x.cmd == "pushed":
        cmd_pushed(x.out)
    elif x.cmd == "tidy":
        cmd_tidy()


if __name__ == "__main__":
    main()
