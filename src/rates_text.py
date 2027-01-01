"""金利のページの表示テキストから、利回りと政策金利を抜き出す（SPEC §4H）。

入力は「画面に見えている文字」だけ。HTMLは見ない（CLAUDE.md）。

    ドイツ・イギリス 10年国債  CNBC の銘柄ページ（1ページに1本）
    日本 10年国債              日経「株式」ページの 長期金利(％)
    政策金利                   楽天証券。4件のみ
                               （日本 無担保コール翌日物 / 日本 公定歩合 /
                               アメリカ フェデラルファンド金利 / ユーロ 市場調整金利）
"""

import re
from datetime import date

# 2026/08/10 のような日付（楽天）
SLASH_DATE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})")

NUMBER = re.compile(r"^[+-]?[\d,]+\.?\d*$")

# 楽天から取る政策金利。ここに無いものは取らない
POLICY_RATES = (
    "日本 無担保コール翌日物",
    "日本 公定歩合",
    "アメリカ フェデラルファンド金利",
    "ユーロ 市場調整金利",
)


class ExtractError(Exception):
    pass


def _cells(line):
    """タブ区切りの1行を、前後の空白を落として並べ直す。空の欄は捨てる。"""
    return [c.strip() for c in line.split("\t") if c.strip()]


def _number(text):
    if not NUMBER.match(text):
        return None
    return float(text.replace(",", ""))


def parse_cnbc(text):
    """CNBC の銘柄ページから利回りを抜く。

    画面にはこう出ている（日付は出ない。時刻だけ）:

        Yield | 12:30 PM GMT
        5.1391%
        UNCH
        …
        Yield Open
        5.1107%
        Yield Day High
        5.1836%
        Yield Day Low
        5.1106%
    """
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]

    def after(label):
        for i, ln in enumerate(lines[:-1]):
            if ln == label:
                return _number(lines[i + 1].rstrip("%"))
        return None

    for i, ln in enumerate(lines[:-2]):
        if ln.startswith("Yield | "):
            value = _number(lines[i + 1].rstrip("%"))
            change = 0.0 if lines[i + 2] == "UNCH" else _number(lines[i + 2])
            break
    else:
        raise ExtractError("利回りの欄が画面に無い")

    got = {
        "value": value,
        "open": after("Yield Open"),
        "high": after("Yield Day High"),
        "low": after("Yield Day Low"),
    }
    lost = [k for k, v in got.items() if v is None]
    if lost:
        raise ExtractError(f"数字を読めない欄がある: {lost}")
    return {**got, "change": change, "updated": ln.removeprefix("Yield | ")}


def no_trade(now, before):
    """休場で値が動いていない画面か。before は前回取った画面（無ければ None）。"""
    keys = ("value", "open", "high", "low")
    if len({now[k] for k in keys}) == 1:
        return True
    return before is not None and all(now[k] == before[k] for k in keys)


def parse_nikkei_jgb(text, saved_on):
    """日経「株式」ページから長期金利（日本の10年国債）を抜く。

        長期金利(％)
        12/30 15:23
        2.775
        -0.005

    画面の日付には年が無い。保存した日より先にはならないので、それで年を決める。
    """
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    for i, ln in enumerate(lines[:-3]):
        if re.match(r"^長期金利[(（][%％][)）]$", ln):
            break
    else:
        raise ExtractError("長期金利の欄が画面に無い")

    m = re.match(r"^(\d{1,2})/(\d{1,2}) ", lines[i + 1])
    value = _number(lines[i + 2])
    if not m or value is None:
        raise ExtractError(f"長期金利を読めない: {lines[i + 1:i + 4]}")

    month, day = int(m.group(1)), int(m.group(2))
    year = saved_on.year
    if (month, day) > (saved_on.month, saved_on.day):
        year -= 1
    return {
        "trade_date": date(year, month, day),
        "value": value,
        "change": _number(lines[i + 3].replace("±", "")),
        "updated": lines[i + 1],
    }


def parse_policy(text, today=None):
    """楽天証券の画面から政策金利を4件だけ抜く。

    1行はこうなっている:

        日本 無担保コール翌日物\t0.977\t2026/08/10

    値や日付が "--" の日がある。値が無ければ記録しない。
    """
    today = today or date.today()
    rows, seen = [], set()

    for line in text.split("\n"):
        c = _cells(line)
        if len(c) < 2:
            continue

        name = c[0]
        if name not in POLICY_RATES or name in seen:
            continue

        value = _number(c[1])
        if value is None:
            # "--" の日。値が無いものは書かない
            continue

        stamp = c[2] if len(c) > 2 else ""
        m = SLASH_DATE.match(stamp)
        if m:
            trade_date = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        else:
            # 日付が出ていない項目がある（FF金利など）。取得日を使う
            trade_date = today

        seen.add(name)
        rows.append(
            {
                "trade_date": trade_date.isoformat(),
                "group": "政策金利",
                "name": name,
                "value": value,
                "unit": "%",
                "change": None,
                "updated": stamp,
            }
        )

    return rows
