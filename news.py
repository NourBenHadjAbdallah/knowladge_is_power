"""
Knowledge is Power - Tech news, explained simply.

Collects big tech news from free RSS feeds, explains the hard words in plain
language (built-in dictionary + free Simple English Wikipedia + optional local
Ollama AI), builds a reading page, and shows a Windows notification.

Usage:
    python news.py               fetch news, update page, notify
    python news.py --no-notify   fetch news without notification
    python news.py --open        fetch, then open the reading page
    python news.py explain RSA   explain one word in the terminal

No paid services. Only the Python standard library.
"""
import base64
import datetime as dt
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
CONFIG = BASE / "config.json"
GLOSSARY = BASE / "glossary.json"
ARTICLES = DATA / "articles.json"
WIKI_CACHE = DATA / "wiki_cache.json"
PAGE = BASE / "Tech News Explained.html"
TEMPLATE = BASE / "page_template.html"
LOG = DATA / "last_run.log"

UA = "KnowledgeIsPower-NewsReader/1.0 (personal RSS reader; Python urllib)"

# Short uppercase words that are NOT tech terms (skip Wikipedia lookups)
ACRONYM_STOP = {
    "US", "USA", "UK", "EU", "UN", "CEO", "CFO", "CTO", "COO", "VP", "TV", "PM",
    "AM", "OK", "II", "III", "IV", "VI", "NYC", "LA", "DC", "SF", "BBC", "CNN",
    "FAQ", "PR", "HR", "ICYMI", "IMO", "LOL", "NBA", "NFL", "FIFA", "GOP", "MIT",
    "THE", "AND", "FOR", "NEW", "HN", "ASK", "SHOW", "TL", "DR", "WSJ", "NYT",
    "AP", "ET", "PT", "PST", "EST", "GMT", "UTC", "ID", "AD", "BC", "Q1", "Q2",
    "Q3", "Q4", "UAE", "FBI", "CIA", "NSA", "DOJ", "FTC", "FCC", "SEC", "IRS",
    "NASA", "WWDC", "CES", "MWC", "OS", "PC", "AI", "IT", "VS",
}

STOPWORDS = set("""a an the of to in on for and or but with from by at as is are was were be been
it its this that these those new how why what who will can could would should about after
over into than then they their them his her our your you we he she not more most just says
said says get gets got has have had out up down off now its it's here there one two three
""".split())


# ----------------------------------------------------------------- utilities

def log(msg):
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] {msg}"
    try:
        print(line)
    except Exception:
        pass  # pythonw has no console
    DATA.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def save_json(path, obj):
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def clean_text(raw):
    if not raw:
        return ""
    txt = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    txt = re.sub(r"(?s)<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    # Hacker News / some feeds add boilerplate
    txt = re.sub(r"(Article URL|Comments URL|Points|# Comments):.*$", "", txt).strip()
    txt = re.sub(r"The post .* appeared first on .*$", "", txt).strip()
    txt = re.sub(r"\s*(Read more|Continue reading)\.*\s*$", "", txt, flags=re.I).strip()
    return txt


def first_sentences(text, n=2, max_chars=420):
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"'])", text)
    out = " ".join(parts[:n]).strip()
    if len(out) > max_chars:
        out = out[:max_chars].rsplit(" ", 1)[0] + "…"
    return out


def parse_date(value):
    if not value:
        return None
    value = value.strip()
    try:
        d = parsedate_to_datetime(value)
    except Exception:
        try:
            d = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except Exception:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc).isoformat()


# ----------------------------------------------------------------- feeds

def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_feed(raw, source):
    root = ET.fromstring(raw)
    items = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        d = {"source": source}
        summary, content = "", ""
        for c in el:
            n = _local(c.tag)
            text = "".join(c.itertext()).strip()
            if n == "title":
                d["title"] = clean_text(text)
            elif n == "link":
                href = c.get("href")
                if href and c.get("rel", "alternate") == "alternate":
                    d.setdefault("link", href)
                elif text:
                    d.setdefault("link", text)
            elif n in ("description", "summary"):
                summary = summary or text
            elif n in ("content", "encoded"):
                content = content or text
            elif n in ("pubDate", "published", "updated", "date"):
                d.setdefault("date", parse_date(c.text or ""))
        d["summary"] = clean_text(summary or content)
        if d.get("title") and d.get("link"):
            items.append(d)
    return items


def fetch_all(cfg):
    out = []
    for feed in cfg["feeds"]:
        try:
            raw = http_get(feed["url"])
            items = parse_feed(raw, feed["name"])[: cfg.get("max_per_feed", 25)]
            out.extend(items)
            log(f"  {feed['name']}: {len(items)} articles")
        except Exception as e:
            log(f"  {feed['name']}: FAILED ({e.__class__.__name__}: {e})")
    return out


# ----------------------------------------------------------------- glossary matching

def build_matchers(glossary):
    matchers = []
    for key, entry in glossary["terms"].items():
        names = [entry["term"]] + entry.get("aliases", [])
        pats = []
        for name in names:
            esc = re.escape(name)
            if name.isupper() or entry.get("case_sensitive"):
                pats.append(re.compile(rf"\b{esc}s?\b"))
            else:
                pats.append(re.compile(rf"\b{esc}(?:s|es)?\b", re.I))
        matchers.append((key, pats))
    return matchers


def known_acronyms(glossary):
    s = set()
    for e in glossary["terms"].values():
        for name in [e["term"]] + e.get("aliases", []):
            if name.isupper():
                s.add(name)
    return s


def find_terms(text, matchers):
    found = []
    for key, pats in matchers:
        if any(p.search(text) for p in pats):
            found.append(key)
    return found


def find_unknown_acronyms(text, known):
    out = []
    for m in re.findall(r"\b([A-Z][A-Z0-9]{1,5})s?\b", text):
        if m in ACRONYM_STOP or m in known or m.isdigit() or not re.search(r"[A-Z]{2}", m):
            continue
        if m not in out:
            out.append(m)
    return out


# ----------------------------------------------------------------- Wikipedia (free)

def _fits_acronym(acronym, title):
    """True if the page title spells the acronym, e.g. FAA -> Federal Aviation Administration."""
    title = re.sub(r"\s*\(.*?\)", "", title)
    if title.upper().replace(" ", "").startswith(acronym):
        return True
    initials = "".join(w[0] for w in re.findall(r"[A-Za-z0-9]+", title)).upper()
    caps = "".join(re.findall(r"[A-Z0-9]", title))
    return initials == acronym or caps == acronym


def _wiki_summary(host, title):
    url = f"https://{host}/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_"))
    s = json.loads(http_get(url, 15))
    if s.get("type") == "disambiguation" or not s.get("extract"):
        return None
    return s


def wiki_lookup(term, cache, hint=None):
    key = term.lower()
    if key in cache:
        return cache[key]
    is_acronym = term.isupper()
    result = None
    for host in ("simple.wikipedia.org", "en.wikipedia.org"):
        try:
            s = None
            # 1) direct page (Wikipedia redirects acronyms like "FAA" to the full name)
            try:
                s = _wiki_summary(host, term)
                if s and is_acronym and not _fits_acronym(term, s.get("title", "")):
                    s = None
            except Exception:
                s = None
            # 2) search, but only accept a page whose title really matches
            if not s:
                q = urllib.parse.urlencode({"action": "query", "list": "search", "srlimit": 5,
                                            "format": "json", "srsearch": term})
                hits = json.loads(http_get(f"https://{host}/w/api.php?{q}", 15))["query"]["search"]
                for hit in hits:
                    title = hit["title"]
                    ok = _fits_acronym(term, title) if is_acronym else term.lower() in title.lower()
                    if ok:
                        s = _wiki_summary(host, title)
                        if s:
                            break
            if s:
                result = {
                    "term": term,
                    "title": s.get("title", term),
                    "simple": first_sentences(s["extract"], 2, 360),
                    "url": s.get("content_urls", {}).get("desktop", {}).get("page", ""),
                    "source": "Simple Wikipedia" if host.startswith("simple") else "Wikipedia",
                }
                break
        except Exception:
            continue
    cache[key] = result  # cache misses too (None) so we don't ask again
    return result


# ----------------------------------------------------------------- Ollama (free, local, optional)

def ollama_ready(cfg):
    o = cfg.get("ollama", {})
    if not o.get("enabled"):
        return False
    try:
        tags = json.loads(http_get(o.get("url", "http://127.0.0.1:11434") + "/api/tags", 3))
        names = [m["name"] for m in tags.get("models", [])]
        if not any(n == o["model"] or n.split(":")[0] == o["model"] for n in names):
            log(f"  Ollama is running but model '{o['model']}' is not downloaded. Run: ollama pull {o['model']}")
            return False
        return True
    except Exception:
        return False


def ollama_explain(cfg, art):
    o = cfg["ollama"]
    prompt = (
        "Explain this tech news to a curious 14-year-old who is not technical. "
        "Use very simple English, short sentences, one everyday comparison, and say why it matters. "
        "Maximum 4 sentences. If the headline sounds bigger than the facts, say so.\n\n"
        f"Headline: {art['title']}\nSummary: {art['summary'][:800]}"
    )
    body = json.dumps({"model": o["model"], "prompt": prompt, "stream": False,
                       "options": {"temperature": 0.3}}).encode()
    req = urllib.request.Request(o.get("url", "http://127.0.0.1:11434") + "/api/generate",
                                 data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read()).get("response", "").strip()


# ----------------------------------------------------------------- scoring

def title_tokens(title):
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 2 and w not in STOPWORDS}


def score_articles(arts, glossary):
    toks = [title_tokens(a["title"]) for a in arts]
    for i, a in enumerate(arts):
        coverage = set()
        for j, b in enumerate(arts):
            if i == j or a["source"] == b["source"] or not toks[i] or not toks[j]:
                continue
            overlap = len(toks[i] & toks[j]) / len(toks[i] | toks[j])
            if overlap >= 0.3:
                coverage.add(b["source"])
        companies = [t for t in a["terms"] if glossary["terms"][t]["category"] == "company"]
        a["coverage"] = sorted(coverage)
        a["score"] = len(coverage) * 3 + min(len(companies), 2) * 2 + min(len(a["terms"]), 5)
        a["big"] = a["score"] >= 8 or len(coverage) >= 2


# ----------------------------------------------------------------- notifications

TOAST_APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"


def windows_toast(title, body):
    x = lambda s: html.escape(s, quote=True)
    xml = (f'<toast activationType="protocol" launch="{x(PAGE.as_uri())}">'
           f'<visual><binding template="ToastGeneric"><text>{x(title)}</text><text>{x(body)}</text>'
           f'</binding></visual></toast>')
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null\n"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
        "$x.LoadXml(@'\n" + xml + "\n'@)\n"
        "$t = [Windows.UI.Notifications.ToastNotification]::new($x)\n"
        f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{TOAST_APP_ID}').Show($t)\n"
    )
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                    "-EncodedCommand", enc], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                   timeout=30)


def load_env():
    """Read KEY=value lines from the .env file next to this script."""
    env = {}
    try:
        for line in (BASE / ".env").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    # In the cloud, values come from GitHub Secrets as environment variables
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        if os.environ.get(k) and not env.get(k):
            env[k] = os.environ[k]
    return env


def telegram_settings(cfg):
    env = load_env()
    t = dict(cfg.get("telegram", {}))
    if env.get("TELEGRAM_BOT_TOKEN") and env.get("TELEGRAM_CHAT_ID"):
        t.update(enabled=True, bot_token=env["TELEGRAM_BOT_TOKEN"], chat_id=env["TELEGRAM_CHAT_ID"])
    return t


def telegram_story(a, glossary, wiki_cache):
    """One article as a nicely formatted Telegram message (HTML mode)."""
    e = lambda s: html.escape(str(s or ""), quote=False)
    topic = glossary["topics"].get(a["topics"][0], glossary["topics"]["general"])
    lines = [f"📰 <b>{e(a['title'])}</b>", f"<i>{e(a['source'])}</i>", "",
             f"<b>What happened:</b> {e(a['simple_summary'])}"]
    if a.get("ai_explanation"):
        lines += ["", f"🤖 <b>Simply put:</b> {e(a['ai_explanation'])}"]
    words = []
    for k in a["terms"]:
        t = glossary["terms"][k]
        if t["category"] != "company":
            words.append((t["term"], t["simple"]))
    for k in a.get("wiki_terms", []):
        w = wiki_cache.get(k)
        if w:
            words.append((w["term"], w["simple"]))
    if words:
        lines += ["", "📖 <b>Words to know:</b>"]
        for term, simple in words[:3]:
            short = first_sentences(simple, 1, 200)
            lines.append(f"• <b>{e(term)}</b>: {e(short)}")
    lines += ["", f"💡 <b>Why it matters:</b> {e(topic['why'])}",
              f"🗣 {e(topic['talk'])}", "", f"<a href=\"{e(a['link'])}\">Read the full article</a>"]
    return "\n".join(lines)[:4000]


def telegram_send(cfg, text, html_mode=False):
    t = telegram_settings(cfg)
    if not (t.get("enabled") and t.get("bot_token") and t.get("chat_id")):
        return
    fields = {"chat_id": t["chat_id"], "text": text, "disable_web_page_preview": "true"}
    if html_mode:
        fields["parse_mode"] = "HTML"
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{t['bot_token']}/sendMessage", data=data)
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except urllib.error.HTTPError as e:
        try:
            reason = json.loads(e.read()).get("description", "")
        except Exception:
            reason = ""
        raise RuntimeError(f"Telegram said: {e.code} {reason}") from None


def find_chat_id():
    """Read the token from .env, ask Telegram who messaged the bot, save the chat ID in .env."""
    token = load_env().get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        print("First put your bot token in the .env file (TELEGRAM_BOT_TOKEN=...).")
        return
    try:
        data = json.loads(http_get(f"https://api.telegram.org/bot{token}/getUpdates", 20))
    except urllib.error.HTTPError as e:
        print(f"Telegram refused the token ({e.code}). Check you copied the whole token from @BotFather.")
        return
    chats = {}
    for u in data.get("result", []):
        msg = u.get("message") or u.get("edited_message") or u.get("channel_post") or {}
        chat = msg.get("chat")
        if chat:
            chats[chat["id"]] = chat.get("first_name") or chat.get("title") or chat.get("username") or ""
    if not chats:
        print("No messages found. Open your bot in Telegram, press START (or send 'hi'), then run this again.")
        return
    chat_id, name = list(chats.items())[-1]
    env_path = BASE / ".env"
    text = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    if re.search(r"(?m)^TELEGRAM_CHAT_ID=.*$", text):
        text = re.sub(r"(?m)^TELEGRAM_CHAT_ID=.*$", f"TELEGRAM_CHAT_ID={chat_id}", text)
    else:
        text += f"\nTELEGRAM_CHAT_ID={chat_id}\n"
    env_path.write_text(text, encoding="utf-8")
    print(f"Found your chat ID: {chat_id} ({name}). Saved it in .env.")
    print("Now run:  python news.py test-telegram")


IN_CLOUD = os.environ.get("GITHUB_ACTIONS") == "true"


def notify(cfg, new_big, glossary):
    if not new_big:
        return
    if not IN_CLOUD and sys.platform == "win32":
        top = new_big[0]
        words = ", ".join(glossary["terms"][k]["term"] for k in top["terms"][:3])
        extra = f" (+{len(new_big) - 1} more big stories)" if len(new_big) > 1 else ""
        body = (f"Words to learn: {words}. " if words else "") + "Click to read it explained simply." + extra
        try:
            windows_toast("📰 " + top["title"][:110], body)
        except Exception as e:
            log(f"  Windows notification failed: {e}")
    # When the cloud (GitHub Actions) sends Telegram, the PC doesn't, to avoid duplicates
    if IN_CLOUD or cfg.get("telegram_sender", "pc") != "cloud":
        send_telegram_stories(cfg, new_big, glossary)


def send_telegram_stories(cfg, stories, glossary):
    if not stories or not telegram_settings(cfg).get("enabled"):
        return 0
    wiki_cache = load_json(WIKI_CACHE, {})
    sent = 0
    for a in stories:
        try:
            telegram_send(cfg, telegram_story(a, glossary, wiki_cache), html_mode=True)
            sent += 1
        except Exception as e:
            log(f"  Telegram failed: {e}")
            break
    return sent


# ----------------------------------------------------------------- page

def build_page(articles, glossary, wiki_cache):
    template = TEMPLATE.read_text(encoding="utf-8")
    payload = {
        "updated": dt.datetime.now().strftime("%A %d %B %Y, %H:%M"),
        "articles": articles,
        "terms": glossary["terms"],
        "topics": glossary["topics"],
        "wiki": {k: v for k, v in wiki_cache.items() if v},
    }
    blob = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    PAGE.write_text(template.replace("/*__DATA__*/null", blob), encoding="utf-8")


# ----------------------------------------------------------------- main

def explain_word(word):
    glossary = load_json(GLOSSARY, {})
    matchers = build_matchers(glossary)
    for key in find_terms(word, matchers):
        e = glossary["terms"][key]
        print(f"\n{e['term']}\n{'-' * len(e['term'])}")
        print(f"What it is:   {e['simple']}")
        if e.get("analogy"):
            print(f"Think of it:  {e['analogy']}")
        if e.get("why"):
            print(f"Why it matters: {e['why']}")
        return
    cache = load_json(WIKI_CACHE, {})
    r = wiki_lookup(word, cache)
    save_json(WIKI_CACHE, cache)
    if r:
        print(f"\n{r['title']} (from {r['source']})\n{r['simple']}\n{r['url']}")
    else:
        print(f"Sorry, I couldn't find a simple explanation for '{word}'.")


def run(notify_user=True, open_page=False):
    cfg = load_json(CONFIG, {})
    glossary = load_json(GLOSSARY, {})
    store = load_json(ARTICLES, [])
    wiki_cache = load_json(WIKI_CACHE, {})
    seen = {a["id"] for a in store}
    matchers = build_matchers(glossary)
    known = known_acronyms(glossary)

    log("Fetching news...")
    fetched = fetch_all(cfg)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    new = []
    batch_ids = set()
    for a in fetched:
        a["id"] = hashlib.sha1(a["link"].encode()).hexdigest()[:12]
        if a["id"] in seen or a["id"] in batch_ids:
            continue
        batch_ids.add(a["id"])
        text = f"{a['title']}. {a['summary']}"
        a["date"] = a.get("date") or now
        a["fetched"] = now
        a["simple_summary"] = first_sentences(a["summary"]) or a["title"]
        a["terms"] = find_terms(text, matchers)
        a["unknown"] = find_unknown_acronyms(text, known)
        topics = []
        for k in a["terms"]:
            c = glossary["terms"][k]["category"]
            if c != "company" and c not in topics:
                topics.append(c)
        a["topics"] = topics or ["general"]
        a["ai_explanation"] = ""
        new.append(a)

    # Look up unknown acronyms on free Wikipedia (limited per run)
    budget = cfg.get("max_wiki_lookups_per_run", 15)
    for a in new:
        found = []
        for ac in a["unknown"]:
            if ac.lower() not in wiki_cache:
                if budget <= 0:
                    continue
                budget -= 1
            r = wiki_lookup(ac, wiki_cache)
            if r:
                found.append(ac.lower())
        a["wiki_terms"] = found
        a.pop("unknown", None)

    # Score using everything recent (so coverage across sources counts)
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).isoformat()
    recent = new + [s for s in store if s.get("fetched", "") >= cutoff]
    score_articles(recent, glossary)

    # Optional free local AI explanations for the top new stories
    new.sort(key=lambda a: a["score"], reverse=True)
    if new and ollama_ready(cfg):
        n = cfg["ollama"].get("max_per_run", 5)
        log(f"Asking local Ollama to explain top {min(n, len(new))} stories...")
        for a in new[:n]:
            try:
                a["ai_explanation"] = ollama_explain(cfg, a)
            except Exception as e:
                log(f"  Ollama failed: {e}")
                break

    store = new + store
    store.sort(key=lambda a: a.get("date", ""), reverse=True)
    store = store[: cfg.get("keep_articles", 400)]
    save_json(ARTICLES, store)
    save_json(WIKI_CACHE, wiki_cache)
    build_page(store, glossary, wiki_cache)

    first_run = not seen
    new_big = [a for a in new if a["big"]][: cfg.get("max_notifications", 3)]
    log(f"Done: {len(new)} new articles, {len(new_big)} big ones. Page: {PAGE.name}")
    if notify_user:
        if first_run and new and not IN_CLOUD:
            windows_safe(lambda: windows_toast("📰 Your tech news reader is ready",
                                               f"{len(new)} articles explained simply. Click to start reading."))
        else:
            notify(cfg, new_big, glossary)
    if open_page:
        subprocess.run(["cmd", "/c", "start", "", str(PAGE)])


def windows_safe(fn):
    try:
        fn()
    except Exception as e:
        log(f"  Notification failed: {e}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "telegram-digest":
        # Send today's top big stories to Telegram right now
        cfg, glossary = load_json(CONFIG, {}), load_json(GLOSSARY, {})
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=36)).isoformat()
        arts = [a for a in load_json(ARTICLES, []) if a.get("date", "") >= cutoff]
        arts.sort(key=lambda a: a.get("score", 0), reverse=True)
        n = send_telegram_stories(cfg, arts[: cfg.get("max_notifications", 3)], glossary)
        print(f"Sent {n} stories to Telegram.")
    elif args and args[0] == "get-chat-id":
        find_chat_id()
    elif args and args[0] == "test-telegram":
        cfg = load_json(CONFIG, {})
        if not telegram_settings(cfg).get("enabled"):
            print("Telegram is not set up: fill TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in the .env file.")
        else:
            try:
                telegram_send(cfg, "✅ Tech News Explained is connected! You'll get big tech news here, explained simply.")
                print("Test message sent. Check Telegram.")
            except RuntimeError as e:
                print(e)
                print("Tip: run  python news.py get-chat-id  to fill in the right chat ID automatically.")
    elif args and args[0] == "explain":
        explain_word(" ".join(args[1:]) or "RSA")
    else:
        try:
            run(notify_user="--no-notify" not in args, open_page="--open" in args)
        except Exception as e:
            log(f"ERROR: {e.__class__.__name__}: {e}")
            raise
