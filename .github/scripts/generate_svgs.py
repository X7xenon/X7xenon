import base64
import html
import json
import math
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone

USERNAME = os.environ.get("GITHUB_USERNAME", "X7xenon")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, "..", ".."))
FONT_DIR = os.path.join(REPO_ROOT, ".github", "fonts")
OUT_DIR = REPO_ROOT

PALETTE = ["#FFFFFF", "#00E676", "#D71921", "#52525B"]


def _request(url: str, accept: str = "application/vnd.github+json") -> str:
    headers = {
        "User-Agent": f"{USERNAME}-telemetry-generator",
        "Accept": accept,
    }
    if GITHUB_TOKEN and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8")


def _get_json(url: str):
    return json.loads(_request(url))


def fetch_all_owned_repos(username: str) -> list[dict]:
    repos: list[dict] = []
    page = 1
    while True:
        url = f"https://api.github.com/users/{username}/repos?per_page=100&type=owner&page={page}"
        batch = _get_json(url)
        if not batch:
            break
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return repos


def fetch_contributions(username: str) -> dict:
    raw = _request(
        f"https://github.com/users/{username}/contributions",
        accept="text/html,application/xhtml+xml",
    )
    m = re.search(r"([\d,]+)\s+contributions\s+in\s+the\s+last\s+year", raw)
    total_1y = int(m.group(1).replace(",", "")) if m else None

    tds = re.findall(r"<td\b[^>]*ContributionCalendar-day[^>]*>", raw)
    cells = []
    for tag in tds:
        id_m = re.search(r'id="([^"]+)"', tag)
        date_m = re.search(r'data-date="(\d{4}-\d{2}-\d{2})"', tag)
        lvl_m = re.search(r'data-level="(\d)"', tag)
        if id_m and date_m and lvl_m:
            cells.append((id_m.group(1), date_m.group(1), int(lvl_m.group(1))))

    tips = dict(re.findall(r'<tool-tip[^>]*for="([^"]+)"[^>]*>([^<]+)</tool-tip>', raw))

    daily = []
    for cid, dt, lvl in cells:
        tip = tips.get(cid, "")
        cm = re.match(r"(\d+)\s+contribution", tip)
        cnt = int(cm.group(1)) if cm else 0
        daily.append((dt, cnt, lvl))

    daily.sort(key=lambda x: x[0])
    if total_1y is None:
        total_1y = sum(cnt for _, cnt, _ in daily)

    # Bucket daily contributions into up to 52 weekly bins (7 days per bin, aligned to end)
    tail = daily[-(52 * 7) :] if len(daily) >= 52 * 7 else daily
    weeks: list[int] = []
    for i in range(0, len(tail), 7):
        weeks.append(sum(cnt for _, cnt, _ in tail[i : i + 7]))
    while len(weeks) < 52:
        weeks.insert(0, 0)
    weeks = weeks[-52:]

    active_days = sum(1 for _, cnt, _ in daily if cnt > 0)
    peak_week = max(weeks) if weeks else 0
    return {
        "total_1y": total_1y,
        "weeks": weeks,
        "active_days": active_days,
        "peak_week": peak_week,
    }


def compute_rank(contribs: int, stars: int, repos: int) -> str:
    score = contribs * 0.6 + stars * 6.0 + repos * 2.5
    if score >= 180:
        return "S"
    if score >= 110:
        return "A+"
    if score >= 65:
        return "A"
    if score >= 35:
        return "B+"
    return "B"


def fetch_telemetry(username: str) -> dict:
    user = _get_json(f"https://api.github.com/users/{username}")
    repos = fetch_all_owned_repos(username)
    contrib = fetch_contributions(username)

    public_repos = int(user.get("public_repos", len(repos)))
    total_stars = sum(int(r.get("stargazers_count", 0)) for r in repos)
    non_fork = [r for r in repos if not r.get("fork")]

    # Determine most recently pushed non-fork project (preferring code repos over profile README repo)
    code_repos = [r for r in non_fork if r.get("name", "").lower() != username.lower()]
    push_pool = code_repos or non_fork or repos
    push_pool.sort(key=lambda r: r.get("pushed_at", ""), reverse=True)
    latest_repo = push_pool[0]["name"] if push_pool else username

    lang_bytes: dict[str, int] = {}
    lang_top_repo: dict[str, tuple[str, int]] = {}
    lang_repo_counts: dict[str, int] = {}

    for repo in non_fork:
        langs_url = repo.get("languages_url")
        if not langs_url:
            continue
        repo_langs = _get_json(langs_url)
        for lang, b in repo_langs.items():
            if b <= 0:
                continue
            lang_bytes[lang] = lang_bytes.get(lang, 0) + b
            lang_repo_counts[lang] = lang_repo_counts.get(lang, 0) + 1
            prev = lang_top_repo.get(lang)
            if prev is None or b > prev[1]:
                lang_top_repo[lang] = (repo["name"], b)

    total_bytes = sum(lang_bytes.values()) or 1
    sorted_langs = sorted(lang_bytes.items(), key=lambda x: -x[1])

    top_rows = []
    for idx, (lang, b) in enumerate(sorted_langs[:3]):
        pct = (b / total_bytes) * 100.0
        top_repo = lang_top_repo.get(lang, ("", 0))[0]
        rcount = lang_repo_counts.get(lang, 0)
        top_rows.append(
            {
                "name": lang.upper(),
                "bytes": b,
                "pct": pct,
                "color": PALETTE[idx],
                "top_repo": top_repo.upper(),
                "repo_count": rcount,
            }
        )

    if len(sorted_langs) > 3:
        other_bytes = sum(b for _, b in sorted_langs[3:])
        other_pct = (other_bytes / total_bytes) * 100.0
        short_map = {
            "JAVASCRIPT": "JS",
            "TYPESCRIPT": "TS",
            "BATCHFILE": "BAT",
            "POWERSHELL": "PS1",
            "PLPGSQL": "SQL",
            "VBSCRIPT": "VBS",
        }
        other_names = fit_tags([short_map.get(k.upper(), k.upper()) for k, _ in sorted_langs[3:]], 22)
        top_rows.append(
            {
                "name": "OTHER",
                "bytes": other_bytes,
                "pct": other_pct,
                "color": PALETTE[3],
                "top_repo": other_names,
                "repo_count": len(sorted_langs) - 3,
            }
        )

    rank = compute_rank(contrib["total_1y"], total_stars, public_repos)

    return {
        "username": username,
        "sync_date": datetime.now(timezone.utc).strftime("%Y.%m.%d"),
        "contribs_1y": contrib["total_1y"],
        "weeks": contrib["weeks"],
        "active_days": contrib["active_days"],
        "peak_week": contrib["peak_week"],
        "total_stars": total_stars,
        "public_repos": public_repos,
        "non_fork_count": len(non_fork),
        "rank": rank,
        "latest_repo": latest_repo,
        "lang_rows": top_rows,
        "lang_count": len(sorted_langs),
        "total_kb": round(total_bytes / 1024),
    }


def load_fonts_css() -> str:
    with open(os.path.join(FONT_DIR, "ndot57.otf"), "rb") as f:
        ndot57_b64 = base64.b64encode(f.read()).decode("ascii")
    with open(os.path.join(FONT_DIR, "ndot55.otf"), "rb") as f:
        ndot55_b64 = base64.b64encode(f.read()).decode("ascii")
    return f"""
    @font-face {{
      font-family: 'NDot57';
      src: url('data:font/opentype;base64,{ndot57_b64}') format('opentype');
      font-weight: bold;
    }}
    @font-face {{
      font-family: 'NDot55';
      src: url('data:font/opentype;base64,{ndot55_b64}') format('opentype');
      font-weight: normal;
    }}"""


def shared_defs(prefix: str) -> str:
    return f"""  <defs>
    <linearGradient id="{prefix}-bg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#09090C" />
      <stop offset="100%" stop-color="#020203" />
    </linearGradient>
    <pattern id="{prefix}-dots" width="14" height="14" patternUnits="userSpaceOnUse">
      <circle cx="7" cy="7" r="0.65" fill="#181820" />
    </pattern>
    <radialGradient id="{prefix}-dot-mask" cx="50%" cy="50%" r="65%">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.9" />
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0.15" />
    </radialGradient>
    <mask id="{prefix}-mask">
      <rect x="1" y="1" width="478" height="238" rx="15" fill="url(#{prefix}-dot-mask)" />
    </mask>
  </defs>"""


def corner_ticks() -> str:
    return """  <!-- Architectural Corner Registration Ticks -->
  <path d="M12 18 V12 H18 M462 12 H468 V18 M12 222 V228 H18 M462 228 H468 V222" stroke="#2D2D38" stroke-width="1" fill="none" />"""


def fmt_num(val: int) -> str:
    return f"{val:02d}" if val < 10 else f"{val:,}"


def truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "."


def fit_tags(items: list[str], max_len: int) -> str:
    chosen: list[str] = []
    for idx, item in enumerate(items):
        candidate = " · ".join(chosen + [item])
        remaining = len(items) - idx - 1
        suffix = f" · +{remaining}" if remaining > 0 else ""
        if len(candidate) + (len(suffix) if remaining > 0 and idx >= 2 else 0) <= max_len:
            chosen.append(item)
        else:
            if remaining >= 0:
                rem_all = len(items) - len(chosen)
                if rem_all > 0 and chosen:
                    tag = f" · +{rem_all}"
                    if len(" · ".join(chosen) + tag) <= max_len:
                        return " · ".join(chosen) + tag
            break
    if not chosen and items:
        return truncate(items[0], max_len)
    return " · ".join(chosen)


def build_stats_svg(data: dict, font_css: str) -> str:
    weeks = data["weeks"]
    max_w = max(weeks) if weeks and max(weeks) > 0 else 1

    # 52 weekly columns across x=26..454 (6 vertical LED rows)
    matrix_elements = []
    start_x = 26.0
    end_x = 454.0
    step_x = (end_x - start_x) / 51.0
    base_y = 190.0
    step_y = 6.4
    max_rows = 6

    for i, val in enumerate(weeks):
        cx = start_x + i * step_x
        if val <= 0:
            lit = 0
            ratio = 0.0
        else:
            ratio = val / max_w
            lit = max(1, min(max_rows, math.ceil(math.sqrt(ratio) * max_rows)))

        for row in range(max_rows):
            cy = base_y - row * step_y
            if row < lit:
                if row == lit - 1 and ratio >= 0.72:
                    color = "#D71921"
                elif row >= max_rows - 2:
                    color = "#FFFFFF"
                else:
                    color = "#B4B4BE"
                matrix_elements.append(
                    f'    <circle cx="{cx:.1f}" cy="{cy:.1f}" r="1.85" fill="{color}" />'
                )
            else:
                bg_color = "#1B1B24" if row == 0 else "#121218"
                matrix_elements.append(
                    f'    <circle cx="{cx:.1f}" cy="{cy:.1f}" r="1.35" fill="{bg_color}" />'
                )

    matrix_svg = "\n".join(matrix_elements)
    contribs_str = html.escape(fmt_num(data["contribs_1y"]))
    stars_str = html.escape(fmt_num(data["total_stars"]))
    repos_str = html.escape(fmt_num(data["public_repos"]))
    rank_str = html.escape(data["rank"])
    sync_str = html.escape(data["sync_date"])
    latest_repo = html.escape(truncate(data["latest_repo"].upper(), 22))
    pulse_meta = html.escape(f"{data['active_days']} ACTIVE DAYS · PEAK {data['peak_week']}/WK")

    return f"""<svg width="480" height="240" viewBox="0 0 480 240" fill="none" xmlns="http://www.w3.org/2000/svg">
  <style>{font_css}
    .frame {{ fill: url(#stats-bg); stroke: #22222A; stroke-width: 1px; }}
    .ndot-title {{ font-family: 'NDot57', 'Space Mono', monospace; font-size: 12px; fill: #FFFFFF; letter-spacing: 2px; }}
    .ndot-num {{ font-family: 'NDot57', 'Space Mono', monospace; font-size: 27px; fill: #FFFFFF; letter-spacing: 1px; }}
    .ndot-num-red {{ font-family: 'NDot57', 'Space Mono', monospace; font-size: 27px; fill: #D71921; letter-spacing: 1px; }}
    .mono-sub {{ font-family: 'NDot55', 'Space Mono', monospace; font-size: 9px; fill: #8A8A94; letter-spacing: 1.4px; }}
    .mono-meta {{ font-family: 'NDot55', 'Space Mono', monospace; font-size: 8.5px; fill: #A1A1AA; letter-spacing: 1.2px; }}
    .pill-bg {{ fill: #0B0B0F; stroke: #22222B; stroke-width: 1px; }}
    .pill-text {{ font-family: 'NDot55', 'Space Mono', monospace; font-size: 8.5px; fill: #B4B4BE; letter-spacing: 1.1px; }}
    .pulse {{ animation: pulse 2.4s infinite ease-in-out; }}
    @keyframes pulse {{ 0%, 100% {{ opacity: 1; }} 50% {{ opacity: 0.3; }} }}
  </style>
{shared_defs("stats")}
  <rect x="0.5" y="0.5" width="479" height="239" rx="16" class="frame" />
  <rect x="1" y="1" width="478" height="238" rx="15" fill="url(#stats-dots)" mask="url(#stats-mask)" />
{corner_ticks()}

  <!-- Header -->
  <circle cx="25" cy="27" r="3.5" fill="#D71921" />
  <text x="36" y="31" class="ndot-title">SYS // TELEMETRY</text>

  <rect x="330" y="15" width="128" height="24" rx="12" class="pill-bg" />
  <circle cx="343" cy="27" r="2.8" fill="#00E676" class="pulse" />
  <text x="353" y="30" class="pill-text">SYNC · {sync_str}</text>

  <line x1="22" y1="48" x2="458" y2="48" stroke="#181820" stroke-width="1" />

  <!-- KPI Grid -->
  <g transform="translate(24, 65)">
    <text x="0" y="23" class="ndot-num">{contribs_str}</text>
    <text x="0" y="40" class="mono-sub">CONTRIBS (1Y)</text>
  </g>
  <line x1="134" y1="64" x2="134" y2="108" stroke="#16161E" stroke-width="1" />

  <g transform="translate(148, 65)">
    <text x="0" y="23" class="ndot-num">{stars_str}</text>
    <text x="0" y="40" class="mono-sub">TOTAL STARS</text>
  </g>
  <line x1="248" y1="64" x2="248" y2="108" stroke="#16161E" stroke-width="1" />

  <g transform="translate(262, 65)">
    <text x="0" y="23" class="ndot-num">{repos_str}</text>
    <text x="0" y="40" class="mono-sub">PUBLIC REPOS</text>
  </g>
  <line x1="362" y1="64" x2="362" y2="108" stroke="#16161E" stroke-width="1" />

  <g transform="translate(376, 65)">
    <text x="0" y="23" class="ndot-num-red">{rank_str}</text>
    <text x="0" y="40" class="mono-sub">SYSTEM RANK</text>
  </g>

  <line x1="22" y1="120" x2="458" y2="120" stroke="#181820" stroke-width="1" />

  <!-- 52-Week Dot-Matrix Activity Telemetry -->
  <text x="24" y="138" class="mono-sub">ACTIVITY PULSE // 52W</text>
  <text x="456" y="138" text-anchor="end" class="mono-meta">{pulse_meta}</text>

  <g>
{matrix_svg}
  </g>

  <line x1="22" y1="204" x2="458" y2="204" stroke="#181820" stroke-width="1" />

  <!-- Footer -->
  <circle cx="26" cy="220" r="2.5" fill="#D71921" />
  <text x="35" y="223" class="mono-meta">NODE: X7XENON</text>
  <text x="456" y="223" text-anchor="end" class="mono-meta">HEAD: {latest_repo}</text>
</svg>
"""


def build_languages_svg(data: dict, font_css: str) -> str:
    rows = data["lang_rows"]
    bar_total_w = 432.0
    gap = 3.0
    usable_w = bar_total_w - gap * max(0, len(rows) - 1)

    # Compute segment widths with minimum 6px floor so small segments remain crisp
    raw_widths = [max(6.0, (r["pct"] / 100.0) * usable_w) for r in rows]
    scale = usable_w / sum(raw_widths) if raw_widths else 1.0
    widths = [w * scale for w in raw_widths]

    bar_rects = []
    cur_x = 0.0
    for r, w in zip(rows, widths):
        bar_rects.append(
            f'    <rect x="{cur_x:.1f}" y="0" width="{w:.1f}" height="7" rx="3.5" fill="{r["color"]}" />'
        )
        cur_x += w + gap
    bar_svg = "\n".join(bar_rects)

    row_blocks = []
    base_row_y = 92
    row_pitch = 28

    for idx, r in enumerate(rows):
        y = base_row_y + idx * row_pitch
        name = html.escape(truncate(r["name"], 12))
        pct_str = html.escape(f"{r['pct']:.1f}%")
        tag_text = (
            truncate(r["top_repo"], 22)
            if r["name"] == "OTHER"
            else f"{r['repo_count']} REPO{'S' if r['repo_count'] != 1 else ''} · {truncate(r['top_repo'], 14)}"
        )
        tag_str = html.escape(tag_text)
        pct_fill = "#FFFFFF" if idx == 0 else "#D4D4D8" if idx < 3 else "#A1A1AA"

        # 10-dot LED proportion gauge (x=156..228)
        lit_dots = max(1, min(10, round(r["pct"] / 10.0)))
        dots = []
        for d in range(10):
            dx = 158 + d * 8.0
            dot_color = r["color"] if d < lit_dots else "#1E1E27"
            dots.append(f'      <circle cx="{dx:.1f}" cy="{y - 4}" r="2.0" fill="{dot_color}" />')
        dots_svg = "\n".join(dots)

        row_blocks.append(
            f"""  <g>
    <circle cx="28" cy="{y - 4}" r="3.5" fill="{r['color']}" />
    <text x="41" y="{y}" class="mono-lang">{name}</text>
{dots_svg}
    <text x="246" y="{y}" class="mono-desc">{tag_str}</text>
    <text x="456" y="{y}" text-anchor="end" class="mono-pct" fill="{pct_fill}">{pct_str}</text>
  </g>"""
        )

    rows_svg = "\n".join(row_blocks)

    if len(rows) >= 2:
        core_pct = rows[0]["pct"] + rows[1]["pct"]
        core_label = html.escape(f"CORE: {rows[0]['name']} + {rows[1]['name']} ({core_pct:.1f}%)")
    elif rows:
        core_label = html.escape(f"CORE: {rows[0]['name']} ({rows[0]['pct']:.1f}%)")
    else:
        core_label = "CORE: NONE"

    sources_pill = html.escape(f"{data['non_fork_count']} SOURCES")
    footer_right = html.escape(f"{data['lang_count']} LANGS · {data['total_kb']:,} KB")

    return f"""<svg width="480" height="240" viewBox="0 0 480 240" fill="none" xmlns="http://www.w3.org/2000/svg">
  <style>{font_css}
    .frame {{ fill: url(#lang-bg); stroke: #22222A; stroke-width: 1px; }}
    .ndot-title {{ font-family: 'NDot57', 'Space Mono', monospace; font-size: 12px; fill: #FFFFFF; letter-spacing: 2px; }}
    .mono-lang {{ font-family: 'NDot57', 'Space Mono', monospace; font-size: 10.5px; fill: #FFFFFF; letter-spacing: 1.4px; }}
    .mono-pct {{ font-family: 'NDot57', 'Space Mono', monospace; font-size: 10.5px; letter-spacing: 1px; }}
    .mono-desc {{ font-family: 'NDot55', 'Space Mono', monospace; font-size: 8.5px; fill: #8E8E98; letter-spacing: 1px; }}
    .mono-meta {{ font-family: 'NDot55', 'Space Mono', monospace; font-size: 8.5px; fill: #A1A1AA; letter-spacing: 1.2px; }}
    .pill-bg {{ fill: #0B0B0F; stroke: #22222B; stroke-width: 1px; }}
    .pill-text {{ font-family: 'NDot55', 'Space Mono', monospace; font-size: 8.5px; fill: #B4B4BE; letter-spacing: 1.1px; }}
  </style>
{shared_defs("lang")}
  <rect x="0.5" y="0.5" width="479" height="239" rx="16" class="frame" />
  <rect x="1" y="1" width="478" height="238" rx="15" fill="url(#lang-dots)" mask="url(#lang-mask)" />
{corner_ticks()}

  <!-- Header -->
  <circle cx="25" cy="27" r="3.5" fill="#D71921" />
  <text x="36" y="31" class="ndot-title">SYS // RUNTIME ALLOCATION</text>

  <rect x="364" y="15" width="94" height="24" rx="12" class="pill-bg" />
  <text x="411" y="30" text-anchor="middle" class="pill-text">{sources_pill}</text>

  <line x1="22" y1="48" x2="458" y2="48" stroke="#181820" stroke-width="1" />

  <!-- Segmented Allocation Bar -->
  <g transform="translate(24, 60)">
{bar_svg}
  </g>

  <!-- Language Breakdown Rows -->
{rows_svg}

  <line x1="22" y1="204" x2="458" y2="204" stroke="#181820" stroke-width="1" />

  <!-- Footer -->
  <circle cx="26" cy="220" r="2.5" fill="#00E676" />
  <text x="35" y="223" class="mono-meta">{core_label}</text>
  <text x="456" y="223" text-anchor="end" class="mono-meta">{footer_right}</text>
</svg>
"""


def main() -> None:
    font_css = load_fonts_css()
    data = fetch_telemetry(USERNAME)

    stats_svg = build_stats_svg(data, font_css)
    languages_svg = build_languages_svg(data, font_css)

    with open(os.path.join(OUT_DIR, "stats.svg"), "w", encoding="utf-8") as f:
        f.write(stats_svg)

    with open(os.path.join(OUT_DIR, "languages.svg"), "w", encoding="utf-8") as f:
        f.write(languages_svg)

    print(
        f"Updated SVGs for {USERNAME}: "
        f"contribs={data['contribs_1y']}, stars={data['total_stars']}, "
        f"repos={data['public_repos']}, rank={data['rank']}, "
        f"langs={[(r['name'], round(r['pct'], 1)) for r in data['lang_rows']]}"
    )


if __name__ == "__main__":
    main()
