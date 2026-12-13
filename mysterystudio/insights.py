"""Growth feedback loop: learn from our own results + top-performing Shorts in the same niche.

Writes state/insights_<channel>.json (patterns only - never copies anyone's content) and exposes hint()
which scriptgen/serial append to their prompts. Costs ~300-400 YouTube quota units per run."""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from pathlib import Path

from .config import ROOT, log

DEFAULT_QUERIES = {
    "unsolved": ["unsolved mystery case shorts", "true crime cold case explained", "mysterious disappearance"],
    "psychological": ["scary stick figure story", "horror story animated shorts", "creepy story part 1"],
    "investigations": ["true crime shorts", "investigation documentary shorts"],
}
SYSTEM = """You are a YouTube Shorts growth analyst. You get (a) the performance of OUR recent videos and
(b) top-performing recent Shorts in the same niche. Find transferable PATTERNS only: hook styles, title
formulas, topics/themes getting traction, ideal length, pacing, what underperforms. Never suggest copying
any video, title, script or creator; never suggest misleading clickbait, graphic gore, or unverified
accusations against real people (advertiser-friendly only). Return JSON:
{"working":[...max 6 short bullets...],"title_formulas":[...max 5 patterns with a generic example...],
"themes_to_try":[...max 6...],"avoid":[...max 5...],"ideal_length_seconds":[min,max],
"our_learnings":[...max 4 bullets about our own results, or [] if too little data...]}"""


def _path(channel: str) -> Path:
    return ROOT / "state" / f"insights_{channel}.json"


def _secs(iso: str) -> int:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    h, mi, s = (int(x or 0) for x in m.groups()) if m else (0, 0, 0)
    return h * 3600 + mi * 60 + s


def _stats(yt, ids: list[str]) -> list[dict]:
    out = []
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])).execute()
        for v in r.get("items", []):
            st = v.get("statistics", {})
            age = max(1.0, (time.time() - dt.datetime.fromisoformat(
                v["snippet"]["publishedAt"].replace("Z", "+00:00")).timestamp()) / 86400)
            views = int(st.get("viewCount", 0))
            out.append({"id": v["id"], "title": v["snippet"]["title"], "channel": v["snippet"].get("channelTitle", ""),
                        "views": views, "likes": int(st.get("likeCount", 0)), "comments": int(st.get("commentCount", 0)),
                        "secs": _secs(v["contentDetails"]["duration"]), "views_per_day": round(views / age, 1),
                        "age_days": round(age, 1)})
    return out


def run(cfg, llm, channel: str) -> dict:
    from .publish_youtube import service
    from .state import State
    ch = cfg["channels"][channel]
    yt = service(ch["secret_prefix"])
    st = State(channel)
    mine = [p["ids"]["youtube"] for p in st.data["published"] if p.get("ids", {}).get("youtube")][-40:]
    own = sorted(_stats(yt, mine), key=lambda x: -x["views_per_day"]) if mine else []

    queries = (ch.get("insights") or {}).get("queries") or DEFAULT_QUERIES.get(ch.get("identity"), ["shorts"])
    after = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids: list[str] = []
    for q in queries[:3]:
        r = yt.search().list(part="id", q=q, type="video", videoDuration="short", order="viewCount",
                             publishedAfter=after, maxResults=15, relevanceLanguage="en", safeSearch="moderate").execute()
        ids += [i["id"]["videoId"] for i in r.get("items", [])]
    mine_set = set(mine)
    comp = [c for c in _stats(yt, list(dict.fromkeys(ids))) if c["id"] not in mine_set and c["secs"] <= 90]
    comp = sorted(comp, key=lambda x: -x["views_per_day"])[:25]
    brief = lambda L: [{k: v[k] for k in ("title", "views", "views_per_day", "likes", "comments", "secs", "age_days")} for v in L]
    res = llm.json(f"NICHE: {ch.get('label')} / {ch.get('serial', {}).get('genre', ch.get('identity'))}\n\n"
                   f"OUR VIDEOS (best first):\n{json.dumps(brief(own[:20]))}\n\n"
                   f"TOP NICHE SHORTS LAST 45 DAYS:\n{json.dumps(brief(comp))}", system=SYSTEM, temperature=0.4)
    res["updated"] = dt.date.today().isoformat()
    res["own_top"] = brief(own[:5])
    res["niche_top"] = brief(comp[:8])
    res["own_total_views"] = sum(v["views"] for v in own)
    _path(channel).write_text(json.dumps(res, indent=1, ensure_ascii=False))
    log.info("Insights %s: %d own videos, %d niche videos analysed", channel, len(own), len(comp))
    return res


def hint(channel: str) -> str:
    """Prompt addendum from the latest insights ('' when none yet)."""
    try:
        d = json.loads(_path(channel).read_text())
    except Exception:
        return ""
    parts = []
    if d.get("working"): parts.append("What is working in this niche right now: " + "; ".join(d["working"][:6]))
    if d.get("themes_to_try"): parts.append("Themes gaining traction: " + "; ".join(d["themes_to_try"][:6]))
    if d.get("title_formulas"): parts.append("Title patterns that perform: " + "; ".join(d["title_formulas"][:4]))
    if d.get("our_learnings"): parts.append("Our own results show: " + "; ".join(d["our_learnings"][:4]))
    if d.get("avoid"): parts.append("Avoid: " + "; ".join(d["avoid"][:4]))
    if not parts:
        return ""
    return ("\n\nGROWTH INSIGHTS (use as inspiration for style and angle only; never copy any specific video, and stay "
            "advertiser-friendly and original):\n" + "\n".join(parts))
