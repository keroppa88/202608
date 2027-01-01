"""国債利回りと政策金利を取得して1つのファイルに追記する（SPEC §4H）。

    ドイツ・イギリス 10年国債
                https://www.cnbc.com/quotes/DE10Y-DE
                https://www.cnbc.com/quotes/UK10Y-GB

    日本 10年国債
                取りに行かない。夕方に保存済みの日経「株式」の画面
                （nikkei_jp_kabu.txt）に出ている長期金利を読む

    政策金利    https://www.rakuten-sec.co.jp/web/market/data/list.html
                4件のみ。日本 無担保コール翌日物 / 日本 公定歩合 /
                アメリカ フェデラルファンド金利 / ユーロ 市場調整金利

**終値のみで四本値は無い。** 金利は日々の値だけを記録する。

どれも画面の文字を丸ごと保存してから抽出する（CLAUDE.md）。1つが取れなくても、
取れた方は保存して記録する。

CNBC の画面には日付が出ない。JST の朝に取り、前日（土日なら金曜）の値として
記録する。欧州が開いた後（JST 16時以降）に動かしたときは、途中の値なので
保存だけして記録しない。休場日は値が動いていないことで見分けて記録しない。

    data/raw/YYYY-MM-DD/rates_de10y.txt    ドイツの画面
    data/raw/YYYY-MM-DD/rates_uk10y.txt    イギリスの画面
    data/raw/YYYY-MM-DD/rates_policy.txt   政策金利の画面
    data/rates.csv                         利回り・政策金利

使い方:
    python3 src/fetch_rates.py
"""

import csv
import glob
import os
import sys
from datetime import date, timedelta

import rates_text as R
from common import load_raw, now_jst, report, repo_root, save_raw
from page_text import browser_session

CNBC = [
    ("ドイツ 10年国債", "https://www.cnbc.com/quotes/DE10Y-DE", "rates_de10y.txt"),
    ("イギリス 10年国債", "https://www.cnbc.com/quotes/UK10Y-GB", "rates_uk10y.txt"),
]
POLICY_URL = "https://www.rakuten-sec.co.jp/web/market/data/list.html"

# 欧州の取引が始まる時刻（JST）。これ以降の値は前日の終値ではない
EUROPE_OPEN_HOUR = 16

# 日本はこの日から日経の長期金利を使う。それより前の行には触らない
# （2026-11-10 まで tradingeconomics、11-11〜12-30 は手で入れた値）
JGB_FROM = date(2027, 1, 1)

# 政策金利の下限。これを下回ったらページの作りが変わったと疑う（実測 4）
MIN_POLICY = 3

HEADER = [
    "trade_date",
    "group",
    "name",
    "value",
    "unit",
    "change",
    "updated",
    "fetched_at",
]

KEYS = ["trade_date", "group", "name"]

def dump(label, text):
    """失敗したときに、画面に出ていた文字を丸ごと出す。

    どこが表かをこちらで決めつけると、見当違いの場所を切り出して
    何も分からずに終わる。全部出す。
    """
    print(f"--- {label}: 画面に出ていた文字（全部）---\n{text}\n--- ここまで ---")


def merge(path, rows):
    """同じ取引日・項目は上書きし、並べ直して書き戻す。再実行しても二重にならない。"""
    existing = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                existing[tuple(r[k] for k in KEYS)] = r
    for r in rows:
        existing[tuple(str(r[k]) for k in KEYS)] = r

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        w = csv.DictWriter(f, fieldnames=HEADER)
        w.writeheader()
        for key in sorted(existing):
            w.writerow({k: existing[key].get(k, "") for k in HEADER})


def european_day(started):
    """朝に取った値がどの日のものか。前日、土日なら金曜。"""
    d = started.date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def previous_screen(root, name, today):
    """前回取れた CNBC の画面を読む。エラー画面は飛ばす。無ければ None。"""
    for path in sorted(glob.glob(os.path.join(root, "data", "raw", "????-??-??", name)), reverse=True):
        if os.path.basename(os.path.dirname(path)) >= today.isoformat():
            continue
        try:
            return R.parse_cnbc(load_raw(path).decode("utf-8"))
        except R.ExtractError:
            continue
    return None


def japan_rows(root):
    """保存済みの日経の画面から日本の10年国債を全部読む。抜けた日も後から埋まる。"""
    rows, errors = {}, []
    for path in sorted(glob.glob(os.path.join(root, "data", "raw", "????-??-??", "nikkei_jp_kabu.txt"))):
        saved_on = date.fromisoformat(os.path.basename(os.path.dirname(path)))
        if saved_on < JGB_FROM:
            continue
        try:
            got = R.parse_nikkei_jgb(load_raw(path).decode("utf-8"), saved_on)
        except R.ExtractError as e:
            errors.append((f"日本 10年国債 {saved_on}", str(e)))
            continue
        if got["trade_date"] >= JGB_FROM:
            rows[got["trade_date"]] = bond_row("日本 10年国債", got["trade_date"], got)
    return list(rows.values()), errors


def bond_row(name, day, got):
    return {
        "trade_date": day.isoformat(),
        "group": "国債利回り",
        "name": name,
        "value": got["value"],
        "unit": "%",
        "change": got["change"],
        "updated": got["updated"],
    }


def main(argv):
    root = repo_root()
    started = now_jst()
    today = started.date()
    raw_dir = os.path.join(root, "data", "raw", today.isoformat())

    rows, errors = japan_rows(root)
    print(f"日本 10年国債: {len(rows)}日分")

    with browser_session() as read:

        def take(label, url, name):
            """開いて、何より先に全部を保存する。取れなければ None。"""
            try:
                text = read(url)
            except Exception as e:
                errors.append((label, str(e).splitlines()[0]))
                return None
            save_raw(os.path.join(raw_dir, name), text)
            return text

        for label, url, name in CNBC:
            text = take(label, url, name)
            if text is None:
                continue
            try:
                got = R.parse_cnbc(text)
            except Exception as e:
                dump(label, text)
                errors.append((label, str(e).splitlines()[0]))
                continue

            day = european_day(started)
            if started.hour >= EUROPE_OPEN_HOUR:
                print(f"{label}: 欧州の取引時間に入っているので記録しない（{got['value']}）")
            elif R.no_trade(got, previous_screen(root, name, today)):
                print(f"{label}: 値が動いていない。休場とみて記録しない（{got['value']}）")
            else:
                print(f"{label}: {day} {got['value']}")
                rows.append(bond_row(label, day, got))

        text = take("政策金利", POLICY_URL, "rates_policy.txt")
        if text is not None:
            got = R.parse_policy(text, today=today)
            print(f"政策金利: {len(got)}項目")
            if len(got) < MIN_POLICY:
                dump("政策金利", text)
                errors.append(("政策金利", f"項目が少ない（{len(got)} / 下限 {MIN_POLICY}）"))
            else:
                rows += got

    if not rows:
        return report([], errors or [("取得", "1件も取れなかった")], "金利")

    stamp = started.isoformat(timespec="seconds")
    merge(
        os.path.join(root, "data", "rates.csv"),
        [
            {
                "trade_date": r["trade_date"],
                "group": r["group"],
                "name": r["name"],
                "value": r["value"],
                "unit": r["unit"],
                "change": "" if r["change"] is None else r["change"],
                "updated": r["updated"],
                "fetched_at": stamp,
            }
            for r in rows
        ],
    )
    print(f"記録: {len(rows)}項目")
    return report([r["name"] for r in rows], errors, "金利")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
