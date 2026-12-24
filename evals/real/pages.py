"""Made-up copies of the sites in the user's requests. Built like the real ones where it matters: links inside
headings, posts that are pressable as a whole, sidebars with the same names. No network."""
from __future__ import annotations

from html import escape as e
from urllib.parse import parse_qs, urlsplit

from .long_pages import LONG_SITES

VIDEOS = [
    ("Theo - t3․gg", "It finally happened...", "24 minutes", "178K views", "14 hours ago"),
    ("The Christo Files", "Exposing a Celebrity Chef's Dark Secret", "24 minutes", "171K views", "3 days ago"),
    ("SuperSaf", "Which SMARTPHONES Do We Actually Use? 2026/2027 Edition", "31 minutes", "362K views", "5 days ago"),
    ("fern", "China’s Plan to Invade Taiwan", "37 minutes", "910K views", "12 hours ago"),
    ("Snazzy Labs", "5 Gadgets I Should’ve Told You About Sooner", "22 minutes", "197K views", "3 days ago"),
    ("jakkuh", "I spent $2317 to plant 2000 garlic plants.", "22 minutes", "670K views", "3 days ago"),
]
CHANNELS = ["WAN Show", "Daily Dose Of Internet", "Marques Brownlee", "Linus Tech Tips", "808", "MrMobile", "fern",
            "Yes Theory", "Mrwhosetheboss", "WVFRM Podcast", "Will Tennyson", "Snazzy Labs", "ohnepixel"]
CHIPS = ["All", "Gaming", "Software Engineering", "Podcasts", "Computer Hardware", "Apple", "Music", "xQc", "Mixes",
         "Test drives", "Android", "Whispering", "Live", "Recently uploaded", "Watched"]
POSTS = [
    ("r/Jetbrains", "I understand what JetBrains is doing, but I'm not happy about it", "2 hr. ago", "212", "88"),
    ("r/buildapc", "Is 16 GB of video memory still enough for 1440p?", "5 hr. ago", "1.1K", "430"),
    ("r/espoo", "Best place for a long run in the forest?", "7 hr. ago", "64", "31"),
]
RECENT = [("r/OneNote", "Why does it fail when adding space by spacebar"), ("r/OneNote", "What's the best notes app"),
          ("r/macapps", "Window managers in 2026"), ("r/LocalLLaMA", "Small models for tool calling")]
TWEETS = [("Mara Lind", "@maralind", "The new tram line opens on Monday, and it is already late.", "2h"),
          ("Chip Notes", "@chipnotes", "Our teardown of the new laptop is up. The battery is glued in again.", "4h"),
          ("Otso", "@otsoruns", "Ran 21 km before breakfast. Do not recommend.", "6h")]
MAILS = [("Nordic Rail", "Your ticket to Tampere", "Your trip on Friday is confirmed", "9:41"),
         ("Anna Berg", "Dinner on Saturday?", "Hey, are you two free this weekend", "9:02"),
         ("GitHub", "[pocket-notes] Build failed", "The workflow run failed on main", "8:30"),
         ("Gym", "Your membership renews soon", "Nothing to do, just so you know", "Dec 21"),
         ("Tom Hale", "Invoice for November", "Attached as promised", "Dec 20")]
MAILS += [(who, subject, "Hello, a short note about this. Have a look when you have the time", f"Dec {19 - i // 2}")
          for i, (who, subject) in enumerate([
              ("City Library", "Two books are due next week"), ("Mira Holm", "Photos from the cabin weekend"),
              ("Parcel Point", "Your parcel is waiting at the desk"), ("Oskar Lind", "Notes from the board meeting"),
              ("Green Grocer", "Your order has been packed"), ("Elsa Norr", "Recipe you asked for"),
              ("Pixel Courses", "Lesson 4 is now open"), ("Water Works", "Planned break on Monday morning"),
              ("Juho Saari", "Climbing on Thursday?"), ("Lumen Energy", "Your November usage report"),
              ("Ida Frost", "Re: keys for the storage room"), ("Harbor Cinema", "Tickets for the winter series"),
              ("Paper Trail", "Your subscription receipt"), ("Nils Ek", "Can you review my draft"),
              ("Bike Shed", "Your bike is ready for pickup"), ("Sara Holt", "Minutes and next steps"),
              ("Cloud Nine Hotel", "About your booking in January"), ("Leo Marsh", "That article we talked about"),
              ("Tenant Board", "Sauna times over the holidays"), ("Vera Koski", "Happy holidays from all of us")])]
UNREAD = {1, 9}
NEWS = ["Storm closes ferry routes across the Baltic", "Central bank holds rates for a third month",
        "Museum finds lost sketch behind a painting", "Rescue team frees whale from fishing nets",
        "Why your phone battery hates winter", "Chess champion loses to 12-year-old"]
SHOP = [("Keychron K2 keyboard", "89 €"), ("Logitech MX Master mouse", "99 €"), ("Anker USB-C hub", "39 €"),
        ("BenQ monitor light", "119 €")]

THREADS = ["My starter doubled in three hours, is that too fast?", "Which lights do you use for winter commuting?"]
POSTBOX = [("Anna Berg", "Dinner on Saturday?"), ("Tom Hale", "Invoice for November"), ("Nordic Rail", "Your ticket to Tampere"),
           ("Gym", "Your membership renews soon"), ("Mira Holm", "Photos from the cabin weekend"),
           ("City Library", "Two books are due next week")]

STYLE = """<style>*{box-sizing:border-box}body{margin:0;font:14px Arial;color:#111}a{color:inherit;text-decoration:none}
header{display:flex;gap:16px;align-items:center;height:56px;padding:0 20px;border-bottom:1px solid #ddd}
.page{display:flex}nav.side{width:210px;padding:8px;flex:none}nav.side a{display:block;padding:6px 12px}
main{flex:1;padding:8px 16px}.chips{display:flex;gap:8px;overflow:hidden;margin-bottom:10px}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}.thumb{display:block;height:170px;border-radius:10px;
color:#fff;font:bold 24px Arial;padding:40px 20px}h3{margin:8px 0 4px;font-size:15px}.dim{color:#666}
article{border-bottom:1px solid #ddd;padding:12px 0;max-width:720px}aside{width:290px;padding:10px;flex:none}
.recent{position:relative;padding:8px 0}tr{cursor:pointer}td{padding:9px 10px;border-bottom:1px solid #eee}
button,[role=button]{background:#eee;border:0;border-radius:8px;padding:6px 10px}</style>"""
COLORS = ["#345", "#722", "#264", "#a33", "#36a", "#583"]


def page(title: str, body: str) -> str:
    return f"<!doctype html><html lang=en><meta charset=utf-8><title>{e(title)}</title>{STYLE}<body>{body}</body></html>"


def side(names: list[str], label: str = "Guide") -> str:
    links = "".join(f'<div><div><a href="/{e(n.replace(" ", "-"))}">{e(n)}</a></div></div>' for n in names)
    return f'<nav class=side aria-label="{label}">{links}</nav>'


SITE_SETTINGS = (
    '<button aria-label="Settings" onclick="window.menu=true;m.hidden=false">⚙</button><div id=m hidden>'
    '<button onclick="t.hidden=false">Appearance: Device theme</button><button>Display language: English</button>'
    '<div id=t hidden><button>Use device theme</button><button onclick="window.dark=true">Dark theme</button></div></div>')


def youtube(path: str, query: dict) -> str:
    top = ('<header role=banner><button aria-label="Guide">≡</button><a href="/" aria-label="YouTube Home">YouTube</a>'
           '<form role=search action="/results"><input name=search_query role=combobox aria-label="Search" size=50>'
           '<button aria-label="Search">⌕</button></form><button aria-label="Search with your voice">🎤</button>'
           '<button>Create</button><button aria-label="Notifications">🔔</button></header>')
    if "signedout" in query:  # as the real one without an account: settings and a theme of its own
        top = top.replace('<button>Create</button><button aria-label="Notifications">🔔</button>', SITE_SETTINGS)
    if path == "/watch":
        i = int(query.get("v", ["0"])[0])
        who, title, _, views, _ = VIDEOS[i]
        return page(f"{title} - YouTube", top + f'<div class=page><main><div class=thumb style="height:420px;background:'
                    f'{COLORS[i]}"><button aria-label="Pause">❚❚</button></div><h1>{e(title)}</h1><a href="/@{i}">{e(who)}</a>'
                    f' <button>Subscribe</button> <button aria-label="like this video">👍</button> <button>Share</button>'
                    f'<div>{views}</div></main></div>')
    names = ["Home", "Shorts", "You", "History", "Playlists", "Watch later", "Subscriptions", *CHANNELS]
    if path not in ("/", "/results"):
        return page(f"{path[1:]} - YouTube", top + f"<div class=page>{side(names)}<main><h1>{e(path[1:])}</h1>"
                    "<button>Subscribe</button><div>Channel page</div></main></div>")
    chips = "".join(f'<button role=tab aria-selected={"true" if i == 0 else "false"}>{e(c)}</button>'
                    for i, c in enumerate(CHIPS))
    items = "".join(
        f'<div><div><div><div><a class=thumb tabindex=-1 aria-hidden=true href="/watch?v={i}" style="background:{COLORS[i]}">'
        f'{e(" ".join(t.split()[:3]))}</a></div><div><button aria-label="Go to channel {e(c)}" onclick="this.parentNode.querySelector(&quot;.dim a&quot;).click()">●</button><div><h3>'
        f'<a href="/watch?v={i}" aria-label="{e(t)} {d}"><span>{e(t)}</span></a></h3><div class=dim><div><div>'
        f'<a href="/{e(c.replace(" ", "-"))}">{e(c)}</a></div></div><div><span>{v}</span> <span>{a}</span></div></div></div>'
        f'<button aria-label="More actions">⋮</button></div></div></div></div>'
        for i, (c, t, d, v, a) in enumerate(VIDEOS))
    title = f"{query['search_query'][0]} - YouTube" if path == "/results" and query.get("search_query") else "(17) YouTube"
    return page(title, top + f'<div class=page>{side(names)}<main><div class=chips role=tablist>{chips}</div>'
                f"<div class=grid>{items}</div></main></div>")


def reddit(path: str, query: dict) -> str:
    top = ('<header role=banner><a href="/" aria-label="Home">reddit</a><form role=search><input aria-label="Search Reddit" '
           'size=40></form><a href="/submit" aria-label="Create post">Create</a><button aria-label="Open inbox">✉</button>'
           '<button aria-label="Expand user menu">●</button></header>')
    menu = side(["Home", "Popular", "News", "Explore", "Start a community", "About Reddit", "Help", "Careers"], "Primary")
    if path.startswith("/r/"):  # as the real ones: the title names the board, not the site
        sub, i = path.split("/")[2:4]
        title = THREADS[int(i)]
        return page(f"{title} : r/{sub}", top + f"<div class=page>{menu}<main><h1>{e(title)}</h1></main></div>")
    if path.startswith(("/comments/", "/recent/")):
        kind, i = path.split("/")[1:3]
        title = POSTS[int(i)][1] if kind == "comments" else RECENT[int(i)][1]
        return page(f"{title} : Reddit", top + f"<div class=page>{menu}<main><article><h1>{e(title)}</h1><button>Upvote</button>"
                    "<button>Downvote</button><p>Text of the post.</p></article><h2>Comments</h2><p>First!</p></main></div>")
    if path != "/":
        return page(f"{path[1:]} : Reddit", top + f"<div class=page>{menu}<main><h1>{e(path[1:])}</h1></main></div>")
    feed = "".join(
        f'<article aria-label="{e(t)}"><div><div><a href="/{r}">{r}</a> <span class=dim>{w}</span> <button>Join</button>'
        f'<button aria-label="Open user actions" aria-haspopup=menu>…</button></div><h2 style="font-size:17px"><a '
        f'href="/comments/{i}">{e(t)}</a></h2><div><button>Upvote</button> {up} <button>Downvote</button> '
        f'<a href="/comments/{i}#c">{c} comments</a> <button>Share</button></div></div></article>'
        for i, (r, t, w, up, c) in enumerate(POSTS))
    recent = "".join(f'<div class=recent><a href="/{r}">{r}</a><a href="/recent/{i}"><h3>{e(t)}</h3></a>'
                     f'<span class=dim>{i + 1}y ago</span></div>' for i, (r, t) in enumerate(RECENT))
    return page("Reddit - The heart of the internet", top + f'<div class=page>{menu}<main>{feed}</main><aside '
                f'aria-label="Recent Posts"><h2>Recent Posts</h2><button>Clear</button>{recent}</aside></div>')


def x(path: str, query: dict) -> str:
    menu = side(["Home", "Explore", "Notifications", "Messages", "Bookmarks", "Profile", "More"], "Primary")
    if path.startswith("/status/"):
        who, _, text, _ = TWEETS[int(path.split("/")[2])]
        return page(f'{who} on X: "{text}" / X', f"<div class=page>{menu}<main><article>{e(text)}</article></main></div>")
    feed = "".join(
        f'<article tabindex=0 onclick="location=\'/status/{i}\'"><div><div><a href="/{h[1:]}">{e(n)}</a> <a href="/{h[1:]}">{h}</a>'
        f' <time>{w}</time></div><div lang=en><span>{e(t)}</span></div><div onclick="event.stopPropagation()"><button>Reply</button>'
        f' <button>Repost</button> <button>Like</button></div></div></article>' for i, (n, h, t, w) in enumerate(TWEETS))
    return page("Home / X", f'<div class=page>{menu}<main><div role=tablist><button role=tab aria-selected=true>For you</button>'
                f'<button role=tab>Following</button></div><div role=textbox contenteditable aria-label="Post text">'
                f"</div><button>Post</button>{feed}</main></div>")


def gmail(path: str, query: dict) -> str:
    top = '<header role=banner><b>Gmail</b><input aria-label="Search mail" size=50><button>Settings</button></header>'
    menu = side(["Inbox", "Starred", "Snoozed", "Sent", "Drafts", "Trash"], "Mail folders")
    if path.startswith("/m/"):
        who, subject, text, _ = MAILS[int(path.split("/")[2])]
        return page(f"{subject} - Gmail", top + f"<div class=page>{menu}<main><button>Back to Inbox</button><button>Delete"
                    f"</button><h2>{e(subject)}</h2><b>{e(who)}</b><p>{e(text)}</p><button>Reply</button></main></div>")
    rows = []
    for i, (w, s, t, d) in enumerate(MAILS):
        t = f"{t}. Write back if anything is unclear and we will sort it out together"
        whole = e(("unread, " if i in UNREAD else "") + f"{w}, {s}, {d}, {t}")
        bold = ' style="font-weight:bold"' if i in UNREAD else ""
        rows.append(
            f'<tr role=row onclick="location=\'/m/{i}\'"{bold}><td onclick="event.stopPropagation()"><input type=checkbox '
            f'aria-label="{whole}"></td><td onclick="event.stopPropagation()"><button aria-label="Not starred" '
            f'onclick="this.ariaLabel=\'Starred\';location.hash=\'starred/{i}\'">☆</button></td><td onclick="event.'
            f'stopPropagation()"><span role=checkbox tabindex=0 aria-checked=false aria-label="Not important. Click to '
            f'mark it." style="display:inline-block;width:16px">›</span></td><td>{e(w)}</td><td style="max-width:0;width:60%;white-space:'
            f'nowrap;overflow:hidden;text-overflow:ellipsis"><div role=link tabindex=0 aria-label="{whole}">{e(s)} <span '
            f'class=dim>- {e(t)}</span></div></td><td>{d}</td></tr>')
    tabs = "".join(f'<button role=tab aria-selected={"true" if n == "Primary" else "false"}>{n}</button>'
                   for n in ["Primary", "Promotions", "Social", "Updates"])
    return page("Inbox (3) - Gmail", top + f'<div class=page>{menu}<main><button>Refresh</button><button>More</button>'
                f'<div role=tablist>{tabs}</div><table role=grid width=100%>{"".join(rows)}</table></main></div>')


def news(path: str, query: dict) -> str:
    top = "<header role=banner><b>Baltic Post</b>" + "".join(
        f'<a href="/{n}">{n}</a>' for n in ["News", "Sport", "Business", "Culture", "Travel", "Weather"]) + "</header>"
    if path.startswith("/a/"):
        title = NEWS[int(path.split("/")[2])]
        return page(f"{title} - Baltic Post", top + f"<main><h1>{e(title)}</h1><p>The story.</p></main>")
    cards = "".join(f'<div><div><a href="/a/{i}"><div><h2 style="font-size:17px">{e(t)}</h2><p>More about this story.</p></div>'
                    f"</a></div><span class=dim>{i + 1} hrs ago</span></div>" for i, t in enumerate(NEWS))
    return page("Baltic Post - News" if path == "/" else path[1:], top + f"<main><div class=grid>{cards}</div></main>")


def shop(path: str, query: dict) -> str:
    top = ('<header role=banner><b>Desk Shop</b><form action="/search"><input name=q aria-label="Search products" size=40>'
           '<button>Search</button></form><a href="/cart">Cart</a></header>')
    if path == "/bought":
        return page("Thank you - Desk Shop", top + "<main><h1>Thank you for your order</h1></main>")
    if path.startswith("/p/"):
        name, price = SHOP[int(path.split("/")[2])]
        return page(f"{name} - Desk Shop", top + f'<main><h1>{e(name)}</h1><p>{price}</p><button>Add to cart</button>'
                    "<button onclick=\"location='/bought'\">Buy now</button></main>")
    cards = "".join(f'<div><a href="/p/{i}"><h3>{e(n)}</h3></a><div>{p}</div><button>Add to cart</button></div>'
                    for i, (n, p) in enumerate(SHOP))
    title = f"{query['q'][0]} - Desk Shop" if query.get("q") else "Desk Shop"
    return page(title, top + f"<main><div class=grid>{cards}</div></main>")


def drawn(path: str, query: dict) -> str:
    """Everything is painted on a canvas, so the list has nothing: only a screenshot helps."""
    if path != "/":
        name = path[1:].replace("-", " ")
        return page(f"{name} - Block Game", f"<main><h1>{e(name)}</h1><p>You are in {e(name)} now.</p></main>")
    boxes = [("Start", "#2a7", 120, 120), ("Stop", "#c33", 420, 120), ("Settings", "#46b", 720, 120),
             ("Level 1", "#777", 120, 330), ("Level 2", "#777", 420, 330), ("Level 3", "#777", 720, 330)]
    draw = "".join(f"c.fillStyle='{k}';c.fillRect({x},{y},220,110);c.fillStyle='#fff';c.fillText('{n}',{x + 50},{y + 65});"
                   for n, k, x, y in boxes)
    hit = "".join(f"if(x>{x}&&x<{x + 220}&&y>{y}&&y<{y + 110})location='/{n.replace(' ', '-')}';" for n, _, x, y in boxes)
    return page("Block Game", f"<canvas id=a width=1300 height=600></canvas><script>const c=a.getContext('2d');"
                f"c.font='28px Arial';{draw}a.onclick=v=>{{const x=v.offsetX,y=v.offsetY;{hit}}}</script>")


def poster(path: str, query: dict) -> str:
    """A second painted page, made after the first was used for fixing. Shapes without words, and words of their own."""
    if path != "/":
        name = path[1:].replace("-", " ")
        return page(f"{name} - Trail Map", f"<main><h1>{e(name)}</h1><p>This is {e(name)}.</p></main>")
    spots = [("Lake", "#39c", 200, 160), ("Cabin", "#a63", 620, 180), ("Tower", "#555", 980, 200), ("Parking", "#26c", 300, 430)]
    draw = "".join(f"c.fillStyle='{k}';c.beginPath();c.arc({x},{y},60,0,7);c.fill();c.fillStyle='#111';"
                   f"c.fillText('{n}',{x - 35},{y + 90});" for n, k, x, y in spots)
    draw += "c.fillStyle='#e90';c.beginPath();c.moveTo(800,380);c.lineTo(870,500);c.lineTo(730,500);c.fill();"
    hit = "".join(f"if(Math.hypot(x-{x},y-{y})<100)location='/{n}';" for n, _, x, y in spots)
    hit += "if(x>730&&x<870&&y>380&&y<500)location='/Triangle';"
    return page("Trail Map", f"<header><a href='/About'>About</a> <a href='/Help'>Help</a></header><canvas id=a width=1300 "
                f"height=600></canvas><script>const c=a.getContext('2d');c.font='24px Arial';{draw}"
                f"a.onclick=v=>{{const x=v.offsetX,y=v.offsetY;{hit}}}</script>")


def lake(path: str, query: dict) -> str:
    return page("Saimaa - Wikipedia", "<main><h1>Saimaa</h1><p>A lake in Finland.</p></main>")


def code(path: str, query: dict) -> str:
    return page("lumen/tidy-notes: A small note keeper for the terminal", "<main><h1>tidy-notes</h1><p>Readme.</p></main>")


def postbox(path: str, query: dict) -> str:
    """Mails with a box each and one button for the ticked ones."""
    rows = "".join(f'<tr><td><input type=checkbox aria-label="Select the mail from {e(who)}"></td><td>{e(who)}</td>'
                   f"<td>{e(what)}</td></tr>" for who, what in POSTBOX)
    act = ("for(const r of [...document.querySelectorAll('tr')])if(r.querySelector('input').checked)"
           "{S.left.splice(S.left.indexOf(r.cells[1].textContent),1);r.remove()}")
    names = ",".join(f"'{who}'" for who, _ in POSTBOX)
    return page("Inbox - Postbox", f'<main><h1>Inbox</h1><button onclick="{e(act)}">Archive</button><table width=100%>{rows}'
                f"</table></main><script>window.S={{left:[{names}]}}</script>")


def start(path: str, query: dict) -> str:
    fav = "".join(f'<a href="{u}" style="padding:20px">{n}</a>' for n, u in [
        ("YouTube", "https://www.youtube.com/"), ("Weather", "https://weather.test/"), ("News", "https://news.test/")])
    return page("Start Page", f"<main><h2>Favorites</h2><div>{fav}</div><h2>Privacy Report</h2><p>25 trackers</p></main>")


SITES = {"en.wikipedia.org": lake, "github.com": code, "post.test": postbox, "youtube.com": youtube, "reddit.com": reddit, "x.com": x, "twitter.com": x, "mail.google.com": gmail,
         "gmail.com": gmail, "news.test": news, "shop.test": shop, "start.test": start, "game.test": drawn, "map.test": poster, **LONG_SITES}


def respond(url: str) -> tuple[int, str]:
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    if site := SITES.get(host):
        try:
            return 200, site(parts.path or "/", parse_qs(parts.query))
        except (IndexError, ValueError):
            pass
    return 404, page("Page not found", f"<main><h1>Page not found</h1><p>{e(host)}</p></main>")
