"""Refresh the live stats on the profile page. Runs daily in GitHub Actions; standard library only.

Writes assets/live-{dark,light}.svg and the "workbench" block in README.md. Any failed request stops the
run before anything is written, so the page keeps yesterday's numbers instead of showing broken ones.
"""
import datetime as dt
import hashlib
import html
import json
import math
import os
import pathlib
import re
import time
import urllib.error
import urllib.request

USER = "ankit1329"
SKIP_PACKAGE_PREFIXES = ("dd-",)
ROOT = pathlib.Path(__file__).resolve().parents[1]
W, H = 860, 366
TODAY = dt.date.today()

THEMES = {
    "dark": dict(panel="#121A27", deep="#0A0F17", line="#2A3648", ink="#F0F6FC", mute="#94A3B8",
                 ai="#B79CFF", lang="#FFB454", fw="#3EE6B0", data="#6CB8FF"),
    "light": dict(panel="#F7F9FC", deep="#E9EEF6", line="#D3DCE8", ink="#121826", mute="#556070",
                  ai="#6D45D9", lang="#A85600", fw="#087A59", data="#0B64C0"),
}

QUERY = """query($login: String!) {
  user(login: $login) {
    contributionsCollection { contributionCalendar {
      totalContributions weeks { contributionDays { contributionCount } } } }
    repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC, isFork: false,
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      nodes { name description url stargazerCount
        languages(first: 20, orderBy: {field: SIZE, direction: DESC}) { edges { size node { name color } } } } }
  }
}"""


def fetch(url, body=None, token=None):
    headers = {"User-Agent": "profile-telemetry", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=json.dumps(body).encode() if body else None, headers=headers)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code != 429 or attempt == 3:
                raise
            time.sleep(20 * (attempt + 1))


def npm_downloads():
    found = fetch(f"https://registry.npmjs.org/-/v1/search?text=maintainer:{USER}&size=100")["objects"]
    names = [o["package"]["name"] for o in found if not o["package"]["name"].startswith(SKIP_PACKAGE_PREFIXES)]
    total = 0
    for name in names:
        created = fetch(f"https://registry.npmjs.org/{name}")["time"]["created"][:10]
        start = max(dt.date.fromisoformat(created), dt.date(2015, 1, 10))  # npm's counts begin in 2015
        while start <= TODAY:
            end = min(start + dt.timedelta(days=364), TODAY)
            days = fetch(f"https://api.npmjs.org/downloads/range/{start}:{end}/{name}").get("downloads", [])
            total += sum(d["downloads"] for d in days)
            start = end + dt.timedelta(days=1)
    return total


def collect():
    token = os.environ.get("GH_TOKEN") or os.environ["GITHUB_TOKEN"]
    reply = fetch("https://api.github.com/graphql", {"query": QUERY, "variables": {"login": USER}}, token)
    if reply.get("errors"):
        raise RuntimeError(reply["errors"])
    user = reply["data"]["user"]
    calendar = user["contributionsCollection"]["contributionCalendar"]
    repos = [r for r in user["repositories"]["nodes"] if r["name"] != USER]
    languages, colors = {}, {}
    for repo in repos:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            languages[name] = languages.get(name, 0) + edge["size"]
            colors[name] = edge["node"]["color"] or "#8B949E"
    weeks = [sum(d["contributionCount"] for d in w["contributionDays"]) for w in calendar["weeks"]][-52:]
    return dict(total=calendar["totalContributions"], weeks=weeks, repos=repos, colors=colors,
                languages=sorted(languages.items(), key=lambda kv: -kv[1]),
                stars=sum(r["stargazerCount"] for r in repos), downloads=npm_downloads())


def short(number):
    if number >= 1_000_000:
        return f"{number / 1_000_000:.1f}M"
    if number >= 10_000:
        return f"{number / 1000:.0f}k"
    return f"{number:,}"


def text(x, y, value, size, fill, extra="", mono=False, bold=False):
    classes = " ".join(c for c, on in (("m", mono), ("b", bold)) if on)
    attr = f' class="{classes}"' if classes else ""
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}"{attr} {extra}>{html.escape(str(value))}</text>'


def panel(t, d):
    b = [f'<rect x="1" y="1" width="{W-2}" height="{H-2}" rx="18" fill="{t["panel"]}" stroke="{t["line"]}"/>',
         text(30, 46, "LIVE TELEMETRY", 22, t["ink"], 'letter-spacing="2"', bold=True),
         f'<circle class="dot" cx="254" cy="39" r="5" fill="{t["fw"]}"/>']
    active = sum(1 for w in d["weeks"] if w)
    stats = (
        (short(d["total"]), "contributions in the last year", t["fw"]),
        (short(d["downloads"]), "npm downloads, all time", t["lang"]),
        (short(d["stars"]), "stars on public repos", t["ai"]),
        (f"{active}/{len(d['weeks'])}", "active weeks in the last year", t["data"]),
    )
    for i, (value, label, color) in enumerate(stats):
        x = 30 + i * 202
        b.append(f'<g class="up" style="animation-delay:{i * .15:.2f}s">'
                 f'<rect x="{x}" y="66" width="192" height="80" rx="12" fill="{t["deep"]}"/>'
                 + text(x + 16, 108, value, 34, color, bold=True) + text(x + 16, 132, label, 12, t["mute"]) + "</g>")

    peak = max(d["weeks"]) or 1
    for i, count in enumerate(d["weeks"]):
        level = math.log1p(count) / math.log1p(peak)
        height = max(3, round(80 * level))
        b.append(f'<rect class="bar" style="animation-delay:{i * .03:.2f}s" x="{30 + i * 15.4:.1f}" y="{248 - height}" '
                 f'width="11" height="{height}" rx="3" fill="{t["fw"]}" opacity="{.4 + .6 * level:.2f}"/>')

    b.append(text(30, 278, "languages in public repos", 13, t["mute"], mono=True))
    everything = sum(size for _, size in d["languages"]) or 1
    shown = d["languages"][:5]
    rest = everything - sum(size for _, size in shown)
    parts = [(name, size, d["colors"][name]) for name, size in shown] + ([("other", rest, "#8B949E")] if rest else [])
    b.append('<clipPath id="pill"><rect x="30" y="292" width="800" height="14" rx="7"/></clipPath><g clip-path="url(#pill)"><g class="grow">')
    x = 30.0
    for _, size, color in parts:
        width = 800 * size / everything
        b.append(f'<rect x="{x:.1f}" y="292" width="{width + .5:.1f}" height="14" fill="{color}"/>')
        x += width
    b.append("</g></g>")
    x = 30
    for name, size, color in parts:
        label = f"{name} {100 * size / everything:.0f}%"
        b.append(f'<circle cx="{x + 6}" cy="334" r="5" fill="{color}"/>' + text(x + 17, 339, label, 13, t["ink"]))
        x += 17 + len(label) * 7 + 24

    css = ("text{font-family:'Segoe UI',-apple-system,Helvetica,Arial,sans-serif}.m{font-family:'Cascadia Code',Consolas,Menlo,monospace}.b{font-weight:700}"
           ".dot{animation:dot 1.6s ease-in-out infinite}@keyframes dot{50%{opacity:.25}}"
           ".up{animation:up .7s ease-out backwards}@keyframes up{from{opacity:0;transform:translateY(10px)}}"
           ".bar{transform-box:fill-box;transform-origin:bottom;animation:bar 9s ease-in-out infinite backwards}"
           "@keyframes bar{0%{transform:scaleY(.1)}8%,92%{transform:scaleY(1)}100%{transform:scaleY(.1)}}"
           ".grow{transform-box:fill-box;transform-origin:left;animation:grow 1.4s ease-out backwards}@keyframes grow{from{transform:scaleX(0)}}"
           "@media (prefers-reduced-motion:reduce){*{animation:none!important}}")
    label = html.escape(f"Live telemetry: {d['total']:,} contributions in the last year, {d['downloads']:,} npm downloads, "
                        f"{d['stars']} stars, active {active} of the last {len(d['weeks'])} weeks.")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
            f'aria-label="{label}"><title>{label}</title><style>{css}</style>{"".join(b)}</svg>')


def wrap(words, width, lines):
    out, line = [], ""
    for word in words.split():
        if line and len(line) + len(word) + 1 > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    out.append(line)
    if len(out) > lines:
        out = out[:lines]
        out[-1] = out[-1][:width - 1].rsplit(" ", 1)[0].rstrip(".,:;") + "…"
    return out


def creature(name, color):
    """A little pixel creature drawn from the repo's name, so every new repo gets its own."""
    seed = hashlib.sha256(name.lower().encode()).digest()
    cells = set()
    for row in range(6):
        for col in range(4):
            if seed[row * 4 + col] % 3 != 0 or (row in (2, 3) and col >= 1):
                cells |= {(col, row), (6 - col, row)}
    body = "".join(f'<rect x="{15 + c * 4}" y="{17 + r * 4}" width="4" height="4" fill="{color}"/>' for c, r in sorted(cells))
    eyes = "".join(f'<rect x="{15 + c * 4}" y="25" width="4" height="4" fill="#0A0F17"/>' for c in (2, 4))
    return f'<g class="bob" opacity=".75">{body}{eyes}</g>'


def repo_card(t, repo, about):
    """A quiet one-line card for a repo."""
    w, h = 424, 58
    edges = repo["languages"]["edges"]
    color = (edges[0]["node"]["color"] if edges else None) or "#8B949E"
    b = [f'<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="10" fill="none" stroke="{t["line"]}"/>',
         creature(repo["name"], color),
         text(56, 25, repo["name"], 14, t["ink"], bold=True),
         text(56, 43, wrap(about, 56, 1)[0], 11.5, t["mute"])]
    if repo["stargazerCount"]:
        b.append(text(w - 14, 24, f"★ {repo['stargazerCount']}", 11, t["mute"], 'text-anchor="end"', mono=True))
    css = ("text{font-family:'Segoe UI',-apple-system,Helvetica,Arial,sans-serif}.m{font-family:'Cascadia Code',Consolas,Menlo,monospace}.b{font-weight:700}"
           ".bob{animation:bob 2.4s steps(2) infinite}@keyframes bob{50%{transform:translateY(2px)}}"
           "@media (prefers-reduced-motion:reduce){*{animation:none!important}}")
    label = html.escape(f"{repo['name']}: {about}")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" '
            f'aria-label="{label}"><title>{label}</title><style>{css}</style>{"".join(b)}</svg>')


def workbench(d):
    """Return the README block and the card files it points at, for the 4 newest public repos."""
    links, files = [], {}
    for i, repo in enumerate(d["repos"][:4], 1):
        title = re.escape(repo["name"]).replace("\\-", "[- ]")
        about = re.sub(rf"(?i)^{title}\s*[-:–]\s*", "", repo["description"] or "").strip()
        for mode, theme in THEMES.items():
            files[f"repo-{i}-{mode}.svg"] = repo_card(theme, repo, about)
        alt = html.escape(f"{repo['name']}: {about}")
        links.append(f'  <a href="{html.escape(repo["url"])}"><picture><source media="(prefers-color-scheme: dark)" '
                     f'srcset="assets/repo-{i}-dark.svg"><img src="assets/repo-{i}-light.svg" alt="{alt}" width="49%"></picture></a>')
    return '<p align="center">\n' + "\n".join(links) + "\n</p>", files


def main():
    data = collect()
    cards = {mode: panel(theme, data) for mode, theme in THEMES.items()}
    block, repo_files = workbench(data)
    readme = ROOT / "README.md"
    page, found = re.subn(r"(?s)(<!--workbench:start-->).*?(<!--workbench:end-->)",
                          lambda m: f"{m[1]}\n{block}\n{m[2]}", readme.read_text(encoding="utf-8"))
    if found != 1:
        raise RuntimeError("README.md is missing the workbench markers")
    for mode, card in cards.items():
        (ROOT / "assets" / f"live-{mode}.svg").write_text(card, encoding="utf-8")
    for name, card in repo_files.items():
        (ROOT / "assets" / name).write_text(card, encoding="utf-8")
    readme.write_text(page, encoding="utf-8")
    print(f"contributions={data['total']} downloads={data['downloads']} stars={data['stars']}")


if __name__ == "__main__":
    main()
