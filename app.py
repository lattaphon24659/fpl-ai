import contextlib
import html
import io
import itertools
import math
import re
import time

import pandas as pd
import streamlit as st

import fpl_ai_v5 as fpl
import fpl_learn_v4 as learn
import leagues
import match
import news

st.set_page_config(page_title="FPL AI", page_icon="⚽", layout="wide")
st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=Kanit:wght@400;600;700&display=swap');
h1,h2,h3,p,label,button{font-family:'Kanit',sans-serif!important}
h1{color:#fff;background:#37003c;padding:14px 20px;border-radius:14px;border-bottom:5px solid #00ff85}
</style>""", unsafe_allow_html=True)

NAMES = {"": "ไม่ใช้การ์ด", "tc": "Triple Captain", "bb": "Bench Boost", "fh": "Free Hit", "wc": "Wildcard"}
MAIN = fpl.main


@st.cache_resource(ttl=1800, show_spinner="กำลังดึงข้อมูลและเรียนรู้ (อาจใช้หลายนาที)...")
def engine():
    """เรียกตัววิเคราะห์เดิม แล้วเก็บฟังก์ชันทายแต้มที่เรียนรู้แล้วไว้ใช้กับหน้าเว็บ"""
    box, download, report, weekly = {}, learn.download, learn.report, learn.weekly_best
    learn.download = lambda boot: box.setdefault("hist", download(boot))
    learn.report = learn.weekly_best = lambda *a: None
    fpl.main = lambda: box.update(predict=fpl.predict, weekly=dict(learn.WEEKLY))
    log = io.StringIO()
    try:
        with contextlib.redirect_stdout(log):
            learn.main()
    finally:
        learn.download, learn.report, learn.weekly_best, fpl.main = download, report, weekly, MAIN
    return (fpl.get("bootstrap-static/"), fpl.get("fixtures/"), box["predict"], log.getvalue(),
            box["weekly"], time.time())


@st.cache_data(ttl=1800, show_spinner="กำลังดึงโปรแกรมบอลถ้วยและยุโรป...")
def cups(names):
    return news.cup_games({i: {"name": n} for i, n in names})


@st.cache_data(ttl=1800, show_spinner=False)
def player_news(name, team):
    return news.headlines(name, team)


def games(pid, g):
    p, r = info[pid], []
    for f in fixtures:
        if f["event"] == g and p["team"] in (f["team_h"], f["team_a"]):
            home = f["team_h"] == p["team"]
            opp = teams.get(f["team_a" if home else "team_h"], {}).get("short_name", "?")
            r.append(f'{opp} {"(H)" if home else "(A)"}')
    return " + ".join(r) or "ไม่มีแข่ง"


def card(i, g, mark="", actual=None):
    p = info[i]
    code, team = p.get("code", 0), teams.get(p["team"], {}).get("code", 0)
    shirt = f"https://fantasy.premierleague.com/dist/img/shirts/standard/shirt_{team}{'_1' if p['element_type'] == 1 else ''}-110.png"
    photo = f"https://resources.premierleague.com/premierleague25/photos/players/110x140/{code}.png"
    badge = f"https://resources.premierleague.com/premierleague/badges/70/t{team}.png"
    tag = f"<b class='m'>{mark}</b>" if mark else ""
    return (f"<div class='c'>{tag}<img class='p' src='{photo}' onerror=\"this.onerror=null;this.src='{shirt}'\">"
            f"<img class='b' src='{badge}'><div class='n'>{html.escape(p['web_name'])}</div>"
            f"<div class='s'>{f'{actual[i]} แต้มจริง' if actual else f'{xp[i][g]:.1f} · {games(i, g)}'}</div></div>")


def pitch(start, g, cap=None, bench=(), triple=False, actual=None):
    rows = "".join("<div class='r'>" + "".join(
        card(i, g, ("3×" if triple else "C") if i == cap else "", actual)
        for i in start if info[i]["element_type"] == n) + "</div>" for n in (1, 2, 3, 4))
    if bench:
        rows += "<div class='r bench'>" + "".join(card(i, g) for i in bench) + "</div>"
    st.iframe("""<style>body{margin:0;font-family:Kanit,sans-serif}
.f{background:repeating-linear-gradient(#138a4a 0 70px,#117d43 70px 140px);border-radius:16px;padding:10px 2px}
.r{display:flex;justify-content:space-evenly;margin:8px 0}.bench{background:#0006;border-radius:10px;padding:6px 0}
.c{position:relative;width:19%;max-width:105px;text-align:center}.p{height:80px;max-width:100%;object-fit:contain}
.b{position:absolute;right:2px;top:52px;width:24px}.m{position:absolute;left:4px;top:0;background:#00ff85;color:#37003c;border-radius:20px;padding:1px 7px}
.n{background:#37003c;color:#fff;font-size:12px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.s{background:#fff;color:#37003c;font-size:11px}</style><div class='f'>""" + rows + "</div>",
                    height=720 if bench else 590)


st.title("⚽ FPL AI ผู้ช่วยจัดทีม")
a, b = st.columns([2, 3])
st.session_state.setdefault("team_raw", st.query_params.get("team", ""))
raw = a.text_input("รหัสทีม FPL (หรือวางลิงก์หน้าคะแนน)", key="team_raw", placeholder="1234567")
found = re.search(r"entry/(\d+)", raw) or re.fullmatch(r"\s*(\d+)\s*", raw)
team_id = int(found.group(1)) if found else 0
page = st.radio("หน้า", ["วิเคราะห์ทีม", "ลีกของฉัน"], horizontal=True, key="page", label_visibility="collapsed")
doubt = b.text_input("ข่าวตัวจริง (ไม่บังคับ)", placeholder="Haaland=0.5,Saka=0")
hits = st.checkbox("ยอมย้ายเกินโควตา (หัก 4 แต้ม)")
rotate = st.checkbox("ลดแต้มคาดเมื่อมีบอลถ้วย/ยุโรปใกล้กัน", value=True)
if st.button("วิเคราะห์ทีม", type="primary"):
    st.session_state.go = True
if st.button("ดึงข้อมูลใหม่ตอนนี้"):
    st.cache_resource.clear()
    st.cache_data.clear()
if not team_id:
    st.info("ใส่รหัสทีมก่อน")
    st.stop()
st.query_params["team"] = str(team_id)
try:
    me = leagues.get(f"entry/{team_id}/")
    st.success(f"{me['name']} · {me['player_first_name']} {me['player_last_name']} (รหัส {team_id})")
    if page == "ลีกของฉัน":
        leagues.show(team_id)
        st.stop()
except Exception as e:
    st.error(f"ดึงข้อมูลทีมหรือลีกไม่สำเร็จ ตรวจรหัสทีมแล้วลองใหม่: {e}")
    st.stop()
if not st.session_state.get("go"):
    st.info("กด วิเคราะห์ทีม")
    st.stop()

try:
    boot, fixtures, predict, log, history, fetched = engine()
    info = {p["id"]: p for p in boot["elements"]}
    teams = {t["id"]: t for t in boot.get("teams", [])}
    nxt = next(e for e in boot["events"] if e["is_next"])
    gws = list(range(nxt["id"], min(39, nxt["id"] + 5)))
    lower = {p["web_name"].lower(): p["id"] for p in boot["elements"]}
    doubts = {}
    for item in filter(None, doubt.split(",")):
        name, _, val = item.partition("=")
        if name.strip().lower() in lower:
            doubts[lower[name.strip().lower()]] = float(val or 0)
        else:
            st.warning(f"ไม่พบชื่อ {name}")
    xp = predict(boot, fixtures, gws, doubts)
    cup, failed = cups(tuple((i, t.get("name", "")) for i, t in teams.items()))
    if rotate:
        done = {}
        for f in fixtures:
            if f["finished"]:
                for t in (f["team_h"], f["team_a"]):
                    done[t] = done.get(t, 0) + 1
        for i, p in info.items():
            for x in gws:
                busy = news.congestion(p["team"], x, fixtures, cup)
                xp[i][x] *= news.rotation_factor(p, done.get(p["team"], 0), busy)
    used, ft = fpl.account(int(team_id))
    current, bank = fpl.load_team(int(team_id), boot["events"])
    sell = fpl.sell_prices(int(team_id), current, info, used)
    budget = bank + sum(sell.values())
    players = [{**p, "now_cost": sell.get(p["id"], p["now_cost"])} for p in boot["elements"]]
    fpl.ALLOW_HITS = hits
    base = fpl.solve(players, xp, gws, budget, set(current), ft, free=False)
except Exception as e:
    st.error(f"ดึงหรือวิเคราะห์ข้อมูลไม่สำเร็จ ตรวจเลขทีมแล้วลองใหม่: {e}")
    st.stop()
except SystemExit as e:
    st.error(str(e))
    st.stop()

chips = fpl.remaining(used, gws[0])
sold = [i for i in current if i not in base["squad"]]
bought = [i for i in base["squad"] if i not in current]
penalty = 4 * max(0, len(bought) - ft)
memo = {}


def plan_for(g, chip):
    if chip not in ("fh", "wc"):
        return base
    if (g, chip) not in memo:
        weeks = [g] if chip == "fh" else [x for x in gws if x >= g]
        memo[g, chip] = fpl.solve(players, xp, weeks, budget)
    return memo[g, chip]


def score(g, chip, plan):
    total = fpl.week_points(plan, xp, g)
    if chip == "tc":
        total += xp[plan["cap"][g]][g]
    if chip == "bb":
        total += sum(xp[i][g] for i in plan["squad"] if i not in plan["start"][g])
    return total


end = pd.Timestamp(nxt["deadline_time"]).tz_convert("Asia/Bangkok")
st.caption(f"เดดไลน์ GW{gws[0]}: {end:%d/%m %H:%M} น. · ย้ายฟรี {ft} · การ์ดเหลือ: {', '.join(NAMES[c] for c in chips) or 'ไม่มี'}")
st.caption(f"ข้อมูล FPL ดึงเมื่อ {pd.Timestamp(fetched, unit='s', tz='Asia/Bangkok'):%d/%m %H:%M} น.")


@st.fragment(run_every="5m")
def auto_refresh():
    """เปิดแอปค้างไว้: เมื่อข้อมูลครบ 30 นาที จะโหลดทั้งหน้าใหม่"""
    if time.time() - fetched > 1800:
        st.rerun()


auto_refresh()
mine, cards, world, upcoming, growth, wire, odds = st.tabs(["ทีมของฉัน", "การ์ด", "ทีมแต้มสูงสุด", "นัดถัดไป", "การเรียนรู้", "ข่าวและโปรแกรมถี่", "โอกาสชนะ"])

with mine:
    g = st.selectbox("สัปดาห์", gws, format_func=lambda x: f"GW{x}")
    chip = st.radio("ลองใช้การ์ด", [""] + chips, format_func=NAMES.get, horizontal=True)
    plan = plan_for(g, chip)
    st.metric("แต้มคาด", f"{score(g, chip, plan):.1f}",
              f"{score(g, chip, plan) - score(g, '', base):+.1f} จากไม่ใช้การ์ด")
    pitch(plan["start"][g], g, plan["cap"][g], [i for i in plan["squad"] if i not in plan["start"][g]], chip == "tc")
    st.subheader(f"ตัวเข้าออก (ย้ายก่อน GW{gws[0]})")
    if penalty:
        st.warning(f"แผนนี้โดนหัก {penalty} แต้ม")
    if not bought:
        st.info("แนะนำเก็บสิทธิ์ย้าย ยังไม่มีตัวที่คุ้มพอ")
    for label, group in (("ขายออก", sold), ("ซื้อเข้า", bought)):
        for i in group:
            p = info[i]
            st.markdown(f"**{label}: {p['web_name']}** · คาด {len(gws)} สัปดาห์ {sum(xp[i].values()):.1f} แต้ม · "
                        f"ฟอร์ม {p['form']} · ลงแล้ว {p['minutes']} นาที · นัดหน้า {games(i, gws[0])} {p.get('news', '')}")
    if chip in ("fh", "wc"):
        st.caption("Free Hit / Wildcard จัดทีมใหม่ทั้ง 15 คนตามภาพ ไม่ใช้รายการย้ายด้านบน")

with cards:
    weeks = [w for w in gws if (w <= 19) == (gws[0] <= 19)][:2]
    rows = []
    for n in range(min(len(chips), len(weeks)) + 1):
        for combo in itertools.permutations(chips, n):
            for slots in itertools.combinations(weeks, n):
                use = dict(zip(slots, combo))
                total = sum(score(w, use.get(w, ""), plan_for(w, use.get(w, ""))) for w in weeks)
                rows.append((" , ".join(f"GW{w}: {NAMES[c]}" for w, c in sorted(use.items())) or NAMES[""],
                             total - (0 if use.get(weeks[0]) == "wc" else penalty)))
    table = pd.DataFrame(rows, columns=["แผน", "แต้มคาด"]).sort_values("แต้มคาด", ascending=False)
    st.write(f"ทุกแผนที่เป็นไปได้ใน {', '.join(f'GW{w}' for w in weeks)}")
    st.dataframe(table.round(1), hide_index=True)
    st.caption("Wildcard มีผลต่อสัปดาห์หลังจากนั้นด้วย ซึ่งตารางนี้นับเฉพาะสัปดาห์ที่แสดง")

with world:
    w = st.selectbox("สัปดาห์ ", gws, format_func=lambda x: f"GW{x}")
    best = learn.best_xi(info, {i: v[w] for i, v in xp.items()})
    top = max(best, key=lambda i: xp[i][w])
    st.metric("แต้มคาดรวมกัปตัน", f"{sum(xp[i][w] for i in best) + xp[top][w]:.1f}")
    pitch(best, w, top)
    st.caption("11 ตัวที่คาดว่าทำแต้มสูงสุด ไม่จำกัดงบ ไม่เกิน 3 คนต่อทีม ตัวเลขเป็นค่าเฉลี่ยที่คาด ไม่ใช่เพดานแต้ม")
    st.subheader("ทีมยอดเยี่ยมจริงของสัปดาห์ที่ผ่านมา")
    done = [e["id"] for e in boot["events"] if e["finished"]]
    if done:
        past = st.selectbox("สัปดาห์ที่จบแล้ว", done[::-1], format_func=lambda x: f"GW{x}")
        try:
            dream = {r["element"]: r["points"] for r in leagues.get(f"dream-team/{past}/")["team"]}
            line = f"ทีมยอดเยี่ยมจริง {sum(dream.values())} แต้ม (ไม่นับกัปตัน)"
            if past in history:
                pred = history[past]
                mine_xi = learn.best_xi(info, {i: v["ปรับเอง"] for i, v in pred.items()})
                line += f" · ทีมที่โมเดลทายไว้ได้จริง {sum(pred[i]['จริง'] for i in mine_xi):.0f} แต้ม"
            st.write(line)
            pitch(list(dream), past, actual=dream)
        except Exception as e:
            st.warning(f"ดึงทีมยอดเยี่ยมไม่สำเร็จ: {e}")

with upcoming:
    st.write("นักเตะในทีมตอนนี้")
    st.dataframe(pd.DataFrame([{
        "ชื่อ": info[i]["web_name"],
        **{f"GW{x}": f"{games(i, x)} · {xp[i][x]:.1f}" for x in gws[:3]},
        "โอกาสลง %": info[i]["chance_of_playing_next_round"] if info[i]["chance_of_playing_next_round"] is not None
        else (100 if info[i]["status"] == "a" else 0),
        "ข่าว": info[i].get("news", ""),
    } for i in sorted(current, key=lambda i: -xp[i][gws[0]])]), hide_index=True)
    with st.expander("ผลทดสอบความแม่นย้อนหลัง"):
        st.code(log, language=None)

with growth:
    st.write("ความคลาดเคลื่อนรายสัปดาห์ (ยิ่งต่ำยิ่งดี) เทียบกับการใช้ค่าเฉลี่ยธรรมดา")
    st.line_chart(pd.DataFrame(
        [{"GW": w, **{name: sum(abs(p[key] - p["จริง"]) for p in pred.values()) / len(pred)
                      for name, key in (("โมเดลปรับเอง", "ปรับเอง"), ("ค่าเฉลี่ย", "ค่าเฉลี่ย"))}}
         for w, pred in sorted(history.items())]).set_index("GW"))
    st.caption("ระบบเรียนใหม่จากผลล่าสุดเมื่อข้อมูลในแอปหมดอายุ (30 นาที) แล้วมีการกดใช้")

with wire:
    if failed:
        st.warning(f"ดึงโปรแกรมไม่ได้: {', '.join(failed)} การคำนวณจึงไม่ได้รวมรายการเหล่านี้")
    for i in sorted(current, key=lambda i: -xp[i][gws[0]]):
        p = info[i]
        busy = [f"GW{x}: {', '.join(c)}" for x in gws[:3] if (c := news.congestion(p["team"], x, fixtures, cup))]
        with st.expander(f"{p['web_name']}{' ⚠️ โปรแกรมถี่' if busy else ''}{' 🚑' if p.get('news') else ''}"):
            st.write(" | ".join(busy) or "ไม่พบนัดถ้วย/ยุโรปใกล้นัดลีก")
            if p.get("news"):
                st.write(f"FPL: {p['news']}")
            found = player_news(f"{p.get('first_name', '')} {p.get('second_name', p['web_name'])}".strip(),
                                teams.get(p["team"], {}).get("name", ""))
            if found is None:
                st.caption("ดึงข่าวไม่ได้")
            for title, link, date in found or []:
                st.markdown(f"- [{title.replace('[', '(').replace(']', ')')}]({link}) · {date}")
    st.caption("หัวข้อข่าวไม่ถูกนำไปคิดแต้มอัตโนมัติ ถ้าข่าวบอกว่าใครอาจไม่ลง ให้ใส่ในช่องข่าวตัวจริงด้านบน")

with odds:
    gw = st.selectbox("สัปดาห์   ", gws, format_func=lambda x: f"GW{x}")
    rating = learn.team_ratings(fixtures, gws[0])
    results = sorted((f for f in fixtures if f["finished"] and f["event"]), key=lambda f: f.get("kickoff_time") or "")

    def form(t):
        marks = []
        for f in results:
            if t in (f["team_h"], f["team_a"]):
                diff = (f["team_h_score"] - f["team_a_score"]) * (1 if f["team_h"] == t else -1)
                marks.append("🟢" if diff > 0 else "🔴" if diff < 0 else "⚪")
        return "".join(marks[-5:])

    sides = []
    for f in (f for f in fixtures if f["event"] == gw):
        h, a = f["team_h"], f["team_a"]
        w, d, l, lh, la = match.probabilities(rating, h, a)
        for t, opp, win, against, place in ((h, a, w, la, "เหย้า"), (a, h, l, lh, "เยือน")):
            sides.append({"ทีม": teams.get(t, {}).get("name", t), "เจอ": teams.get(opp, {}).get("name", opp),
                          "สนาม": place, "ชนะ %": round(win * 100), "เสมอ %": round(d * 100),
                          "คลีนชีต %": round(math.exp(-against) * 100), "ฟอร์มเรา": form(t), "ฟอร์มคู่แข่ง": form(opp),
                          "_id": t})
    if not sides:
        st.info("สัปดาห์นี้ยังไม่มีนัด")
    else:
        sides.sort(key=lambda r: -r["ชนะ %"])
        st.dataframe(pd.DataFrame(sides).drop(columns="_id"), hide_index=True)
        st.subheader("ตัวน่าเลือก")
        win = {}
        for r in sides:
            win[r["_id"]] = max(r["ชนะ %"], win.get(r["_id"], 0))
        for pos, label in ((1, "ผู้รักษาประตู"), (2, "กองหลัง"), (3, "กองกลาง"), (4, "กองหน้า")):
            top = sorted((i for i, p in info.items() if p["element_type"] == pos and p["team"] in win),
                         key=lambda i: -xp[i][gw])[:5]
            st.markdown(f"**{label}**")
            st.dataframe(pd.DataFrame([{
                "ชื่อ": info[i]["web_name"], "แต้มคาด": round(xp[i][gw], 1), "ทีมชนะ %": win[info[i]["team"]],
                "นัด": games(i, gw), "ราคา": info[i]["now_cost"] / 10, "มีในทีมแล้ว": "✅" if i in current else "",
            } for i in top]), hide_index=True)
    st.caption("เปอร์เซ็นต์ประมาณจากสกอร์ฤดูกาลนี้ ไม่ได้รวมตัวเจ็บหรือการพักตัว อันดับตัวน่าเลือกเรียงตามแต้มคาด")
