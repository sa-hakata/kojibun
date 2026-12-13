#!/usr/bin/env python3
"""こじぶんの「話題の食べもの」を作る、毎朝の係。

GitHub の上で毎朝6時(日本時間)に動く。この Mac でも試せる:

  python3 -I trends.py --out ../試し                 10か所を読んで、試しのフォルダに書く
  python3 -I trends.py --out ../試し --save ../試し/pages   読んだページも残す(あとで同じページで試せる)
  python3 -I trends.py --out ../試し --pages ../試し/pages  ネットに出ず、残したページで試す
  python3 -I trends.py --check                         辞書(topics.json)だけを確かめる

読む: sources.json(読む10か所)・topics.json(確かめた話題の辞書。scripts/build_trends.py が作る)・前の state.json
書く: today.json(アプリが読む)・state.json(話題が出はじめた日など、係の覚え書き)

決まり:
- 読むのは、新商品の名前と知らせの題名だけ。文は写さない。アプリに出す文は、すべて辞書の確かめた文。
- 店や役所の名前は today.json に書かない(こじぶんの画面に出どころの名前を出さない決まり)。
- 1か所ずつ、間をあけて読む。読めなかった所は飛ばして、ほかで作る。
- 辞書にない話題(まだ確かめていない話題)は today.json に出さず、state.json の watch に数えてためておく。
"""
import argparse
import datetime as dt
import email.utils
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
JST = ZoneInfo("Asia/Tokyo")
UA = "Mozilla/5.0 (compatible; food-trends-reader/1.0)"
FORMAT = 1
HOLD_DAYS = 7          # 最後に見た日から、この日数のあいだは「いま話題」として出す
FRESH_DAYS = 3         # 係が止まっても、作った日からこの日数をすぎたら、アプリは「いま話題」を出さない
FEED_DAYS = 10         # 知らせ(RSS)は、この日数より古いものは読まない
MAX_BYTES = 3_000_000
WAIT_SEC = 2.0

WHERE_LABEL = {"store": "コンビニの新商品", "gov": "国の知らせ"}
# today.json の画面に出る文に、あってはいけない言葉(店・役所・出どころの名前)
BANNED = re.compile(
    r"セブン|ファミリーマート|ファミマ|ローソン|ミニストップ|ヤマザキ|農林水産省|農水省|消費者庁|厚生労働省|厚労省|政府広報|内閣府|"
    r"学会|WHO|NIH|eJIM|HFNet|ヘルスネット|健康日本21|食事摂取基準|ガイドライン|論文|研究で|調査で|https?://|"
    r"診断|治る|治す|治ら|治り|治療")


# ---------------------------------------------------------------- 読む

def fetch(url):
    """ページを読む。文字の決まり(charset)を見て文字にする。meta の refresh は1回だけついていく"""
    for _ in range(2):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja", "Accept-Encoding": "identity"})
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read(MAX_BYTES + 1)
            ctype = r.headers.get("Content-Type", "")
        if len(raw) > MAX_BYTES:
            raise ValueError("大きすぎる")
        text = decode(raw, ctype)
        m = re.search(r'(?i)<meta[^>]+http-equiv=["\']?refresh["\']?[^>]+content=["\'][^"\']*url=([^"\'>\s]+)', text)
        if m and len(text) < 3000:
            url = urllib.parse.urljoin(url, html.unescape(m.group(1)))
            time.sleep(WAIT_SEC)
            continue
        return text
    return text


def decode(raw, ctype=""):
    cands = []
    m = re.search(r"charset=([\w\-]+)", ctype or "", re.I)
    if m:
        cands.append(m.group(1))
    m = re.search(rb'<meta[^>]+charset=["\']?([\w\-]+)', raw[:4000], re.I) or re.search(rb'encoding=["\']([\w\-]+)', raw[:300])
    if m:
        cands.append(m.group(1).decode("ascii", "ignore"))
    cands += ["utf-8", "cp932", "euc-jp"]
    for c in cands:
        try:
            return raw.decode(c)
        except Exception:
            continue
    return raw.decode("utf-8", "replace")


def norm(s):
    """全角の数字や英字をそろえ、空白をまとめる(言葉を探しやすくする)"""
    s = unicodedata.normalize("NFKC", s or "")
    return re.sub(r"\s+", " ", s).strip()


def html_lines(s):
    s = re.sub(r"(?s)<!--.*?-->", " ", s)
    s = re.sub(r"(?is)<(script|style|noscript|template)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</(p|li|h\d|div|tr|dd|dt|title|a)>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return [l for l in (norm(x) for x in s.split("\n")) if l]


PRICE = re.compile(r"\d[\d,]*\s*円")
NOT_NAME = re.compile(r"kcal|当たり|当り|発売|税込|価格|販売地域|発売地域|^※|^\d|ラインナップ|^NEW$|限定$|お取り扱い|取扱")


def price_items(text):
    """新商品のページ: 値段の行のすぐ上(3行まで)の、商品の名前らしい行を読む"""
    lines = html_lines(text)
    names, seen = [], set()
    for i, l in enumerate(lines):
        if not PRICE.search(l):
            continue
        for j in range(i - 1, max(-1, i - 4), -1):
            c = lines[j]
            if PRICE.search(c):
                break
            if NOT_NAME.search(c) or not (3 <= len(c) <= 90):
                continue
            if c not in seen:
                seen.add(c)
                names.append(c)
            break
    return names


def feed_items(text, today):
    """知らせ(RSS・RDF・Atom): 題名を読む。FEED_DAYS より古いものは読まない"""
    blocks = re.findall(r"(?is)<item\b[^>]*>(.*?)</item>", text) or re.findall(r"(?is)<entry\b[^>]*>(.*?)</entry>", text)
    out, seen = [], set()
    for b in blocks:
        t = re.search(r"(?is)<title[^>]*>(.*?)</title>", b)
        if not t:
            continue
        title = norm(html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<!\[CDATA\[(.*?)\]\]>", r"\1", t.group(1)))))
        d = feed_date(b)
        if d is not None and (today - d).days > FEED_DAYS:
            continue
        if title and title not in seen:
            seen.add(title)
            out.append(title)
    return out


def feed_date(block):
    m = re.search(r"(?is)<(dc:date|pubDate|updated|published)[^>]*>(.*?)</\1>", block)
    if not m:
        return None
    s = re.sub(r"(?s)<!\[CDATA\[(.*?)\]\]>", r"\1", m.group(2)).strip()
    try:
        if re.match(r"\d{4}-\d{2}-\d{2}", s):
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        else:
            d = email.utils.parsedate_to_datetime(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=JST)
        return d.astimezone(JST).date()
    except Exception:
        return None


# ---------------------------------------------------------------- 数える

def kinds_of(names, kinds):
    """当たった商品の名前から、どんな食べもの(おむすび・お弁当など)かを数える。多い順に3つまで"""
    count = {}
    for n in names:
        for label, words in kinds:
            if any(w in n for w in words):
                count[label] = count.get(label, 0) + 1
                break
    return [k for k, _ in sorted(count.items(), key=lambda x: (-x[1], [k for k, _ in kinds].index(x[0])))][:3]


def hits_of(topic, items):
    words, nots = topic.get("words", []), topic.get("not", [])
    out = []
    for t in items:
        if any(w in t for w in words) and not any(n in t for n in nots):
            out.append(t)
    return out


def days_between(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def line_for(topic, where, kinds):
    if "store" in where:
        if kinds and topic.get("storeLine"):
            return topic["storeLine"].format(where=WHERE_LABEL["store"], kinds="・".join(kinds))
        return topic.get("storePlain", "").format(where=WHERE_LABEL["store"])
    return topic.get("govLine", "")


def check_topics(D):
    """辞書の形を確かめる(だめな所があれば一覧で返す)"""
    bad = []
    ids = set()
    for t in D.get("topics", []):
        tid = t.get("id", "")
        if not re.fullmatch(r"[a-z0-9_]{1,40}", tid) or tid in ids:
            bad.append(f"id がおかしい: {tid}")
        ids.add(tid)
        for k in ("name", "what", "storeLine", "storePlain", "govLine"):
            if not t.get(k):
                bad.append(f"{tid}: {k} がない")
        if not t.get("words"):
            bad.append(f"{tid}: words がない")
        for k in ("for", "unclear", "tip", "care", "consult"):
            if not isinstance(t.get(k, []), list):
                bad.append(f"{tid}: {k} は並び(list)にする")
        for s in display_strings(t):
            if BANNED.search(s):
                bad.append(f"{tid}: 出してはいけない言葉 → {s}")
            if len(s) > 200:
                bad.append(f"{tid}: 長すぎる → {s[:40]}…")
        for k in ("storeLine",):
            if t.get(k) and ("{where}" not in t[k] or "{kinds}" not in t[k]):
                bad.append(f"{tid}: {k} に {{where}} と {{kinds}} を入れる")
        if t.get("storePlain") and "{where}" not in t["storePlain"]:
            bad.append(f"{tid}: storePlain に {{where}} を入れる")
    for w in D.get("watch", []):
        if not w.get("id") or not w.get("words"):
            bad.append(f"watch の形がおかしい: {w}")
    return bad


def display_strings(t):
    out = [t.get("name", ""), t.get("what", ""), t.get("storeLine", ""), t.get("storePlain", ""), t.get("govLine", "")]
    for k in ("for", "unclear", "tip", "care", "consult"):
        out += t.get(k, [])
    return [s for s in out if s]


# ---------------------------------------------------------------- 作る

def build(D, S, items_by_kind, today, prev_state, now_iso, source_log):
    today_s = today.isoformat()
    kinds = D.get("kinds", [])
    skip = D.get("skipTitles", [])
    gov_items = [t for t in items_by_kind.get("gov", []) if not any(x in t for x in skip)]
    store_items = items_by_kind.get("store", [])
    # まだ確かめていない話題の覚え書きは、辞書の watch にあるものだけ、60日まで残す
    watch_ids = {w["id"] for w in D.get("watch", [])}
    old_watch = {k: v for k, v in prev_state.get("watch", {}).items()
                 if k in watch_ids and days_between(v.get("last", today_s), today_s) <= 60}
    state = {"format": FORMAT, "updated": now_iso, "topics": {}, "watch": old_watch, "sources": source_log}
    out_topics = []
    for t in D["topics"]:
        sh, gh = hits_of(t, store_items), hits_of(t, gov_items)
        need = t.get("min", 2)
        hit = len(sh) >= need or len(gh) >= 1
        prev = prev_state.get("topics", {}).get(t["id"])
        cur = None
        if hit:
            where = (["store"] if len(sh) >= need else []) + (["gov"] if gh else [])
            k = kinds_of(sh, kinds) if "store" in where else []
            since = prev["since"] if prev and days_between(prev["last"], today_s) <= HOLD_DAYS else today_s
            cur = {"since": since, "last": today_s, "count": len(sh) + len(gh), "where": where, "kinds": k}
        elif prev and days_between(prev["last"], today_s) < HOLD_DAYS:
            cur = prev
        if cur:
            state["topics"][t["id"]] = cur
        lib = {k: t[k] for k in ("id", "name", "icon", "hue", "what", "for", "unclear", "tip", "care", "consult", "learn") if k in t}
        if cur:
            until = (dt.date.fromisoformat(cur["last"]) + dt.timedelta(days=HOLD_DAYS)).isoformat()
            lib["now"] = {
                "line": line_for(t, cur["where"], cur["kinds"]),
                "where": [WHERE_LABEL[w] for w in cur["where"]],
                "kinds": cur["kinds"],
                "count": cur["count"],
                "since": cur["since"],
                "until": until,
            }
        out_topics.append(lib)
        print(f"  {t['id']:<14} コンビニ {len(sh):>3}  国 {len(gh):>2}  {'→ いま話題' if cur else ''}")
        for x in (sh + gh)[:4]:
            print(f"      ・{x[:60]}")
    # まだ確かめていない話題: 数えてためておくだけ(アプリには出さない)
    for w in D.get("watch", []):
        n = len(hits_of(w, store_items)) + len(hits_of(w, gov_items))
        old = state["watch"].get(w["id"], {"days": 0})
        if n:
            state["watch"][w["id"]] = {"name": w.get("name", w["id"]), "last": today_s, "count": n,
                                       "days": old.get("days", 0) + (0 if old.get("last") == today_s else 1)}
            print(f"  (まだ確かめていない話題) {w['id']}: {n}")
    out_topics.sort(key=lambda x: (0 if "now" in x else 1, -(x.get("now", {}).get("count", 0))))
    today_json = {
        "format": FORMAT,
        "made": now_iso,
        "day": today_s,
        "freshUntil": (today + dt.timedelta(days=FRESH_DAYS)).isoformat(),
        "topics": out_topics,
    }
    return today_json, state


def check_output(j):
    bad = []
    for t in j["topics"]:
        strings = display_strings(t) + ([t["now"]["line"]] + t["now"]["where"] + t["now"]["kinds"] if "now" in t else [])
        for s in strings:
            if BANNED.search(s):
                bad.append(f"{t['id']}: {s}")
    return bad


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "..", "..", "trends"))
    ap.add_argument("--topics", default=os.path.join(HERE, "topics.json"))
    ap.add_argument("--sources", default=os.path.join(HERE, "sources.json"))
    ap.add_argument("--today", help="試しの日(YYYY-MM-DD)。ふだんは日本時間の今日")
    ap.add_argument("--pages", help="ネットに出ず、このフォルダに残したページを読む(試し用)")
    ap.add_argument("--save", help="読んだページを、このフォルダに残す(試し用)")
    ap.add_argument("--check", action="store_true", help="辞書だけを確かめる")
    a = ap.parse_args()

    with open(a.topics, encoding="utf-8") as f:
        D = json.load(f)
    bad = check_topics(D)
    if bad:
        print("辞書に直す所があります:\n  " + "\n  ".join(bad))
        sys.exit(2)
    if a.check:
        print(f"辞書は大丈夫です(話題 {len(D['topics'])}・まだ確かめていない話題 {len(D.get('watch', []))})")
        return
    with open(a.sources, encoding="utf-8") as f:
        S = json.load(f)["sources"]

    now = dt.datetime.now(JST).replace(microsecond=0)
    today = dt.date.fromisoformat(a.today) if a.today else now.date()
    now_iso = now.isoformat() if not a.today else f"{a.today}T06:00:00+09:00"
    os.makedirs(a.out, exist_ok=True)
    if a.save:
        os.makedirs(a.save, exist_ok=True)

    items_by_kind, log, ok = {"store": [], "gov": []}, {}, 0
    for i, s in enumerate(S):
        try:
            if a.pages:
                with open(os.path.join(a.pages, s["id"] + ".txt"), encoding="utf-8") as f:
                    text = f.read()
            else:
                if i:
                    time.sleep(WAIT_SEC)
                text = fetch(s["url"])
                if a.save:
                    with open(os.path.join(a.save, s["id"] + ".txt"), "w", encoding="utf-8") as f:
                        f.write(text)
            items = price_items(text) if s["how"] == "price" else feed_items(text, today)
            items_by_kind[s["kind"]] += [norm(x) for x in items]
            log[s["id"]] = {"ok": True, "items": len(items)}
            ok += 1
            print(f"読めた   {s['id']:<10} {len(items):>3}こ  {s['name']}")
        except Exception as e:
            log[s["id"]] = {"ok": False, "why": type(e).__name__}
            print(f"読めない {s['id']:<10} {type(e).__name__}: {str(e)[:80]}  {s['name']}")
    if ok == 0:
        print("1か所も読めなかったので、前のファイルのままにします")
        sys.exit(1)

    state_path = os.path.join(a.out, "state.json")
    prev = {}
    if os.path.exists(state_path):
        with open(state_path, encoding="utf-8") as f:
            prev = json.load(f)
    print(f"\n{today.isoformat()} の話題(コンビニ {len(items_by_kind['store'])}こ・国 {len(items_by_kind['gov'])}こ から)")
    today_json, state = build(D, S, items_by_kind, today, prev, now_iso, log)
    bad = check_output(today_json)
    if bad:
        print("出してはいけない言葉が入ったので、書きません:\n  " + "\n  ".join(bad))
        sys.exit(3)
    write_json(os.path.join(a.out, "today.json"), today_json)
    write_json(state_path, state)
    n = sum(1 for t in today_json["topics"] if "now" in t)
    print(f"\n書いた: today.json(いま話題 {n}こ・辞書 {len(today_json['topics'])}こ)・state.json")


if __name__ == "__main__":
    main()
