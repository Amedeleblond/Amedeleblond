import json
import math
import os
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

USERNAME = os.getenv("GITHUB_USERNAME", "Amedeleblond")
TOKEN = os.getenv("GITHUB_TOKEN", "")
OUTPUT_FILE = "git-wrapped.svg"


def github_graphql(query: str, variables: dict, token: str) -> dict:
    """Execute a GitHub GraphQL query."""
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "GitWrapped-SVG-Generator",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    if "errors" in data:
        raise RuntimeError(f"GraphQL API error: {data['errors']}")
    return data["data"]


def github_rest_get(url: str, token: str):
    """Execute a GitHub REST API GET request."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "GitWrapped-SVG-Generator",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_github_data(username: str, token: str) -> tuple[dict, list]:
    """Fetch contribution calendar and all owned repositories (public + private)."""
    now = datetime.now(timezone.utc)
    one_year_ago = now - timedelta(days=365)

    query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          totalCommitContributions
          restrictedContributionsCount
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
                weekday
              }
            }
          }
        }
        repositories(first: 100, ownerAffiliations: OWNER, isFork: false) {
          nodes {
            nameWithOwner
            stargazerCount
            languages(first: 20, orderBy: {field: SIZE, direction: DESC}) {
              edges {
                size
                node {
                  name
                }
              }
            }
          }
        }
      }
    }
    """

    gql_data = github_graphql(
        query,
        {
            "login": username,
            "from": one_year_ago.isoformat(),
            "to": now.isoformat(),
        },
        token,
    )["user"]

    repos_rest = []
    if token:
        page = 1
        while True:
            try:
                batch = github_rest_get(
                    f"https://api.github.com/user/repos?affiliation=owner&per_page=100&page={page}",
                    token,
                )
                if not batch:
                    break
                repos_rest.extend(batch)
                if len(batch) < 100:
                    break
                page += 1
            except Exception:
                break

    return gql_data, repos_rest


def compute_metrics(user_data: dict, repos_rest: list) -> dict:
    """Compute commits, streaks, best month, best weekday, stars, and ALL languages."""
    contrib = user_data["contributionsCollection"]
    total_commits = (
        contrib["totalCommitContributions"]
        + contrib["restrictedContributionsCount"]
    )

    days = []
    for week in contrib["contributionCalendar"]["weeks"]:
        for day in week["contributionDays"]:
            days.append(day)

    days.sort(key=lambda d: d["date"])

    current_streak = 0
    for idx in range(len(days) - 1, -1, -1):
        count = days[idx]["contributionCount"]
        if count > 0:
            current_streak += 1
        elif idx == len(days) - 1:
            continue
        else:
            break

    last_seven_active = [d["contributionCount"] > 0 for d in days[-7:]]
    while len(last_seven_active) < 7:
        last_seven_active.insert(0, False)

    monthly_totals = defaultdict(int)
    for d in days:
        ym = d["date"][:7]
        monthly_totals[ym] += d["contributionCount"]

    sorted_months = sorted(monthly_totals.keys())[-12:]
    monthly_counts = [monthly_totals[m] for m in sorted_months]
    while len(monthly_counts) < 12:
        monthly_counts.insert(0, 0)

    if sorted_months:
        best_ym = max(sorted_months, key=lambda m: monthly_totals[m])
        best_month = datetime.strptime(best_ym, "%Y-%m").strftime("%B")
    else:
        best_month = "N/A"

    weekday_names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    weekday_totals = defaultdict(int)
    for d in days:
        weekday_totals[d["weekday"]] += d["contributionCount"]

    best_day_idx = max(range(7), key=lambda i: weekday_totals[i])
    best_day = weekday_names[best_day_idx]

    total_stars = 0
    lang_bytes = defaultdict(int)

    if repos_rest and TOKEN:
        for repo in repos_rest:
            if repo.get("fork"):
                continue
            total_stars += repo.get("stargazers_count", 0)
            languages_url = repo.get("languages_url")
            if languages_url:
                try:
                    repo_langs = github_rest_get(languages_url, TOKEN)
                    for lang_name, size in repo_langs.items():
                        lang_bytes[lang_name] += size
                except Exception:
                    pass
    else:
        for repo in user_data["repositories"]["nodes"]:
            total_stars += repo["stargazerCount"]
            for edge in repo["languages"]["edges"]:
                lang_bytes[edge["node"]["name"]] += edge["size"]

    sorted_langs = sorted(lang_bytes.items(), key=lambda item: item[1], reverse=True)
    total_bytes = sum(size for _, size in sorted_langs) or 1

    languages = []
    for name, size in sorted_langs:
        raw_pct = (size / total_bytes) * 100
        if raw_pct >= 1.0:
            pct_label = f"{round(raw_pct)}%"
        elif raw_pct >= 0.1:
            pct_label = f"{raw_pct:.1f}%"
        else:
            pct_label = "&lt;0.1%"
        display_name = "Jupyter" if name == "Jupyter Notebook" else name
        languages.append({"name": display_name, "ratio": size / total_bytes, "pct_label": pct_label})

    if not languages:
        languages = [{"name": "Dart", "ratio": 1.0, "pct_label": "100%"}]

    return {
        "commits": total_commits,
        "streak": current_streak,
        "last_seven": last_seven_active,
        "monthly_counts": monthly_counts,
        "best_month": best_month,
        "best_day": best_day,
        "stars": total_stars,
        "languages": languages,
    }


def render_svg(metrics: dict) -> str:
    """Render a slim, justified Bento-grid Git-Wrapped style SVG card showing ALL languages."""
    palette = [
        "#CCFF33", "#FF5EB3", "#C7B3FA", "#38BDF8", "#FA681D", "#34D399",
        "#FACC15", "#F472B6", "#60A5FA", "#A78BFA", "#FB923C", "#2DD4BF",
        "#E879F9", "#4ADE80", "#F87171", "#22D3EE", "#A3E635", "#818CF8",
    ]

    # Slim monthly bars inside COMMITS card
    max_month = max(metrics["monthly_counts"]) or 1
    bars_svg = []
    for i, count in enumerate(metrics["monthly_counts"]):
        bar_x = 36 + i * 29
        bar_h = max(4, int((count / max_month) * 22)) if count > 0 else 4
        bar_y = 112 - bar_h
        fill = "#0A0A0A" if count >= max_month * 0.5 and count > 0 else "#7FA31D"
        bars_svg.append(
            f'<rect x="{bar_x}" y="{bar_y}" width="22" height="{bar_h}" rx="3" fill="{fill}" />'
        )

    # Slim 7 streak pills inside STREAK card
    pills_svg = []
    for i, active in enumerate(metrics["last_seven"]):
        pill_x = 435 + i * 50
        fill = "#0A0A0A" if active else "#B83B7E"
        pills_svg.append(
            f'<rect x="{pill_x}" y="98" width="42" height="14" rx="5" fill="{fill}" />'
        )

    # Full-width justified language progress bar (x=18 to x=802 -> width=784)
    bar_total_w = 784
    num_langs = len(metrics["languages"])
    min_seg_w = 4 if num_langs <= 15 else 2
    reserved_w = min_seg_w * num_langs
    distributable_w = max(0, bar_total_w - reserved_w)

    current_x = 18
    segments_svg = []
    legend_svg = []
    col_positions = [18, 290, 562]

    for idx, lang in enumerate(metrics["languages"]):
        color = palette[idx % len(palette)]
        if idx == num_langs - 1:
            seg_w = max(min_seg_w, 802 - current_x)
        else:
            seg_w = min_seg_w + int(lang["ratio"] * distributable_w)
        segments_svg.append(
            f'<rect x="{current_x}" y="264" width="{seg_w}" height="14" fill="{color}" />'
        )
        current_x += seg_w

        col = idx % 3
        row = idx // 3
        lx = col_positions[col]
        ly = 290 + row * 22
        label_text = f'{lang["name"]} {lang["pct_label"]}'
        legend_svg.append(
            f'<rect x="{lx}" y="{ly}" width="12" height="12" rx="3" fill="{color}" />'
            f'<text x="{lx + 18}" y="{ly + 10}" fill="#E6EDF3" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="13" font-weight="600">{label_text}</text>'
        )

    top_lang_name = metrics["languages"][0]["name"]
    month_font_size = 22 if len(metrics["best_month"]) <= 8 else 19
    num_rows = max(1, math.ceil(num_langs / 3))
    svg_height = 294 + num_rows * 22

    return f"""<svg width="820" height="{svg_height}" viewBox="0 0 820 {svg_height}" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <clipPath id="lang-bar-clip">
      <rect x="18" y="264" width="784" height="14" rx="7" />
    </clipPath>
  </defs>

  <!-- Outer Rounded Container -->
  <rect width="820" height="{svg_height}" rx="18" fill="#0B0D10" />

  <!-- Row 1 (2 Justified Slim Rectangles) -->
  <!-- Card 1: COMMITS -->
  <rect x="18" y="16" width="387" height="106" rx="16" fill="#CCFF33" />
  <text x="36" y="38" fill="#0A0A0A" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="12" font-weight="700" letter-spacing="1.1">COMMITS</text>
  <text x="36" y="80" fill="#0A0A0A" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="38" font-weight="800">{metrics["commits"]}</text>
  {"".join(bars_svg)}

  <!-- Card 2: STREAK -->
  <rect x="415" y="16" width="387" height="106" rx="16" fill="#FF5EB3" />
  <text x="435" y="38" fill="#0A0A0A" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="12" font-weight="700" letter-spacing="1.1">STREAK</text>
  <text x="435" y="80" fill="#0A0A0A" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="38" font-weight="800">{metrics["streak"]}</text>
  <text x="502" y="78" fill="#0A0A0A" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="15" font-weight="700">days in a row</text>
  {"".join(pills_svg)}

  <!-- Row 2 (3 Justified Slim Rectangles) -->
  <!-- Card 3: BEST MONTH -->
  <rect x="18" y="132" width="254" height="86" rx="16" fill="#C7B3FA" />
  <text x="34" y="154" fill="#0A0A0A" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="12" font-weight="700" letter-spacing="1">BEST MONTH</text>
  <text x="34" y="204" fill="#0A0A0A" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="{month_font_size}" font-weight="800">{metrics["best_month"]}</text>

  <!-- Card 4: BEST DAY -->
  <rect x="283" y="132" width="254" height="86" rx="16" fill="#FA681D" />
  <text x="299" y="154" fill="#0A0A0A" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="12" font-weight="700" letter-spacing="1">BEST DAY</text>
  <text x="299" y="204" fill="#0A0A0A" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="28" font-weight="800">{metrics["best_day"]}</text>

  <!-- Card 5: STARS -->
  <rect x="548" y="132" width="254" height="86" rx="16" fill="#233DFF" />
  <text x="564" y="154" fill="#FFFFFF" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="12" font-weight="700" letter-spacing="1">STARS</text>
  <path d="M770 144 C770 154, 773 157, 783 157 C773 157, 770 160, 770 170 C770 160, 767 157, 757 157 C767 157, 770 154, 770 144 Z" fill="#FFFFFF" />
  <text x="564" y="204" fill="#FFFFFF" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="28" font-weight="800">{metrics["stars"]}</text>

  <!-- Row 3: ALL LANGUAGES (Justified Full Width) -->
  <text x="18" y="248" fill="#FFFFFF" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="12" font-weight="700" letter-spacing="1.1">LANGUAGES ({num_langs})</text>
  <text x="802" y="250" text-anchor="end" fill="#FFFFFF" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="18" font-weight="800">{top_lang_name}</text>

  <g clip-path="url(#lang-bar-clip)">
    {"".join(segments_svg)}
  </g>

  {"".join(legend_svg)}
</svg>
"""


def main() -> None:
    user_data, repos_rest = fetch_github_data(USERNAME, TOKEN)
    metrics = compute_metrics(user_data, repos_rest)
    svg_content = render_svg(metrics)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as svg_file:
        svg_file.write(svg_content)
    print(f"Generated {OUTPUT_FILE} successfully with {len(metrics['languages'])} languages.")


if __name__ == "__main__":
    main()
