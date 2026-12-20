#!/usr/bin/env python3
"""こじぶんの表紙の天気(全部の都道府県の、いまの天気と気温)を作る。

・気象庁の公開データ(アメダスのいまの気温と降水、天気予報)だけを読む。
・県庁のある町(北海道は 札幌・函館・旭川・釧路)の分を、1つのファイル now.json にまとめる。
・町ごとに、今日と明日の予報(天気と、いちばん高い・低い気温)も入れる。
  GitHub の毎時の動きがおくれて、いまの天気が古くなった時は、アプリがこの予報を使う。
・アプリは、このファイルを受け取って、えらんだところの分だけを出す(すんでいるところは、どこにも送らない)。

使い方: python3 -I tenki.py --out tenki     → tenki/now.json を作る
"""
import argparse
import datetime
import json
import math
import os
import sys
import urllib.request

UA = "kojibun"
BASE = "https://www.jma.go.jp/bosai"

# 名前(アプリの Sumai.all と同じ)、町、緯度、経度、天気予報の地方
POINTS = [
    ("北海道(道央)", "札幌", 43.06, 141.35, "016000"),
    ("北海道(道南)", "函館", 41.77, 140.73, "017000"),
    ("北海道(道北)", "旭川", 43.77, 142.37, "012000"),
    ("北海道(道東)", "釧路", 42.98, 144.38, "014100"),
    ("青森県", "青森", 40.82, 140.74, "020000"),
    ("岩手県", "盛岡", 39.70, 141.15, "030000"),
    ("宮城県", "仙台", 38.27, 140.87, "040000"),
    ("秋田県", "秋田", 39.72, 140.10, "050000"),
    ("山形県", "山形", 38.24, 140.36, "060000"),
    ("福島県", "福島", 37.75, 140.47, "070000"),
    ("茨城県", "水戸", 36.34, 140.45, "080000"),
    ("栃木県", "宇都宮", 36.57, 139.88, "090000"),
    ("群馬県", "前橋", 36.39, 139.06, "100000"),
    ("埼玉県", "さいたま", 35.86, 139.65, "110000"),
    ("千葉県", "千葉", 35.61, 140.12, "120000"),
    ("東京都", "東京", 35.69, 139.69, "130000"),
    ("神奈川県", "横浜", 35.45, 139.64, "140000"),
    ("新潟県", "新潟", 37.90, 139.02, "150000"),
    ("富山県", "富山", 36.70, 137.21, "160000"),
    ("石川県", "金沢", 36.59, 136.63, "170000"),
    ("福井県", "福井", 36.07, 136.22, "180000"),
    ("山梨県", "甲府", 35.66, 138.57, "190000"),
    ("長野県", "長野", 36.65, 138.18, "200000"),
    ("岐阜県", "岐阜", 35.39, 136.72, "210000"),
    ("静岡県", "静岡", 34.98, 138.38, "220000"),
    ("愛知県", "名古屋", 35.18, 136.91, "230000"),
    ("三重県", "津", 34.73, 136.51, "240000"),
    ("滋賀県", "大津", 35.00, 135.87, "250000"),
    ("京都府", "京都", 35.02, 135.76, "260000"),
    ("大阪府", "大阪", 34.69, 135.52, "270000"),
    ("兵庫県", "神戸", 34.69, 135.18, "280000"),
    ("奈良県", "奈良", 34.69, 135.83, "290000"),
    ("和歌山県", "和歌山", 34.23, 135.17, "300000"),
    ("鳥取県", "鳥取", 35.50, 134.24, "310000"),
    ("島根県", "松江", 35.47, 133.05, "320000"),
    ("岡山県", "岡山", 34.66, 133.93, "330000"),
    ("広島県", "広島", 34.40, 132.46, "340000"),
    ("山口県", "山口", 34.19, 131.47, "350000"),
    ("徳島県", "徳島", 34.07, 134.56, "360000"),
    ("香川県", "高松", 34.34, 134.04, "370000"),
    ("愛媛県", "松山", 33.84, 132.77, "380000"),
    ("高知県", "高知", 33.56, 133.53, "390000"),
    ("福岡県", "福岡", 33.61, 130.42, "400000"),
    ("佐賀県", "佐賀", 33.25, 130.30, "410000"),
    ("長崎県", "長崎", 32.74, 129.87, "420000"),
    ("熊本県", "熊本", 32.79, 130.74, "430000"),
    ("大分県", "大分", 33.24, 131.61, "440000"),
    ("宮崎県", "宮崎", 31.91, 131.42, "450000"),
    ("鹿児島県", "鹿児島", 31.56, 130.56, "460100"),
    ("沖縄県", "那覇", 26.21, 127.68, "471000"),
]


def get(path):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def deg(x):
    return x[0] + x[1] / 60


def near(table, lat, lon):
    """町にいちばん近い、気温と降水をはかっている所(人がいる所を少し優先)"""
    best, bd = None, 1e9
    for sid, s in table.items():
        e = s.get("elems", "")
        if len(e) < 2 or e[0] != "1" or e[1] != "1":
            continue
        dy = deg(s["lat"]) - lat
        dx = (deg(s["lon"]) - lon) * math.cos(math.radians(lat))
        d = math.hypot(dx, dy) * 111 - (5 if s.get("type") == "A" else 0)
        if d < bd:
            best, bd = sid, d
    return best


def value(m, sid, key):
    v = (m.get(sid) or {}).get(key)
    if not v or v[0] is None or v[1] not in (0, None):
        return None
    return float(v[0])


def kind(code, temp, rain):
    """4つの天気にまとめる。いま降っていれば雨か雪、降っていなければ今日の予報の大きな分け方"""
    if rain is not None and rain > 0:
        return "yuki" if temp is not None and temp <= 1.0 else "ame"
    c = (code or "")[:1]
    if c == "1":
        return "hare"
    if c == "4" and temp is not None and temp <= 2.0:
        return "yuki"
    return "kumori"


YOHO = {"1": "hare", "2": "kumori", "3": "ame", "4": "yuki"}


def yoho(fc, days):
    """今日と明日の予報。{"day","tenki","hi","lo"}(気温が分からない日は、そのキーを入れない)"""
    code, hi, lo = {}, {}, {}
    try:
        ts = fc[0]["timeSeries"]
        for td, c in zip(ts[0]["timeDefines"], ts[0]["areas"][0]["weatherCodes"]):
            code.setdefault(td[:10], c)
        seen = set()
        for td, v in zip(ts[2]["timeDefines"], ts[2]["areas"][0]["temps"]):
            d, hh = td[:10], td[11:13]
            if v in ("", None):
                continue
            if hh == "09":
                hi[d] = float(v)
                seen.add(d)
            elif hh == "00" and d not in seen:   # 朝5時・11時の発表の「今日の0時」は、最高気温のくり返しなので使わない
                lo[d] = float(v)
    except Exception:
        pass
    try:  # 週間予報で、足りない日をうめる
        ts = fc[1]["timeSeries"]
        for td, c in zip(ts[0]["timeDefines"], ts[0]["areas"][0]["weatherCodes"]):
            code.setdefault(td[:10], c)
        a = ts[1]["areas"][0]
        for td, mn, mx in zip(ts[1]["timeDefines"], a.get("tempsMin", []), a.get("tempsMax", [])):
            if mn not in ("", None):
                lo.setdefault(td[:10], float(mn))
            if mx not in ("", None):
                hi.setdefault(td[:10], float(mx))
    except Exception:
        pass
    out = []
    for d in days:
        if d not in code:
            continue
        y = {"day": d, "tenki": YOHO.get(code[d][:1], "kumori")}
        if d in hi:
            y["hi"] = hi[d]
        if d in lo:
            y["lo"] = lo[d]
        out.append(y)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="tenki")
    a = ap.parse_args()

    at = get("/amedas/data/latest_time.txt").decode().strip()
    stamp = at[:4] + at[5:7] + at[8:10] + at[11:13] + at[14:16] + "00"
    table = json.loads(get("/amedas/const/amedastable.json"))
    amedas = json.loads(get(f"/amedas/data/map/{stamp}.json"))

    today = datetime.date(int(at[:4]), int(at[5:7]), int(at[8:10]))
    days = [today.isoformat(), (today + datetime.timedelta(days=1)).isoformat()]
    codes, yohos = {}, {}
    for office in sorted({p[4] for p in POINTS}):
        try:
            fc = json.loads(get(f"/forecast/data/forecast/{office}.json"))
            codes[office] = fc[0]["timeSeries"][0]["areas"][0]["weatherCodes"][0]
            yohos[office] = yoho(fc, days)
        except Exception as e:  # 1つの地方が読めなくても、ほかは出す
            print(f"予報を読めない {office}: {e}", file=sys.stderr)

    areas = {}
    for name, town, lat, lon, office in POINTS:
        sid = near(table, lat, lon)
        temp = value(amedas, sid, "temp")
        rain = value(amedas, sid, "precipitation10m")
        if temp is None:
            print(f"気温がない {name}({sid})", file=sys.stderr)
            continue
        areas[name] = {"tenki": kind(codes.get(office), temp, rain), "kion": round(temp, 1)}
        if yohos.get(office):
            areas[name]["yoho"] = yohos[office]

    if len(areas) < 40:
        sys.exit(f"読めたのが {len(areas)} か所だけなので、出さない")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "now.json"), "w", encoding="utf-8") as f:
        json.dump({"at": at, "from": "気象庁のデータをもとに作成", "areas": areas}, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{at} {len(areas)}か所")


if __name__ == "__main__":
    main()
