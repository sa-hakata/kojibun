#!/usr/bin/env python3
"""こじぶんの「話題の食べもの」を作る、毎朝の係。

GitHub の上で毎朝3時17分(日本時間)に動く。この Mac でも試せる:

  python3 -I trends.py --out ../試し                 18か所を読んで、試しのフォルダに書く
  python3 -I trends.py --out ../試し --save ../試し/pages   読んだページも残す(あとで同じページで試せる)
  python3 -I trends.py --out ../試し --pages ../試し/pages  ネットに出ず、残したページで試す
  python3 -I trends.py --check                         辞書(topics.json)だけを確かめる

読む: sources.json(読む18か所)・topics.json(確かめた話題の辞書。scripts/build_trends.py が作る)・前の state.json
書く: today.json(アプリが読む)・state.json(話題が出はじめた日など、係の覚え書き)

読む所は3つの種類(sources.json の kind):
  store = コンビニの新商品(6か所)  gov = 国の知らせ(4か所)  media = 健康や食の記事(雑誌・新聞の8か所。2026-12-19 から)
  記事は、1つの所で、食べものや健康の分類の一覧(RSS)をいくつか読むことがある(sources.json の urls)。
  cats がある所は、その分類の記事だけを読む。2026-12-19 の夜から、記事の短い紹介文(RSS の description)も見る。

決まり:
- 読むのは、新商品の名前と、知らせの題名と、記事の題名と短い紹介文だけ。文は写さない。アプリに出す文は、すべて辞書の確かめた文。
- 店や役所、記事を出した所の名前は today.json に書かない(こじぶんの画面に出どころの名前を出さない決まり)。
- 記事は、ここ MEDIA_DAYS 日のうちに、MEDIA_MIN か所(雑誌・新聞)以上に出た話題だけを「いま話題」にする。
  1か所がたくさん書いても話題にしない。値上げ・旅・人事などの記事は数えない(topics.json の skipArticles。題名で見る)。
- 話題ごとに、どこで数えるかを決める(topics.json の read。ない時は3つとも)。旬のある話題は months の月だけ数える。
- 「いま話題」の1行は、記事 → コンビニ → 国の知らせ の順に、1つだけ言う。「いま話題」は、多い順に MAX_NOW こまで出す。
- 記事の題名や紹介文は state.json にも残さない(話題ごとに「どの所に、最後にいつの記事で出たか」の日だけを残す)。
  GitHub の上で動く時は、記事の題名を記録(だれでも見られる)に書き出さない。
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
FEED_DAYS = 10         # 国の知らせ(RSS)は、この日数より古いものは読まない
MEDIA_DAYS = 14        # 記事は、この日数より古いものは読まない
MEDIA_MIN = 2          # 記事は、MEDIA_DAYS のうちに、この数の所(雑誌・新聞)に出た話題だけを「いま話題」にする
MAX_NOW = 6            # 「いま話題」として出すのは、多い順にこの数まで
MAX_TOPICS = 40        # アプリが読む話題の数の上限(iOS/Trends.swift と同じ)
BODY_MAX = 600         # 記事の紹介文は、はじめのこの字数だけを見る
MAX_BYTES = 3_000_000
WAIT_SEC = 2.0

WHERE_LABEL = {"store": "コンビニの新商品", "media": "健康や食の記事", "gov": "国の知らせ"}
KINDS = ("store", "media", "gov")
ON_GITHUB = os.environ.get("GITHUB_ACTIONS") == "true"
# today.json の画面に出る文に、あってはいけない言葉(店・役所・記事を出した所・出どころの名前)
BANNED = re.compile(
    r"セブン|ファミリーマート|ファミマ|ローソン|ミニストップ|ヤマザキ|農林水産省|農水省|消費者庁|厚生労働省|厚労省|政府広報|内閣府|"
    r"栄養と料理|女子栄養|マガジンハウス|オレンジページ|FYTTE|ESSE|扶桑社|All ?About|オールアバウト|ワン・パブリッシング|食糧新聞|食品新聞|"
    r"学会|WHO|NIH|eJIM|HFNet|ヘルスネット|健康日本21|食事摂取基準|ガイドライン|論文|研究で|調査で|https?://|"
    r"診断|治る|治す|治ら|治り|治療")
# 画面に出る文に、「です・ます」を残さない(こじぶんは「〜だよ」で話す。scripts/build_trends.py と同じ決まり)
POLITE = re.compile(r"(です|ます|ません|ました|でした|ましょう|ください)(?=[)）]?。|[)）]?$)")
# 話題の文の並び。pick は「ぼくなら、こう選ぶ」(1〜2こ。2026-12-19)
LIST_KEYS = ("for", "unclear", "pick", "tip", "care", "consult")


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


def feed_entries(text, today):
    """知らせや記事(RSS・RDF・Atom): 題名と日付(ない時は None)を読む。FEED_DAYS より古いものは読まない"""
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
            out.append((title, d))
    return out


def feed_items(text, today):
    """知らせ(RSS・RDF・Atom): 題名だけを読む"""
    return [t for t, _ in feed_entries(text, today)]


def tag_text(block, name):
    """RSS の1つの記事の中の、name の中身を文字だけにする(CDATA・HTML のしるしをとる)"""
    m = re.search(r"(?is)<" + name + r"\b[^>]*>(.*?)</" + name + r">", block)
    if not m:
        return ""
    s = html.unescape(re.sub(r"(?s)<!\[CDATA\[(.*?)\]\]>", r"\1", m.group(1)))
    return norm(html.unescape(re.sub(r"(?s)<[^>]+>", " ", s)))


def categories_of(block):
    """記事の分類(RSS の category・Atom の category term)"""
    cats = [norm(html.unescape(re.sub(r"(?s)<!\[CDATA\[(.*?)\]\]>", r"\1", c)))
            for c in re.findall(r"(?is)<category\b[^>]*>(.*?)</category>", block)]
    cats += [norm(html.unescape(c)) for c in re.findall(r'(?is)<category\b[^>]*\bterm=["\']([^"\']+)["\']', block)]
    return [c for c in cats if c]


def media_entries(text, today, cats=None):
    """記事(RSS・RDF・Atom): (題名, 短い紹介文, 日付)。MEDIA_DAYS より古い記事と、cats の分類にない記事は読まない。
    紹介文ははじめの BODY_MAX 字だけ。話題を数えるのに使うだけで、どこにも書き出さない"""
    blocks = re.findall(r"(?is)<item\b[^>]*>(.*?)</item>", text) or re.findall(r"(?is)<entry\b[^>]*>(.*?)</entry>", text)
    out, seen = [], set()
    for b in blocks:
        title = tag_text(b, "title")
        if not title or title in seen:
            continue
        d = feed_date(b)
        if d is not None and (today - d).days > MEDIA_DAYS:
            continue
        if cats and not any(c in cats for c in categories_of(b)):
            continue
        body = tag_text(b, "description") or tag_text(b, "summary")
        seen.add(title)
        out.append((title, body[:BODY_MAX], d))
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
    """words のどれかが入っているもの。not の言葉は、先に消してから探す
    (「発酵バター」の「発酵」や、「ボーナス」の「ナス」は数えない。同じ文の中の、ほかの言葉は数える)"""
    words, nots = topic.get("words", []), topic.get("not", [])
    out = []
    for t in items:
        s = t
        for n in nots:
            s = s.replace(n, " ")
        if any(w in s for w in words):
            out.append(t)
    return out


def reads(topic):
    """この話題を、どこで数えるか(topics.json の read。ない時は3つとも)"""
    return set(topic.get("read") or KINDS)


def in_season(topic, today):
    """旬のある話題(months)は、その月だけ数える"""
    return not topic.get("months") or today.month in topic["months"]


def media_text(title, body):
    return title + " " + body


def days_between(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def join_kinds(kinds):
    """食べものの種類を「お弁当やおむすび、サラダ」のように並べる(文の中では「・」でまとめない決まり)"""
    if len(kinds) <= 1:
        return "".join(kinds)
    return kinds[0] + "や" + "、".join(kinds[1:])


def line_for(topic, where, kinds):
    """いま話題の1行。where のはじめ(記事 → コンビニ → 国の知らせ の順にならべてある)の1つだけを言う。
    前の覚え書きから引きつぐ話題は、前の順のままのことがある"""
    first = where[0] if where else "media"
    if first == "store":
        if kinds and topic.get("storeLine"):
            return topic["storeLine"].format(where=WHERE_LABEL["store"], kinds=join_kinds(kinds))
        return topic.get("storePlain", "").format(where=WHERE_LABEL["store"])
    if first == "gov":
        return topic.get("govLine", "")
    return topic.get("mediaLine", "")


def media_seen(topic, media, skip, prev, today, media_ids):
    """記事: この話題が「どの所に、最後にいつの記事で出たか」(題名や紹介文は残さない)。
    前の覚え書きに今日読んだ分を足し、MEDIA_DAYS より前のものと、もう読まない所のものは消す"""
    seen = {sid: d for sid, d in (prev or {}).items() if sid in media_ids}
    for sid, entries in media.items():
        days = [min(d or today, today) for title, body, d in entries
                if not any(x in title for x in skip) and hits_of(topic, [media_text(title, body)])]
        if days:
            newest = max(days).isoformat()
            seen[sid] = max(seen.get(sid, newest), newest)
    today_s = today.isoformat()
    return {sid: d for sid, d in sorted(seen.items()) if 0 <= days_between(d, today_s) <= MEDIA_DAYS}


def media_titles(topic, media, skip):
    """試しの時に見る、当たった記事の題名(GitHub の上では出さない)"""
    return [(sid, title) for sid, entries in media.items() for title, body, _ in entries
            if not any(x in title for x in skip) and hits_of(topic, [media_text(title, body)])]


def check_topics(D):
    """辞書の形を確かめる(だめな所があれば一覧で返す)"""
    bad = []
    ids = set()
    if len(D.get("topics", [])) > MAX_TOPICS:
        bad.append(f"話題が {len(D['topics'])}こ。アプリが読むのは {MAX_TOPICS}こまで")
    for t in D.get("topics", []):
        tid = t.get("id", "")
        if not re.fullmatch(r"[a-z0-9_]{1,40}", tid) or tid in ids:
            bad.append(f"id がおかしい: {tid}")
        ids.add(tid)
        rd = t.get("read")
        if rd is not None and (not isinstance(rd, list) or not rd or any(r not in KINDS for r in rd)):
            bad.append(f"{tid}: read は store・media・gov の並びにする")
        rd = reads(t) & set(KINDS)
        ms = t.get("months")
        if ms is not None and (not isinstance(ms, list) or not ms or any(not isinstance(m, int) or not 1 <= m <= 12 for m in ms)):
            bad.append(f"{tid}: months は 1〜12 の並びにする")
        need = (["name", "what"] + (["storeLine", "storePlain"] if "store" in rd else []) + (["govLine"] if "gov" in rd else [])
                + (["mediaLine"] if "media" in rd else []))
        for k in need:
            if not t.get(k):
                bad.append(f"{tid}: {k} がない")
        if not t.get("words"):
            bad.append(f"{tid}: words がない")
        for k in LIST_KEYS:
            if not isinstance(t.get(k, []), list):
                bad.append(f"{tid}: {k} は並び(list)にする")
        if isinstance(t.get("pick", []), list) and len(t.get("pick", [])) > 2:
            bad.append(f"{tid}: pick は2こまで")
        for s in display_strings(t):
            if BANNED.search(s):
                bad.append(f"{tid}: 出してはいけない言葉 → {s}")
            if POLITE.search(s):
                bad.append(f"{tid}: 「です・ます」が残っている → {s}")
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
    out = [t.get("name", ""), t.get("what", ""), t.get("storeLine", ""), t.get("storePlain", ""), t.get("govLine", ""),
           t.get("mediaLine", "")]
    for k in LIST_KEYS:
        out += t.get(k, [])
    return [s for s in out if s]


# ---------------------------------------------------------------- 作る

def build(D, S, items_by_kind, today, prev_state, now_iso, source_log, media=None):
    """media: 記事の所ごとの (題名, 日付) の並び({所の id: [...]})"""
    today_s = today.isoformat()
    kinds = D.get("kinds", [])
    skip = D.get("skipTitles", [])
    skip_media = D.get("skipArticles", [])
    gov_items = [t for t in items_by_kind.get("gov", []) if not any(x in t for x in skip)]
    store_items = items_by_kind.get("store", [])
    media = media or {}
    media_ids = {s["id"] for s in S if s.get("kind") == "media"}
    prev_media = prev_state.get("media", {})
    # まだ確かめていない話題の覚え書きは、辞書の watch にあるものだけ、60日まで残す
    watch_ids = {w["id"] for w in D.get("watch", [])}
    old_watch = {k: v for k, v in prev_state.get("watch", {}).items()
                 if k in watch_ids and days_between(v.get("last", today_s), today_s) <= 60}
    state = {"format": FORMAT, "updated": now_iso, "topics": {}, "watch": old_watch, "media": {}, "sources": source_log}
    out_topics, curs = [], {}
    for t in D["topics"]:
        rd, season_ok = reads(t), in_season(t, today)
        sh = hits_of(t, store_items) if "store" in rd and season_ok else []
        gh = hits_of(t, gov_items) if "gov" in rd and season_ok else []
        mseen = media_seen(t, media, skip_media, prev_media.get(t["id"]), today, media_ids) if "media" in rd else {}
        if mseen:
            state["media"][t["id"]] = mseen
        need = t.get("min", 2)
        s_hit, g_hit, m_hit = len(sh) >= need, len(gh) >= 1, season_ok and len(mseen) >= MEDIA_MIN
        prev = prev_state.get("topics", {}).get(t["id"])
        cur = None
        if s_hit or g_hit or m_hit:
            # 記事 → コンビニ → 国の知らせ の順(はじめの1つが「いま話題」の1行になる)
            where = (["media"] if m_hit else []) + (["store"] if s_hit else []) + (["gov"] if g_hit else [])
            k = kinds_of(sh, kinds) if where[0] == "store" else []
            since = prev["since"] if prev and days_between(prev["last"], today_s) <= HOLD_DAYS else today_s
            # 多さ: 記事は1か所で5、国の知らせは1つで3、コンビニは1つで1(10まで)
            score = (5 * len(mseen) if m_hit else 0) + (min(len(sh), 10) if s_hit else 0) + 3 * len(gh)
            cur = {"since": since, "last": today_s, "count": score, "where": where, "kinds": k}
        elif prev and days_between(prev["last"], today_s) < HOLD_DAYS:
            cur = prev
        if cur:
            state["topics"][t["id"]] = cur
            curs[t["id"]] = cur
        lib = {k: t[k] for k in ("id", "name", "icon", "hue", "what", "for", "unclear", "pick", "tip", "care", "consult", "learn") if k in t}
        out_topics.append((t, lib))
        print(f"  {t['id']:<14} コンビニ {len(sh):>3}  国 {len(gh):>2}  記事 {len(mseen)}か所"
              f"{' (' + ' '.join(sorted(mseen)) + ')' if mseen else ''}{'  (旬の月の外)' if not season_ok else ''}"
              f"  {'→ いま話題' if cur else ''}")
        for x in (sh + gh)[:4]:
            print(f"      ・{x[:60]}")
        if not ON_GITHUB:
            for sid, x in media_titles(t, media, skip_media)[:6]:
                print(f"      ・[{sid}] {x[:60]}")
    # 「いま話題」として出すのは、今日も出ていたもの → 多いもの の順に MAX_NOW こまで(ほかは覚え書きにだけ残す)
    shown = {tid for tid, _ in sorted(curs.items(), key=lambda x: (x[1]["last"], x[1]["count"]), reverse=True)[:MAX_NOW]}
    for t, lib in out_topics:
        cur = curs.get(t["id"])
        if cur and t["id"] in shown:
            until = (dt.date.fromisoformat(cur["last"]) + dt.timedelta(days=HOLD_DAYS)).isoformat()
            lib["now"] = {
                "line": line_for(t, cur["where"], cur["kinds"]),
                "where": [WHERE_LABEL[w] for w in cur["where"]],
                "kinds": cur["kinds"],
                "count": cur["count"],
                "since": cur["since"],
                "until": until,
            }
    if len(curs) > len(shown):
        print(f"  (いま話題は {len(curs)}こ。多い {MAX_NOW}こだけを出す: {' '.join(sorted(shown))})")
    out_topics = [lib for _, lib in out_topics]
    # まだ確かめていない話題: 数えてためておくだけ(アプリには出さない)
    for w in D.get("watch", []):
        mseen = media_seen(w, media, skip_media, prev_media.get(w["id"]), today, media_ids)
        if mseen:
            state["media"][w["id"]] = mseen
        n = (len(hits_of(w, store_items)) + len(hits_of(w, gov_items))
             + len(media_titles(w, media, skip_media)))
        old = state["watch"].get(w["id"], {"days": 0})
        if n:
            state["watch"][w["id"]] = {"name": w.get("name", w["id"]), "last": today_s, "count": n,
                                       "days": old.get("days", 0) + (0 if old.get("last") == today_s else 1)}
            print(f"  (まだ確かめていない話題) {w['id']}: {n}  記事 {len(mseen)}か所")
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
            if BANNED.search(s) or POLITE.search(s):
                bad.append(f"{t['id']}: {s}")
    return bad


def urls_of(s):
    """読む所の一覧の URL(記事の所は urls にいくつか書ける)"""
    return s.get("urls") or ([s["url"]] if s.get("url") else [])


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
    bad = [s.get("id", "?") for s in S if s.get("kind") not in KINDS or s.get("how") not in ("price", "feed")
           or (s.get("kind") == "media" and s.get("how") != "feed") or not urls_of(s)
           or ((s.get("urls") or s.get("cats")) and s.get("kind") != "media")]
    if bad or len({s["id"] for s in S}) != len(S):
        print("sources.json に直す所があります: " + (", ".join(bad) or "id が重なっている"))
        sys.exit(2)

    now = dt.datetime.now(JST).replace(microsecond=0)
    today = dt.date.fromisoformat(a.today) if a.today else now.date()
    now_iso = now.isoformat() if not a.today else f"{a.today}T06:00:00+09:00"
    os.makedirs(a.out, exist_ok=True)
    if a.save:
        os.makedirs(a.save, exist_ok=True)

    items_by_kind, media, log, ok, fetched = {k: [] for k in KINDS}, {}, {}, 0, 0
    for s in S:
        urls = urls_of(s)
        texts, failed = [], []
        for j, url in enumerate(urls):
            name = s["id"] + (f"-{j + 1}" if len(urls) > 1 else "") + ".txt"
            try:
                if a.pages:
                    with open(os.path.join(a.pages, name), encoding="utf-8") as f:
                        text = f.read()
                else:
                    if fetched:
                        time.sleep(WAIT_SEC)
                    fetched += 1
                    text = fetch(url)
                    if a.save:
                        with open(os.path.join(a.save, name), "w", encoding="utf-8") as f:
                            f.write(text)
                texts.append(text)
            except Exception as e:
                failed.append(type(e).__name__)
                print(f"読めない {s['id']:<10} {type(e).__name__}: {str(e)[:80]}  {s['name']}"
                      + (f"({j + 1}つめの一覧)" if len(urls) > 1 else ""))
        if not texts:
            log[s["id"]] = {"ok": False, "why": failed[0] if failed else "?"}
            continue
        try:
            if s["kind"] == "media":
                # 1つの所の、いくつかの一覧をまとめる(同じ題名の記事は1つに数える)
                entries, seen = [], set()
                for text in texts:
                    for title, body, d in media_entries(text, today, s.get("cats")):
                        if title not in seen:
                            seen.add(title)
                            entries.append((title, body, d))
                media[s["id"]] = entries
                items = [x for x, _, _ in entries]
            else:
                text = texts[0]
                items = price_items(text) if s["how"] == "price" else feed_items(text, today)
            items_by_kind[s["kind"]] += [norm(x) for x in items]
            log[s["id"]] = {"ok": True, "items": len(items)}
            if failed:
                log[s["id"]]["failedLists"] = len(failed)
            ok += 1
            print(f"読めた   {s['id']:<10} {len(items):>3}こ  {s['name']}"
                  + (f"(一覧 {len(texts)}つ)" if len(urls) > 1 else ""))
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
    print(f"\n{today.isoformat()} の話題(コンビニ {len(items_by_kind['store'])}こ・記事 {len(items_by_kind['media'])}こ"
          f"・国 {len(items_by_kind['gov'])}こ から)")
    today_json, state = build(D, S, items_by_kind, today, prev, now_iso, log, media)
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
