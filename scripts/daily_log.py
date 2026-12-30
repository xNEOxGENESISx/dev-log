"""個人リポジトリの今日の動きを読んで、このリポジトリの log/ に1件書く。

ほかのリポジトリは読むだけ。非公開リポジトリは、名前もコミットの内容も書かず、件数だけにする。
"""
import datetime as dt, json, os, re, sys, urllib.error, urllib.parse, urllib.request
from pathlib import Path

API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
OWNER, _, SELF = os.environ["GITHUB_REPOSITORY"].partition("/")
PUBLIC, READ = os.environ.get("PUBLIC_TOKEN", ""), os.environ.get("LOG_READ_TOKEN", "")
JST = dt.timezone(dt.timedelta(hours=9))
START, END = "<!-- log:start -->", "<!-- log:end -->"
MAX_TITLES, RECENT_DAYS = 5, 14


def get(path, token):
    """ページをたどって全部読む。"""
    out, page = [], 1
    while True:
        sep = "&" if "?" in path else "?"
        req = urllib.request.Request(f"{API}/{path}{sep}per_page=100&page={page}", headers={
            "Accept": "application/vnd.github+json", "User-Agent": "daily-log",
            **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                rows = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 409:  # 中身がまだ空のリポジトリ
                return []
            raise
        out += rows
        if len(rows) < 100:
            return out
        page += 1


def repos():
    """読めるリポジトリの一覧。値は、それを読むためのトークン。"""
    found = {r["name"]: (r, PUBLIC) for r in get(f"users/{OWNER}/repos?type=owner", PUBLIC)}
    if READ:
        for r in get("user/repos?affiliation=owner", READ):
            if r["owner"]["login"].lower() == OWNER.lower():
                found[r["name"]] = (r, READ)
    found.pop(SELF, None)
    return [x for x in found.values() if not x[0]["fork"]]


def commits(name, token, since):
    """全ブランチの新しいコミット。ボットの分と重なりは除く。"""
    seen = {}
    stamp = urllib.parse.quote(since.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    for b in get(f"repos/{OWNER}/{name}/branches", token):
        sha = urllib.parse.quote(b["name"], safe="")
        for c in get(f"repos/{OWNER}/{name}/commits?sha={sha}&since={stamp}", token):
            if (c.get("author") or {}).get("type") != "Bot":
                seen[c["sha"]] = c["commit"]["message"].splitlines()[0]
    return list(seen.values())


def clean(text):
    """見出しやリンク、@通知として働かないよう、ただの文字にする。"""
    return re.sub(r"\s+", " ", text.replace("`", "'")).strip()[:120]


def entry(since):
    lines, hidden, hidden_commits = [], 0, 0
    for repo, token in repos():
        if not repo["pushed_at"] or dt.datetime.fromisoformat(repo["pushed_at"].replace("Z", "+00:00")) < since:
            continue
        titles = commits(repo["name"], token, since)
        if not titles:
            continue
        if repo["private"]:
            hidden, hidden_commits = hidden + 1, hidden_commits + len(titles)
            continue
        lines.append(f"- **{repo['name']}**: {len(titles)}件")
        lines += [f"  - `{clean(t)}`" for t in titles[:MAX_TITLES]]
        if len(titles) > MAX_TITLES:
            lines.append(f"  - ほか{len(titles) - MAX_TITLES}件")
    if hidden:
        lines.append(f"- 非公開のプロジェクト{hidden}つ: {hidden_commits}件")
    # 非公開を読めないときに「更新なし」と言い切らない。
    return lines or ["- コードの更新はなし" if READ else "- 公開リポジトリの更新はなし"]


def main():
    now = dt.datetime.now(JST)
    today, note = now.date(), clean(os.environ.get("NOTE", ""))
    path = Path(f"log/{today:%Y/%m}.md")
    text = path.read_text(encoding="utf-8") if path.exists() else f"# {today:%Y年%m月}\n"
    head = f"## {today:%Y-%m-%d}({'月火水木金土日'[today.weekday()]})"

    if head not in text:
        # 前回のログより後の動きを拾う。初回と、長く止まっていたあとは1日分。
        since, state = now - dt.timedelta(days=1), Path("log/last-run.txt")
        if state.exists():
            since = max(dt.datetime.fromisoformat(state.read_text().strip()), now - dt.timedelta(days=3))
        text = text.rstrip() + "\n\n" + head + "\n\n" + "\n".join(entry(since)) + "\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(now.isoformat(timespec="seconds") + "\n")
    elif not note:
        print("今日の分はもうあります")
        return
    if note:
        text = text.rstrip() + f"\n- メモ: `{note}`\n"
    path.write_text(text, encoding="utf-8")

    days = []
    for f in sorted(Path("log").glob("*/*.md"), reverse=True)[:2]:
        days += reversed(re.split(r"(?m)^(?=## )", f.read_text(encoding="utf-8"))[1:])
    readme = Path("README.md")
    body = readme.read_text(encoding="utf-8")
    recent = "\n".join(d.strip() + "\n" for d in days[:RECENT_DAYS]).replace("## ", "### ")
    before, rest = body.split(START)
    readme.write_text(f"{before}{START}\n\n{recent}\n{END}{rest.split(END)[1]}", encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as e:
        # 期限切れなどはここで止める。間違ったログ(「更新なし」)は書かない。
        sys.exit(f"GitHubから読めませんでした: {e.code} {urllib.parse.urlsplit(e.url).path}")
