import json
import os
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

USERNAME = os.getenv("GITHUB_USERNAME", "Amedeleblond")
TOKEN = os.getenv("GITHUB_TOKEN", "")
OUTPUT_FILE = "git-wrapped.svg"


def fetch_github_data(username: str, token: str) -> dict:
    """Fetch contribution calendar and repository language stats via GitHub GraphQL API."""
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
        repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
          nodes {
            stargazerCount
            languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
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

    payload = json.dumps({
        "query": query,
        "variables": {
            "login": username,
            "from": one_year_ago.isoformat(),
            "to": now.isoformat(),
        },
    }).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "GitWrapped-SVG-Generator",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    request = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))

    if "errors" in result:
        raise RuntimeError(f"GraphQL API error: {result['errors']}")

    return result["data"]["user"]


def compute_metrics(user_data: dict) -> dict:
    """Compute commits, streaks, best month, best weekday, stars, and top languages."""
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

    # Compute current streak (allowing today to still be 0 if user hasn't pushed yet today)
    current_streak = 0
    for idx in range(len(days) - 1, -1, -1):
        count = days[idx]["contributionCount"]
        if count > 0:
            current_streak += 1
        elif idx == len(days) - 1:
            continue
        else:
            break

    # Last 7 days activity flags for the 7 streak pills
    last_seven_active = [d["contributionCount"] > 0 for d in days[-7:]]
    while len(last_seven_active) < 7:
        last_seven_active.insert(0, False)

    # Monthly totals (last 12 months) and best month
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

    # Best weekday (0 = Sunday .. 6 = Saturday)
    weekday_names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    weekday_totals = defaultdict(int)
    for d in days:
        weekday_totals[d["weekday"]] += d["contributionCount"]

    best_day_idx = max(range(7), key=lambda i: weekday_totals[i])
    best_day = weekday_names[best_day_idx]

    # Stars and language byte sizes across public repositories
    total_stars = 0
    lang_bytes = defaultdict(int)
    for repo in user_data["repositories"]["nodes"]:
        total_stars += repo["stargazerCount"]
        for edge in repo["languages"]["edges"]:
            lang_bytes[edge["node"]["name"]] += edge["size"]

    total_bytes = sum(lang_bytes.values()) or 1
    sorted_langs = sorted(lang_bytes.items(), key=lambda item: item[1], reverse=True)
    top_three = sorted_langs[:3]

    languages = []
    allocated_pct = 0
    for idx, (name, size) in enumerate(top_three):
        if idx == len(top_three) - 1:
            pct = max(1, 100 - allocated_pct)
        else:
            pct = max(1, round((size / total_bytes) * 100))
            allocated_pct += pct
        languages.append({"name": name, "pct": pct})

    if not languages:
        languages = [{"name": "Dart", "pct": 100}]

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
    """Render the Bento-grid Git-Wrapped style SVG card."""
    palette = ["#CCFF33", "#FF5EB3", "#C7B3FA"]

    # Build 12 monthly bars inside the COMMITS card
    max_month = max(metrics["monthly_counts"]) or 1
    bars_svg = []
    for i, count in enumerate(metrics["monthly_counts"]):
        bar_x = 46 + i * 28
        bar_h = max(8, int((count / max_month) * 64)) if count > 0 else 8
        bar_y = 294 - bar_h
        fill = "#0A0A0A" if count >= max_month * 0.5 and count > 0 else "#7FA31D"
        bars_svg.append(
            f'<rect x="{bar_x}" y="{bar_y}" width="21" height="{bar_h}" rx="4" fill="{fill}" />'
        )

    # Build 7 streak day pills inside the STREAK card
    pills_svg = []
    for i, active in enumerate(metrics["last_seven"]):
        pill_x = 444 + i * 48
        fill = "#0A0A0A" if active else "#B83B7E"
        pills_svg.append(
            f'<rect x="{pill_x}" y="252" width="40" height="34" rx="10" fill="{fill}" />'
        )

    # Build segmented language bar and legend
    bar_total_w = 772
    current_x = 24
    segments_svg = []
    legend_svg = []
    legend_x = 24

    for idx, lang in enumerate(metrics["languages"]):
        color = palette[idx % len(palette)]
        seg_w = (
            (bar_total_w - (current_x - 24))
            if idx == len(metrics["languages"]) - 1
            else int((lang["pct"] / 100) * bar_total_w)
        )
        segments_svg.append(
            f'<rect x="{current_x}" y="695" width="{seg_w}" height="28" fill="{color}" />'
        )
        current_x += seg_w

        label_text = f'{lang["name"]} {lang["pct"]}%'
        legend_svg.append(
            f'<rect x="{legend_x}" y="748" width="18" height="18" rx="5" fill="{color}" />'
            f'<text x="{legend_x + 26}" y="763" fill="#FFFFFF" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="17" font-weight="600">{label_text}</text>'
        )
        legend_x += 26 + len(label_text) * 10 + 24

    top_lang_name = metrics["languages"][0]["name"]
    month_font_size = 38 if len(metrics["best_month"]) <= 8 else 32

    return f"""<svg width="820" height="805" viewBox="0 0 820 805" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <clipPath id="lang-bar-clip">
      <rect x="24" y="695" width="772" height="28" rx="14" />
    </clipPath>
  </defs>

  <!-- Dark Rounded Container -->
  <rect width="820" height="805" rx="28" fill="#0B0D10" />

  <!-- Card 1: COMMITS (Lime Green) -->
  <rect x="20" y="20" width="382" height="296" rx="28" fill="#CCFF33" />
  <text x="46" y="64" fill="#0A0A0A" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="18" font-weight="600" letter-spacing="1.5">COMMITS</text>
  <text x="46" y="168" fill="#0A0A0A" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="90" font-weight="800">{metrics["commits"]}</text>
  {"".join(bars_svg)}

  <!-- Card 2: STREAK (Hot Pink) -->
  <rect x="418" y="20" width="382" height="296" rx="28" fill="#FF5EB3" />
  <text x="444" y="64" fill="#0A0A0A" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="18" font-weight="600" letter-spacing="1.5">STREAK</text>
  <text x="444" y="168" fill="#0A0A0A" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="90" font-weight="800">{metrics["streak"]}</text>
  <text x="444" y="210" fill="#0A0A0A" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="24" font-weight="700">days in a row</text>
  {"".join(pills_svg)}

  <!-- Card 3: BEST MONTH (Lavender) -->
  <rect x="20" y="332" width="250" height="256" rx="28" fill="#C7B3FA" />
  <text x="44" y="376" fill="#0A0A0A" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="18" font-weight="600" letter-spacing="1.2">BEST MONTH</text>
  <text x="44" y="546" fill="#0A0A0A" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="{month_font_size}" font-weight="800">{metrics["best_month"]}</text>

  <!-- Card 4: BEST DAY (Bright Orange) -->
  <rect x="285" y="332" width="250" height="256" rx="28" fill="#FA681D" />
  <text x="309" y="376" fill="#0A0A0A" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="18" font-weight="600" letter-spacing="1.2">BEST DAY</text>
  <text x="309" y="546" fill="#0A0A0A" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="56" font-weight="800">{metrics["best_day"]}</text>

  <!-- Card 5: STARS (Royal Blue) -->
  <rect x="550" y="332" width="250" height="256" rx="28" fill="#233DFF" />
  <text x="574" y="376" fill="#FFFFFF" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="18" font-weight="600" letter-spacing="1.2">STARS</text>
  <path d="M748 352 C748 372, 754 378, 774 378 C754 378, 748 384, 748 404 C748 384, 742 378, 722 378 C742 378, 748 372, 748 352 Z" fill="#FFFFFF" />
  <text x="574" y="546" fill="#FFFFFF" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="56" font-weight="800">{metrics["stars"]}</text>

  <!-- Bottom Section: LANGUAGES -->
  <text x="24" y="668" fill="#FFFFFF" font-family="ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace" font-size="18" font-weight="600" letter-spacing="1.5">LANGUAGES</text>
  <text x="796" y="670" text-anchor="end" fill="#FFFFFF" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="32" font-weight="800">{top_lang_name}</text>

  <g clip-path="url(#lang-bar-clip)">
    {"".join(segments_svg)}
  </g>

  {"".join(legend_svg)}
</svg>
"""


def main() -> None:
    user_data = fetch_github_data(USERNAME, TOKEN)
    metrics = compute_metrics(user_data)
    svg_content = render_svg(metrics)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as svg_file:
        svg_file.write(svg_content)
    print(f"Generated {OUTPUT_FILE} successfully.")


if __name__ == "__main__":
    main()
