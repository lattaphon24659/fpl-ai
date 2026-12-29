"""โปรแกรมบอลถ้วย/ยุโรป (ESPN, API ไม่เป็นทางการ) และหัวข้อข่าว (Google News RSS)"""
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests

CUPS = {"uefa.champions": "UCL", "uefa.europa": "UEL", "uefa.europa.conf": "UECL",
        "eng.fa": "FA Cup", "eng.league_cup": "League Cup"}
ALIAS = {"mancity": "manchestercity", "manutd": "manchesterunited", "spurs": "tottenhamhotspur",
         "nottmforest": "nottinghamforest", "newcastle": "newcastleunited", "leeds": "leedsunited",
         "brighton": "brightonhovealbion", "coventry": "coventrycity", "hull": "hullcity",
         "ipswich": "ipswichtown", "bournemouth": "afcbournemouth", "wolves": "wolverhamptonwanderers",
         "westham": "westhamunited"}
UA = {"User-Agent": "Mozilla/5.0"}


def key(name):
    k = re.sub(r"[^a-z]", "", name.lower())
    return ALIAS.get(k, k)


def cup_games(teams):
    """คืน ({team_id: [(เวลา, รายการ)]}, [รายการที่ดึงไม่ได้])"""
    ids = {key(t["name"]): i for i, t in teams.items()}
    now = datetime.now(timezone.utc)
    window = f"{now - timedelta(days=7):%Y%m%d}-{now + timedelta(days=45):%Y%m%d}"
    games, failed = {i: [] for i in teams}, []
    for slug, label in CUPS.items():
        try:
            r = requests.get(f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard",
                             params={"dates": window, "limit": 300}, headers=UA, timeout=20)
            r.raise_for_status()
            for e in r.json().get("events", []):
                when = datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
                for c in e["competitions"][0]["competitors"]:
                    tid = ids.get(key(c["team"]["displayName"]))
                    if tid:
                        games[tid].append((when, label))
        except Exception:
            failed.append(label)
    return games, failed


def congestion(team, gw, fixtures, games):
    """นัดถ้วย/ยุโรปที่ห่างจากนัดลีกของ GW นี้ไม่เกิน 4 วัน"""
    found = set()
    for f in fixtures:
        if f["event"] != gw or team not in (f["team_h"], f["team_a"]) or not f.get("kickoff_time"):
            continue
        kick = datetime.fromisoformat(f["kickoff_time"].replace("Z", "+00:00"))
        for when, label in games.get(team, []):
            days = (when - kick).total_seconds() / 86400
            if abs(days) <= 4:
                found.add(f"{label} {'ก่อน' if days < 0 else 'หลัง'} {abs(days):.0f} วัน")
    return sorted(found)


def rotation_factor(player, team_games, busy):
    """ค่าประมาณที่ตั้งเอง: ตัวที่ไม่ได้เป็นตัวจริงประจำเสี่ยงโดนพักมากกว่า"""
    if not busy or player["element_type"] == 1:
        return 1.0
    nailed = player.get("starts", 0) / max(1, team_games) >= 0.8
    return 0.93 if nailed else 0.85


def headlines(name, team, limit=3):
    try:
        r = requests.get("https://news.google.com/rss/search",
                         params={"q": f'"{name}" {team} when:7d', "hl": "en-GB", "gl": "GB", "ceid": "GB:en"},
                         headers=UA, timeout=15)
        r.raise_for_status()
        items = ET.fromstring(r.content).findall("./channel/item")[:limit]
        return [(i.findtext("title"), i.findtext("link"), (i.findtext("pubDate") or "")[:16]) for i in items]
    except Exception:
        return None
