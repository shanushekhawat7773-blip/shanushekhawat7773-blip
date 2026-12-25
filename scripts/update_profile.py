#!/usr/bin/env python3
"""Generate an aesthetic, dark/light-adaptive, recruiter-focused GitHub profile README.

Zero external dependencies — uses only the Python standard library.
Fetches live repository metadata and language statistics from the GitHub REST API,
renders self-hosted SVG visuals (hero banner, live metrics + language breakdown,
clickable project cards, and footer), and updates README.md automatically.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
ASSETS_DIR = ROOT / "assets"
CARDS_DIR = ASSETS_DIR / "cards"
README_PATH = ROOT / "README.md"

FONT_SANS = (
    "'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', "
    "Roboto, Helvetica, Arial, sans-serif"
)
FONT_MONO = (
    "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Monaco, "
    "Consolas, 'Liberation Mono', monospace"
)

# Authentic GitHub language colors with tasteful contrast
LANG_COLORS: dict[str, str] = {
    "Python": "#3572A5",
    "TypeScript": "#3178C6",
    "JavaScript": "#EAB308",
    "CSS": "#8B5CF6",
    "HTML": "#E34C26",
    "Dockerfile": "#0EA5E9",
    "Shell": "#10B981",
    "PowerShell": "#012456",
    "Jupyter Notebook": "#DA5B0B",
    "C++": "#F34B7D",
    "C": "#64748B",
    "Go": "#00ADD8",
    "Rust": "#DEA584",
    "Java": "#B07219",
    "Kotlin": "#A97BFF",
    "SQL": "#E38C00",
    "YAML": "#CB171E",
    "Markdown": "#64748B",
}

THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0D1117",
        "card_bg": "#111827",
        "card_bg_alt": "#0F172A",
        "inset_bg": "#172033",
        "border": "#243044",
        "border_soft": "#1C2638",
        "divider": "#1E293B",
        "text": "#F8FAFC",
        "text_sub": "#CBD5E1",
        "text_muted": "#94A3B8",
        "text_dim": "#64748B",
        "accent": "#38BDF8",
        "accent_2": "#818CF8",
        "emerald": "#34D399",
        "emerald_bg": "#064E3B",
        "emerald_border": "#047857",
        "featured_text": "#7DD3FC",
        "featured_bg": "#0C2D48",
        "featured_border": "#0369A1",
        "new_text": "#6EE7B7",
        "new_bg": "#06372C",
        "new_border": "#059669",
        "pill_bg": "#162032",
        "pill_border": "#26354D",
        "pill_text": "#CBD5E1",
        "grid_dot": "#1E293B",
        "bar_track": "#1E293B",
        "glow_1": "#4F46E5",
        "glow_2": "#0EA5E9",
        "glow_opacity": "0.22",
        "node_stroke": "#334155",
    },
    "light": {
        "bg": "#FFFFFF",
        "card_bg": "#FFFFFF",
        "card_bg_alt": "#F8FAFC",
        "inset_bg": "#F1F5F9",
        "border": "#E2E8F0",
        "border_soft": "#E2E8F0",
        "divider": "#E2E8F0",
        "text": "#0F172A",
        "text_sub": "#334155",
        "text_muted": "#475569",
        "text_dim": "#64748B",
        "accent": "#0284C7",
        "accent_2": "#4F46E5",
        "emerald": "#059669",
        "emerald_bg": "#ECFDF5",
        "emerald_border": "#A7F3D0",
        "featured_text": "#0369A1",
        "featured_bg": "#F0F9FF",
        "featured_border": "#BAE6FD",
        "new_text": "#047857",
        "new_bg": "#ECFDF5",
        "new_border": "#A7F3D0",
        "pill_bg": "#F1F5F9",
        "pill_border": "#E2E8F0",
        "pill_text": "#334155",
        "grid_dot": "#CBD5E1",
        "bar_track": "#E2E8F0",
        "glow_1": "#6366F1",
        "glow_2": "#38BDF8",
        "glow_opacity": "0.14",
        "node_stroke": "#CBD5E1",
    },
}


def esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def approx_text_width(text: str, font_size: float, mono: bool = False) -> float:
    factor = 0.62 if mono else 0.54
    wide = sum(1 for ch in text if ch in "MW@#%&")
    narrow = sum(1 for ch in text if ch in "ilIjtf.,:;|!()[] ")
    regular = len(text) - wide - narrow
    return (regular * factor + wide * (factor + 0.22) + narrow * (factor - 0.20)) * font_size


def slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip()).strip("-").lower()
    return s or "repo"


def human_date(iso_str: str | None) -> str:
    if not iso_str:
        return "—"
    try:
        parsed = dt.datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return parsed.strftime("%b %Y")
    except ValueError:
        return iso_str[:10]


def full_date(iso_str: str | None) -> str:
    if not iso_str:
        return "—"
    try:
        parsed = dt.datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return parsed.strftime("%b %d, %Y")
    except ValueError:
        return iso_str[:10]


def format_bytes(num_bytes: int) -> str:
    if num_bytes >= 1_048_576:
        return f"{num_bytes / 1_048_576:.1f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KB"
    return f"{num_bytes} B"


def is_recent(iso_str: str | None, days: int = 30) -> bool:
    if not iso_str:
        return False
    try:
        parsed = dt.datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        now = dt.datetime.now(dt.timezone.utc)
        return (now - parsed).days <= days
    except ValueError:
        return False


def lang_color(lang: str | None) -> str:
    if not lang:
        return "#64748B"
    return LANG_COLORS.get(lang, "#6366F1")


def wrap_description(text: str, width: int = 56, max_lines: int = 3) -> list[str]:
    clean = " ".join((text or "No description provided yet.").split())
    lines = textwrap.wrap(clean, width=width, break_long_words=True, break_on_hyphens=True)
    if not lines:
        return ["Repository hosted on GitHub."]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1].rstrip(" .,:;-")
        if len(last) > width - 1:
            last = last[: width - 2].rstrip(" .,:;-")
        lines[-1] = f"{last}…"
    return lines


def gh_api_get(endpoint: str, token: str | None, use_gh_cli: bool) -> Any:
    if use_gh_cli:
        gh_bin = shutil.which("gh") or "gh"
        res = subprocess.run(
            [gh_bin, "api", endpoint],
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(res.stdout)

    url = endpoint if endpoint.startswith("http") else f"https://api.github.com/{endpoint.lstrip('/')}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "arun-singh-profile-builder",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_repos_and_languages(
    username: str,
    config: dict[str, Any],
    token: str | None,
    use_gh_cli: bool,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, int]]:
    user_data = gh_api_get(f"users/{username}", token, use_gh_cli)
    all_repos: list[dict[str, Any]] = []
    page = 1
    while True:
        batch = gh_api_get(
            f"users/{username}/repos?per_page=100&sort=pushed&direction=desc&page={page}",
            token,
            use_gh_cli,
        )
        if not batch:
            break
        all_repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    exclude = {r.lower() for r in config.get("exclude_repos", [username])}
    include_forks = bool(config.get("include_forks", False))

    filtered: list[dict[str, Any]] = []
    for repo in all_repos:
        if repo.get("private") or repo.get("archived"):
            continue
        if repo["name"].lower() in exclude:
            continue
        if repo.get("fork") and not include_forks:
            continue
        filtered.append(repo)

    # Fetch exact language bytes for every repo
    lang_totals: dict[str, int] = {}
    for repo in filtered:
        try:
            langs = gh_api_get(f"repos/{username}/{repo['name']}/languages", token, use_gh_cli)
        except Exception:
            langs = {}
        repo["_languages"] = langs if isinstance(langs, dict) else {}
        for lang_name, byte_count in repo["_languages"].items():
            lang_totals[lang_name] = lang_totals.get(lang_name, 0) + int(byte_count)

    # Sort: Featured (in explicit order) -> Stars desc -> Most recently pushed desc
    featured_order = {name.lower(): idx for idx, name in enumerate(config.get("featured_repos", []))}

    # Sort featured explicitly, then non-featured by stars desc then pushed_at desc
    featured = [r for r in filtered if r["name"].lower() in featured_order]
    featured.sort(key=lambda r: featured_order[r["name"].lower()])

    others = [r for r in filtered if r["name"].lower() not in featured_order]
    others.sort(
        key=lambda r: (
            int(r.get("stargazers_count", 0)),
            r.get("pushed_at") or r.get("updated_at") or "",
        ),
        reverse=True,
    )

    ordered_repos = featured + others
    return user_data, ordered_repos, lang_totals


def render_hero_svg(config: dict[str, Any], theme_name: str, repo_count: int) -> str:
    t = THEMES[theme_name]
    w, h = 960, 274
    name = esc(config.get("display_name", config["username"]))
    status = config.get("status_pill", "AVAILABLE FOR OPPORTUNITIES")
    status_w = min(640, int(approx_text_width(status, 10.2, mono=True) + len(status) * 0.40 + 36))
    tagline_lines = config.get("tagline_lines", [])
    credentials = config.get("credentials", [])

    # Credential chips layout
    chips_svg = []
    cx = 48.0
    cy = 208
    for cred in credentials:
        cw = approx_text_width(cred, 11.2, mono=False) + 28
        if cx + cw > 685:
            break
        chips_svg.append(
            f'<rect x="{cx:.1f}" y="{cy}" width="{cw:.1f}" height="27" rx="13.5" '
            f'fill="{t["pill_bg"]}" stroke="{t["pill_border"]}" stroke-width="1"/>'
            f'<text x="{cx + cw / 2:.1f}" y="{cy + 17.5}" text-anchor="middle" '
            f'font-family="{FONT_SANS}" font-size="11.2" font-weight="500" '
            f'fill="{t["pill_text"]}">{esc(cred)}</text>'
        )
        cx += cw + 8

    # Tagline lines
    tagline_svg = []
    for i, line in enumerate(tagline_lines[:2]):
        y = 158 + i * 24
        tagline_svg.append(
            f'<text x="48" y="{y}" font-family="{FONT_SANS}" font-size="16" '
            f'font-weight="400" fill="{t["text_muted"]}">{esc(line)}</text>'
        )

    # Geometric neural/archival node cluster on the right
    node_art = f"""
  <g transform="translate(806, 136)">
    <circle cx="0" cy="0" r="104" fill="none" stroke="{t["node_stroke"]}" stroke-width="1" opacity="0.45"/>
    <circle cx="0" cy="0" r="74" fill="none" stroke="{t["node_stroke"]}" stroke-width="1" stroke-dasharray="4 6" opacity="0.65"/>
    <circle cx="0" cy="0" r="44" fill="none" stroke="{t["accent"]}" stroke-width="1" opacity="0.35"/>

    <!-- Connections -->
    <g stroke="{t["accent_2"]}" stroke-width="1.2" opacity="0.45">
      <line x1="-62" y1="-44" x2="0" y2="0"/>
      <line x1="68" y1="-34" x2="0" y2="0"/>
      <line x1="50" y1="62" x2="0" y2="0"/>
      <line x1="-54" y1="54" x2="0" y2="0"/>
      <line x1="-62" y1="-44" x2="10" y2="-74"/>
      <line x1="10" y1="-74" x2="68" y2="-34"/>
      <line x1="68" y1="-34" x2="88" y2="26"/>
      <line x1="88" y1="26" x2="50" y2="62"/>
      <line x1="50" y1="62" x2="-54" y2="54"/>
      <line x1="-54" y1="54" x2="-82" y2="6"/>
      <line x1="-82" y1="6" x2="-62" y2="-44"/>
    </g>

    <!-- Orbital rotating ring accent -->
    <g class="orbit">
      <circle cx="74" cy="0" r="4" fill="{t["accent"]}"/>
      <circle cx="-74" cy="0" r="3" fill="{t["accent_2"]}"/>
    </g>

    <!-- Nodes -->
    <circle cx="-62" cy="-44" r="5" fill="{t["card_bg"]}" stroke="{t["accent"]}" stroke-width="2"/>
    <circle cx="10" cy="-74" r="4" fill="{t["card_bg"]}" stroke="{t["accent_2"]}" stroke-width="1.8"/>
    <circle cx="68" cy="-34" r="5.5" fill="{t["card_bg"]}" stroke="{t["emerald"]}" stroke-width="2"/>
    <circle cx="88" cy="26" r="3.5" fill="{t["card_bg"]}" stroke="{t["accent"]}" stroke-width="1.5"/>
    <circle cx="50" cy="62" r="5" fill="{t["card_bg"]}" stroke="{t["accent_2"]}" stroke-width="2"/>
    <circle cx="-54" cy="54" r="4.5" fill="{t["card_bg"]}" stroke="{t["accent"]}" stroke-width="1.8"/>
    <circle cx="-82" cy="6" r="3.5" fill="{t["card_bg"]}" stroke="{t["emerald"]}" stroke-width="1.5"/>

    <!-- Core badge -->
    <circle cx="0" cy="0" r="21" fill="{t["inset_bg"]}" stroke="url(#accentGrad)" stroke-width="2"/>
    <text x="0" y="5" text-anchor="middle" font-family="{FONT_MONO}" font-size="11.5" font-weight="700" fill="{t["text"]}">AI</text>

    <!-- Tiny repo counter chip -->
    <rect x="-46" y="84" width="92" height="22" rx="11" fill="{t["pill_bg"]}" stroke="{t["pill_border"]}" stroke-width="1"/>
    <text x="0" y="99" text-anchor="middle" font-family="{FONT_MONO}" font-size="9.5" font-weight="600" fill="{t["text_muted"]}">{{repo_count}} LIVE REPOS</text>
  </g>"""

    # Tiny repo counter chip
    repo_badge = f"{repo_count} LIVE REPO" if repo_count == 1 else f"{repo_count} LIVE REPOS"
    repo_badge_w = approx_text_width(repo_badge, 9.5, mono=True) + 24
    node_art = node_art.replace(
        '<rect x="-46" y="84" width="92" height="22" rx="11"',
        f'<rect x="{-repo_badge_w / 2:.1f}" y="84" width="{repo_badge_w:.1f}" height="22" rx="11"',
    )
    node_art = node_art.replace("{repo_count} LIVE REPOS", repo_badge)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{name} — GitHub Profile Banner">
  <defs>
    <clipPath id="heroClip">
      <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="18"/>
    </clipPath>
    <linearGradient id="accentGrad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{t["accent_2"]}"/>
      <stop offset="50%" stop-color="{t["accent"]}"/>
      <stop offset="100%" stop-color="{t["emerald"]}"/>
    </linearGradient>
    <radialGradient id="glowLeft" cx="18%" cy="18%" r="58%">
      <stop offset="0%" stop-color="{t["glow_1"]}" stop-opacity="{t["glow_opacity"]}"/>
      <stop offset="100%" stop-color="{t["glow_1"]}" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glowRight" cx="84%" cy="52%" r="48%">
      <stop offset="0%" stop-color="{t["glow_2"]}" stop-opacity="{t["glow_opacity"]}"/>
      <stop offset="100%" stop-color="{t["glow_2"]}" stop-opacity="0"/>
    </radialGradient>
    <pattern id="dotGrid" width="24" height="24" patternUnits="userSpaceOnUse">
      <circle cx="1" cy="1" r="1" fill="{t["grid_dot"]}" opacity="0.55"/>
    </pattern>
    <style>
      @keyframes pulse {{
        0%, 100% {{ opacity: 1; transform: scale(1); }}
        50% {{ opacity: 0.45; transform: scale(0.88); }}
      }}
      @keyframes spinSlow {{
        from {{ transform: rotate(0deg); }}
        to {{ transform: rotate(360deg); }}
      }}
      .pulse-dot {{
        transform-box: fill-box;
        transform-origin: center;
        animation: pulse 2.6s ease-in-out infinite;
      }}
      .orbit {{
        transform-origin: 0px 0px;
        animation: spinSlow 24s linear infinite;
      }}
      @media (prefers-reduced-motion: reduce) {{
        .pulse-dot, .orbit {{ animation: none; }}
      }}
    </style>
  </defs>

  <g clip-path="url(#heroClip)">
    <rect width="{w}" height="{h}" fill="{t["card_bg_alt"]}"/>
    <rect width="{w}" height="{h}" fill="url(#dotGrid)"/>
    <rect width="{w}" height="{h}" fill="url(#glowLeft)"/>
    <rect width="{w}" height="{h}" fill="url(#glowRight)"/>
    <!-- Top signature gradient hairline -->
    <rect x="0" y="0" width="{w}" height="3.5" fill="url(#accentGrad)"/>

    <!-- Status pill -->
    <rect x="48" y="34" width="{status_w}" height="26" rx="13" fill="{t["emerald_bg"]}" stroke="{t["emerald_border"]}" stroke-width="1"/>
    <circle cx="64" cy="47" r="3.8" fill="{t["emerald"]}" class="pulse-dot"/>
    <text x="76" y="50.8" font-family="{FONT_MONO}" font-size="10.2" font-weight="600" letter-spacing="0.4" fill="{t["new_text"]}">{esc(status)}</text>

    <!-- Display Name -->
    <text x="48" y="118" font-family="{FONT_SANS}" font-size="50" font-weight="800" letter-spacing="-1.6" fill="{t["text"]}">{name}</text>

    <!-- Tagline -->
    {"".join(tagline_svg)}

    <!-- Credentials -->
    {"".join(chips_svg)}

    <!-- Minimal neural network mark -->
    {node_art}
  </g>

  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="18" fill="none" stroke="{t["border"]}" stroke-width="1"/>
</svg>
"""


def render_stats_svg(
    repos: list[dict[str, Any]],
    lang_totals: dict[str, int],
    theme_name: str,
) -> str:
    t = THEMES[theme_name]
    w, h = 960, 196

    total_repos = len(repos)
    total_stars = sum(int(r.get("stargazers_count", 0)) for r in repos)
    total_bytes = sum(lang_totals.values())
    all_topics = {topic.lower() for r in repos for topic in r.get("topics", [])}
    latest_repo = max(
        repos,
        key=lambda r: r.get("pushed_at") or r.get("updated_at") or "",
        default=None,
    )
    latest_date = full_date(latest_repo.get("pushed_at") if latest_repo else None)
    latest_name = latest_repo["name"] if latest_repo else "—"
    if len(latest_name) > 22:
        latest_name = latest_name[:20] + "…"

    # Honest, high-signal 2nd KPI: switch to Total Stars once >= 5 stars
    if total_stars >= 5:
        kpi2_label = "TOTAL STARS"
        kpi2_val = f"{total_stars:,}"
        kpi2_sub = "Across public repos"
    else:
        kpi2_label = "CODEBASE VOLUME"
        kpi2_val = format_bytes(total_bytes)
        kpi2_sub = f"{len(all_topics)} tagged domains"

    kpis = [
        ("PUBLIC PROJECTS", str(total_repos), "Original, non-archived"),
        (kpi2_label, kpi2_val, kpi2_sub),
        ("LANGUAGES", str(len(lang_totals)), f"Top: {max(lang_totals, key=lang_totals.get) if lang_totals else '—'}"),
        ("LATEST ACTIVITY", latest_date, latest_name),
    ]

    kpi_svg = []
    col_w = w / 4
    for i, (label, val, sub) in enumerate(kpis):
        x = i * col_w + 32
        if i > 0:
            dx = i * col_w
            kpi_svg.append(
                f'<line x1="{dx:.1f}" y1="26" x2="{dx:.1f}" y2="96" stroke="{t["divider"]}" stroke-width="1"/>'
            )
        kpi_svg.append(
            f'<text x="{x:.1f}" y="42" font-family="{FONT_MONO}" font-size="10" font-weight="600" '
            f'letter-spacing="0.8" fill="{t["text_dim"]}">{esc(label)}</text>'
            f'<text x="{x:.1f}" y="73" font-family="{FONT_SANS}" font-size="25" font-weight="700" '
            f'letter-spacing="-0.6" fill="{t["text"]}">{esc(val)}</text>'
            f'<text x="{x:.1f}" y="93" font-family="{FONT_SANS}" font-size="11.5" '
            f'fill="{t["text_muted"]}">{esc(sub)}</text>'
        )

    # Top languages breakdown bar
    sorted_langs = sorted(lang_totals.items(), key=lambda kv: kv[1], reverse=True)
    top_langs = sorted_langs[:5]
    other_bytes = sum(v for _, v in sorted_langs[5:])
    if other_bytes > 0:
        top_langs.append(("Other", other_bytes))

    bar_x, bar_y, bar_w, bar_h = 32.0, 146.0, 896.0, 10.0
    segs_svg = []
    legend_svg = []
    if total_bytes > 0:
        cur_x = bar_x
        gap = 2.5
        total_gaps = max(0, len(top_langs) - 1) * gap
        usable_w = bar_w - total_gaps
        for idx, (lang_name, byte_count) in enumerate(top_langs):
            pct = (byte_count / total_bytes) * 100.0
            seg_w = max(4.0, usable_w * (byte_count / total_bytes))
            if idx == len(top_langs) - 1:
                seg_w = max(2.0, (bar_x + bar_w) - cur_x)
            col = lang_color(lang_name) if lang_name != "Other" else "#64748B"
            segs_svg.append(
                f'<rect x="{cur_x:.1f}" y="{bar_y}" width="{seg_w:.1f}" height="{bar_h}" fill="{col}"/>'
            )
            cur_x += seg_w + gap

        lx = bar_x
        for lang_name, byte_count in top_langs:
            pct = (byte_count / total_bytes) * 100.0
            col = lang_color(lang_name) if lang_name != "Other" else "#64748B"
            label_text = f"{lang_name}  {pct:.1f}%"
            item_w = approx_text_width(label_text, 11.2, mono=False) + 34
            if lx + item_w > w - 20:
                break
            legend_svg.append(
                f'<circle cx="{lx + 4.5:.1f}" cy="174.5" r="4.2" fill="{col}"/>'
                f'<text x="{lx + 14:.1f}" y="178" font-family="{FONT_SANS}" font-size="11.2" '
                f'font-weight="600" fill="{t["text_sub"]}">{esc(lang_name)}'
                f'<tspan font-family="{FONT_MONO}" font-size="10.4" font-weight="400" '
                f'fill="{t["text_dim"]}">  {pct:.1f}%</tspan></text>'
            )
            lx += item_w
    else:
        segs_svg.append(
            f'<rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" fill="{t["bar_track"]}"/>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="Live GitHub Engineering Snapshot">
  <defs>
    <clipPath id="barClip">
      <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="5"/>
    </clipPath>
  </defs>
  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="16" fill="{t["card_bg"]}" stroke="{t["border"]}" stroke-width="1"/>
  {"".join(kpi_svg)}
  <line x1="32" y1="114" x2="{w - 32}" y2="114" stroke="{t["divider"]}" stroke-width="1"/>
  <text x="32" y="135" font-family="{FONT_MONO}" font-size="10" font-weight="600" letter-spacing="0.8" fill="{t["text_dim"]}">LANGUAGE COMPOSITION</text>
  <text x="{w - 32}" y="135" text-anchor="end" font-family="{FONT_MONO}" font-size="10" fill="{t["text_dim"]}">LIVE BYTE COUNT · {len(repos)} REPOS</text>
  <g clip-path="url(#barClip)">
    <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" fill="{t["bar_track"]}"/>
    {"".join(segs_svg)}
  </g>
  {"".join(legend_svg)}
</svg>
"""


def render_project_card_svg(
    repo: dict[str, Any],
    config: dict[str, Any],
    theme_name: str,
    is_featured: bool,
) -> str:
    t = THEMES[theme_name]
    w, h = 468, 224
    name = repo["name"]
    override = config.get("repo_overrides", {}).get(name, {})
    raw_desc = override.get("description") or repo.get("description") or "Explore source code and documentation on GitHub."
    category = override.get("category") or ""
    primary_lang = repo.get("language") or "Code"
    lcol = lang_color(repo.get("language"))
    topics = list(repo.get("topics") or [])[:4]
    stars = int(repo.get("stargazers_count", 0))
    forks = int(repo.get("forks_count", 0))
    updated = human_date(repo.get("pushed_at") or repo.get("updated_at"))

    display_name = name if len(name) <= 24 else name[:22] + "…"

    # Badge selection: FEATURED > NEW (created in last 30d) > ACTIVE (pushed in last 30d)
    if is_featured:
        badge_text = "FEATURED"
        b_fg, b_bg, b_bd = t["featured_text"], t["featured_bg"], t["featured_border"]
    elif is_recent(repo.get("created_at"), 30):
        badge_text = "NEW"
        b_fg, b_bg, b_bd = t["new_text"], t["new_bg"], t["new_border"]
    elif is_recent(repo.get("pushed_at"), 30):
        badge_text = "ACTIVE"
        b_fg, b_bg, b_bd = t["featured_text"], t["featured_bg"], t["featured_border"]
    else:
        badge_text = ""
        b_fg = b_bg = b_bd = ""

    badge_svg = ""
    if badge_text:
        bw = approx_text_width(badge_text, 9.2, mono=True) + 18
        bx = w - 24 - bw
        badge_svg = (
            f'<rect x="{bx:.1f}" y="22" width="{bw:.1f}" height="20" rx="10" '
            f'fill="{b_bg}" stroke="{b_bd}" stroke-width="1"/>'
            f'<text x="{bx + bw / 2:.1f}" y="35.3" text-anchor="middle" '
            f'font-family="{FONT_MONO}" font-size="9.2" font-weight="600" '
            f'letter-spacing="0.5" fill="{b_fg}">{badge_text}</text>'
        )

    # Category eyebrow (subtle)
    eyebrow_y = 58
    if category:
        eyebrow_svg = (
            f'<text x="24" y="{eyebrow_y}" font-family="{FONT_MONO}" font-size="9.8" '
            f'font-weight="600" letter-spacing="0.6" fill="{t["accent"]}">{esc(category.upper())}</text>'
        )
        desc_start_y = 80
        desc_max_lines = 3
    else:
        eyebrow_svg = ""
        desc_start_y = 70
        desc_max_lines = 3

    desc_lines = wrap_description(raw_desc, width=54, max_lines=desc_max_lines)
    desc_svg = []
    for i, line in enumerate(desc_lines):
        desc_svg.append(
            f'<text x="24" y="{desc_start_y + i * 19}" font-family="{FONT_SANS}" '
            f'font-size="12.6" fill="{t["text_muted"]}">{esc(line)}</text>'
        )

    # Topic pills
    pills_svg = []
    px = 24.0
    py = 142
    for topic in topics:
        label = topic.lower()
        pw = approx_text_width(label, 10.2, mono=True) + 18
        if px + pw > w - 24:
            break
        pills_svg.append(
            f'<rect x="{px:.1f}" y="{py}" width="{pw:.1f}" height="22" rx="11" '
            f'fill="{t["pill_bg"]}" stroke="{t["pill_border"]}" stroke-width="1"/>'
            f'<text x="{px + pw / 2:.1f}" y="{py + 14.3}" text-anchor="middle" '
            f'font-family="{FONT_MONO}" font-size="10.2" fill="{t["pill_text"]}">{esc(label)}</text>'
        )
        px += pw + 6

    # Footer metadata (guarded against colliding with right-aligned CTA)
    lang_w = approx_text_width(primary_lang, 11.4, mono=False)
    meta_x = 40 + lang_w + 18
    max_meta_w = (w - 106) - meta_x
    meta_candidates = []
    if stars > 0:
        meta_candidates.append(f"★ {stars}")
    if forks > 0:
        meta_candidates.append(f"⑂ {forks}")
    meta_candidates.append(f"Updated {updated}")
    meta_str = "·  " + "  ·  ".join(meta_candidates)
    if approx_text_width(meta_str, 10.2, mono=True) > max_meta_w:
        meta_str = f"·  {updated}"
        if approx_text_width(meta_str, 10.2, mono=True) > max_meta_w:
            meta_str = ""

    # Crisp minimalist code-folder icon (optically aligned with title)
    repo_icon = (
        f'<g transform="translate(24, 24)" fill="none" stroke="{t["accent"]}" '
        f'stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">'
        f'<path d="M1.5 3.5A1.5 1.5 0 0 1 3 2h3l1.5 2H13a1.5 1.5 0 0 1 1.5 1.5v6A1.5 1.5 0 0 1 13 13H3a1.5 1.5 0 0 1-1.5-1.5z"/>'
        f'</g>'
    )

    accent_bar_id = f"topBar_{slugify(name)}_{theme_name}"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(name)} — {esc(primary_lang)} repository">
  <defs>
    <clipPath id="{accent_bar_id}">
      <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="14"/>
    </clipPath>
    <linearGradient id="{accent_bar_id}_grad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{lcol}"/>
      <stop offset="100%" stop-color="{t["accent_2"]}"/>
    </linearGradient>
  </defs>

  <g clip-path="url(#{accent_bar_id})">
    <rect width="{w}" height="{h}" fill="{t["card_bg"]}"/>
    <rect x="0" y="0" width="{w}" height="3" fill="url(#{accent_bar_id}_grad)"/>

    <!-- Header -->
    {repo_icon}
    <text x="48" y="37" font-family="{FONT_SANS}" font-size="17.5" font-weight="700" letter-spacing="-0.3" fill="{t["text"]}">{esc(display_name)}</text>
    {badge_svg}

    <!-- Eyebrow & description -->
    {eyebrow_svg}
    {"".join(desc_svg)}

    <!-- Topic pills -->
    {"".join(pills_svg)}

    <!-- Footer -->
    <line x1="24" y1="178" x2="{w - 24}" y2="178" stroke="{t["divider"]}" stroke-width="1"/>
    <circle cx="29.5" cy="200.5" r="4.5" fill="{lcol}"/>
    <text x="40" y="204.2" font-family="{FONT_SANS}" font-size="11.4" font-weight="600" fill="{t["text_sub"]}">{esc(primary_lang)}</text>
    <text x="{meta_x:.1f}" y="204.2" font-family="{FONT_MONO}" font-size="10.2" fill="{t["text_dim"]}">{esc(meta_str)}</text>
    <text x="{w - 24}" y="204.2" text-anchor="end" font-family="{FONT_SANS}" font-size="11.2" font-weight="600" fill="{t["accent"]}">View repo &#8599;</text>
  </g>

  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="14" fill="none" stroke="{t["border"]}" stroke-width="1"/>
</svg>
"""


def render_footer_svg(config: dict[str, Any], theme_name: str, sync_label: str) -> str:
    t = THEMES[theme_name]
    w, h = 960, 68
    note = config.get("footer_note", "Auto-updated via GitHub Actions.")
    sync_text = f"SYNCED · {sync_label}"
    sync_w = approx_text_width(sync_text, 10.5, mono=True)
    dot_x = w - 32 - sync_w - 2
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="Auto-sync footer">
  <defs>
    <linearGradient id="fgrad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{t["accent_2"]}"/>
      <stop offset="50%" stop-color="{t["accent"]}"/>
      <stop offset="100%" stop-color="{t["emerald"]}"/>
    </linearGradient>
  </defs>
  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="14" fill="{t["card_bg_alt"]}" stroke="{t["border"]}" stroke-width="1"/>
  <rect x="28" y="0.5" width="904" height="2" fill="url(#fgrad)" opacity="0.65"/>
  <text x="32" y="39" font-family="{FONT_SANS}" font-size="12.2" fill="{t["text_muted"]}">{esc(note)}</text>
  <circle cx="{dot_x:.1f}" cy="34.5" r="3.5" fill="{t["emerald"]}"/>
  <text x="{w - 32}" y="39" text-anchor="end" font-family="{FONT_MONO}" font-size="10.5" font-weight="500" fill="{t["text_dim"]}">{esc(sync_text)}</text>
</svg>
"""


def picture_tag(dark_path: str, light_path: str, alt: str, width: str = "100%") -> str:
    return (
        f'<picture>'
        f'<source media="(prefers-color-scheme: dark)" srcset="{dark_path}" />'
        f'<source media="(prefers-color-scheme: light)" srcset="{light_path}" />'
        f'<img alt="{esc(alt)}" src="{dark_path}" width="{width}" />'
        f'</picture>'
    )


def build_contact_badges(config: dict[str, Any]) -> str:
    username = config["username"]
    contact = config.get("contact", {})
    badges: list[str] = []

    if contact.get("portfolio"):
        url = contact["portfolio"]
        badges.append(
            f'<a href="{url}"><img alt="Portfolio" '
            f'src="https://img.shields.io/badge/Portfolio-0F172A?style=for-the-badge&logo=vercel&logoColor=white" /></a>'
        )
    if contact.get("linkedin"):
        url = contact["linkedin"]
        badges.append(
            f'<a href="{url}"><img alt="LinkedIn" '
            f'src="https://img.shields.io/badge/LinkedIn-0A66C2?style=for-the-badge&logo=linkedin&logoColor=white" /></a>'
        )
    if contact.get("resume"):
        url = contact["resume"]
        badges.append(
            f'<a href="{url}"><img alt="Resume" '
            f'src="https://img.shields.io/badge/Resume-4F46E5?style=for-the-badge&logo=readthedocs&logoColor=white" /></a>'
        )
    if contact.get("email"):
        email = contact["email"]
        badges.append(
            f'<a href="mailto:{email}"><img alt="Email" '
            f'src="https://img.shields.io/badge/Email_Me-0284C7?style=for-the-badge&logo=gmail&logoColor=white" /></a>'
        )
    if contact.get("x"):
        url = contact["x"]
        badges.append(
            f'<a href="{url}"><img alt="X" '
            f'src="https://img.shields.io/badge/X-111827?style=for-the-badge&logo=x&logoColor=white" /></a>'
        )

    badges.append(
        f'<a href="https://github.com/{username}?tab=repositories"><img alt="All Repositories" '
        f'src="https://img.shields.io/badge/All_Repositories-1E293B?style=for-the-badge&logo=github&logoColor=white" /></a>'
    )
    badges.append(
        '<a href="#projects"><img alt="View Projects" '
        'src="https://img.shields.io/badge/Explore_Projects_%E2%86%93-10B981?style=for-the-badge&logoColor=white" /></a>'
    )
    return "\n  ".join(badges)


def build_tech_stack_section(config: dict[str, Any]) -> str:
    rows = []
    for entry in config.get("tech_stack", []):
        group = entry["group"]
        badge_md = []
        for item in entry.get("items", []):
            label_enc = urllib.parse.quote(item["label"], safe="")
            color = item.get("color", "1E293B").lstrip("#")
            logo = item.get("logo", "")
            logo_part = f"&logo={urllib.parse.quote(logo, safe='')}&logoColor=white" if logo else ""
            src = f"https://img.shields.io/badge/{label_enc}-{color}?style=flat-square{logo_part}"
            badge_md.append(f'<img alt="{esc(item["label"])}" src="{src}" />')
        rows.append(f"| **{group}** | {' '.join(badge_md)} |")
    return "\n".join(rows)


def build_readme(
    config: dict[str, Any],
    repos: list[dict[str, Any]],
    sync_label: str,
) -> str:
    featured_set = {r.lower() for r in config.get("featured_repos", [])}
    max_cards = int(config.get("max_project_cards", 12))
    card_repos = repos[:max_cards]

    # Build clickable 2-column visual card rows
    card_rows: list[str] = []
    for i in range(0, len(card_repos), 2):
        pair = card_repos[i : i + 2]
        cells = []
        for repo in pair:
            slug = slugify(repo["name"])
            pic = picture_tag(
                f"./assets/cards/{slug}-dark.svg",
                f"./assets/cards/{slug}-light.svg",
                f"{repo['name']} — {repo.get('description') or repo['name']}",
                width="49%",
            )
            cells.append(f'<a href="{repo["html_url"]}">{pic}</a>')
        separator = "\n  &nbsp;\n  " if len(cells) == 2 else ""
        card_rows.append(f'<p align="center">\n  {separator.join(cells)}\n</p>')

    cards_block = "\n".join(card_rows) if card_rows else "_New public repositories will appear here automatically._"

    # Full Repository Directory table (auto-updates with every new repo)
    dir_rows = []
    for repo in repos:
        override = config.get("repo_overrides", {}).get(repo["name"], {})
        raw_desc = (override.get("description") or repo.get("description") or "—").replace("\n", " ").replace("|", "\\|")
        if len(raw_desc) > 135:
            raw_desc = raw_desc[:132].rstrip() + "…"
        lang = repo.get("language") or "—"
        stars = int(repo.get("stargazers_count", 0))
        updated = human_date(repo.get("pushed_at") or repo.get("updated_at"))
        star_badge = f"★ {stars}" if stars > 0 else "—"
        tag = " `FEATURED`" if repo["name"].lower() in featured_set else (" `NEW`" if is_recent(repo.get("created_at"), 30) else "")
        dir_rows.append(
            f"| [**{repo['name']}**]({repo['html_url']}){tag} | `{lang}` | {raw_desc} | {star_badge} | {updated} |"
        )
    dir_table = "\n".join(dir_rows)

    # Wrap directory in collapsible section only when there are many repos
    directory_block = (
        f"| Repository | Stack | Summary | Stars | Updated |\n"
        f"| :--- | :---: | :--- | :---: | :---: |\n"
        f"{dir_table}"
    )
    if len(repos) > 6:
        directory_block = (
            f"<details open>\n<summary><b>Browse all {len(repos)} public repositories</b></summary>\n\n"
            f"{directory_block}\n\n</details>"
        )

    hero_pic = picture_tag("./assets/hero-dark.svg", "./assets/hero-light.svg", f"{config['display_name']} — Profile Banner")
    stats_pic = picture_tag("./assets/stats-dark.svg", "./assets/stats-light.svg", "Live Engineering Snapshot")
    footer_pic = picture_tag("./assets/footer-dark.svg", "./assets/footer-light.svg", "Auto-synced Footer")

    contact_badges = build_contact_badges(config)
    tech_rows = build_tech_stack_section(config)
    summary = config.get("summary", "")
    username = config["username"]

    email = config.get("contact", {}).get("email", "")
    contact_line = (
        f'Want to connect about AI/ML engineering, RAG evaluation, or internships? Reach out via <a href="mailto:{email}">email</a> or explore <a href="https://github.com/{username}?tab=repositories">all repositories</a>.'
        if email
        else f'Want to connect about AI/ML engineering, RAG evaluation, or internships? Explore <a href="https://github.com/{username}?tab=repositories">all repositories</a>.'
    )

    return f"""<!-- AUTO-GENERATED by scripts/update_profile.py — edit config.json to customize -->

<p align="center">
  {hero_pic}
</p>

<p align="center">
  {contact_badges}
</p>

<br />

> {summary}

<br />

### 📊 Engineering Snapshot

<p align="center">
  {stats_pic}
</p>

<br />

<a id="projects"></a>

### 🚀 Featured & Latest Projects

<sub>Automatically discovers every new public repository, ranks featured work first, and regenerates dark/light visual cards on a schedule. Click any card to inspect the code, architecture, and live docs.</sub>

<br />

{cards_block}

<br />

### 📂 Repository Index

{directory_block}

<br />

### 🛠 Technical Arsenal

| Domain | Technologies |
| :--- | :--- |
{tech_rows}

<br />

### 🎓 Affiliation & Community

- **IIT Jodhpur** — AI/ML Student
- **Google Cloud Innovator** · **Google Developer** · **Google Maps Platform Innovator**
- **NVIDIA Community Member**

<br />

<p align="center">
  {footer_pic}
</p>

<p align="center">
  <sub>{contact_line}</sub>
</p>
"""


def write_if_changed(path: Path, content: str) -> bool:
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Update GitHub profile README and SVG assets.")
    parser.add_argument("--use-gh-cli", action="store_true", help="Fetch GitHub API via local `gh api` CLI.")
    parser.add_argument("--sync-label", default="", help="Override sync date label (for reproducible runs).")
    args = parser.parse_args()

    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    username = config["username"]
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")

    print(f"Fetching public repositories for @{username}...")
    user_data, repos, lang_totals = fetch_repos_and_languages(
        username=username,
        config=config,
        token=token,
        use_gh_cli=args.use_gh_cli,
    )
    print(f"Found {len(repos)} project repos and {len(lang_totals)} languages for {user_data.get('name') or username}.")

    # Sync label stays stable per UTC day so scheduled runs only commit when something actually changes
    # (new repo, updated push date, new stars, description/topic change, or new day with repo activity).
    latest_push = max((r.get("pushed_at") or r.get("updated_at") or "" for r in repos), default="")
    sync_label = args.sync_label or (full_date(latest_push) if latest_push else dt.datetime.now(dt.timezone.utc).strftime("%b %d, %Y"))

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    CARDS_DIR.mkdir(parents=True, exist_ok=True)

    changed = 0
    for theme_name in ("dark", "light"):
        if write_if_changed(ASSETS_DIR / f"hero-{theme_name}.svg", render_hero_svg(config, theme_name, len(repos))):
            changed += 1
        if write_if_changed(ASSETS_DIR / f"stats-{theme_name}.svg", render_stats_svg(repos, lang_totals, theme_name)):
            changed += 1
        if write_if_changed(ASSETS_DIR / f"footer-{theme_name}.svg", render_footer_svg(config, theme_name, sync_label)):
            changed += 1

    featured_set = {r.lower() for r in config.get("featured_repos", [])}
    max_cards = int(config.get("max_project_cards", 12))
    active_card_files: set[str] = set()
    for repo in repos[:max_cards]:
        slug = slugify(repo["name"])
        is_feat = repo["name"].lower() in featured_set
        for theme_name in ("dark", "light"):
            fname = f"{slug}-{theme_name}.svg"
            active_card_files.add(fname)
            if write_if_changed(CARDS_DIR / fname, render_project_card_svg(repo, config, theme_name, is_feat)):
                changed += 1

    # Remove stale card SVGs for deleted, archived, renamed, or excluded repos
    for existing in CARDS_DIR.glob("*.svg"):
        if existing.name not in active_card_files:
            existing.unlink()
            print(f"Removed stale card: {existing.name}")
            changed += 1

    readme_content = build_readme(config, repos, sync_label)
    if write_if_changed(README_PATH, readme_content):
        changed += 1

    print(f"Done. Updated {changed} file(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
