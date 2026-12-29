"""FPL AI v1: ดึงข้อมูล -> ทายแต้ม -> จัดทีม -> ประเมินการ์ด
ติดตั้ง:  pip install requests "pulp<3"
ใช้งาน:  python fpl_ai.py                       (จัดทีมใหม่ งบ 100m)
         python fpl_ai.py --team-id 123456  (ดึงการ์ดที่เหลือและย้ายฟรีให้เอง)
"""
import argparse
import itertools
import math
from datetime import datetime, timedelta, timezone
import requests
import pulp

API = "https://fantasy.premierleague.com/api/"
FDR = {1: 1.25, 2: 1.15, 3: 1.0, 4: 0.88, 5: 0.75}   # ตัวคูณตามความยากของคู่แข่ง
PRIOR = {1: 3.0, 2: 3.0, 3: 3.2, 4: 3.2}             # แต้ม/90 นาที ตั้งต้นตามตำแหน่ง
DECAY, BENCH = 0.85, 0.1
ALLOW_HITS = False   # เปิดด้วย --hits
ROLL = 1.5   # ต้องได้เพิ่มเกินค่านี้ต่อการย้าย 1 ครั้ง จึงคุ้มกว่าเก็บโควตา


def get(path):
    r = requests.get(API + path, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    return r.json()


def num(p, key):
    return float(p.get(key) or 0)


def predict(boot, fixtures, gws, doubts=None):
    """แต้มคาดหวังแยกองค์ประกอบ: นาที, xG/xA, คลีนชีต, เซฟ, เกมรับ, โบนัส, ใบเหลือง"""
    doubts = doubts or {}
    played = {}
    for f in fixtures:
        if f["finished"]:
            for t in (f["team_h"], f["team_a"]):
                played[t] = played.get(t, 0) + 1
    # พลังเกมรุก/รับของทีมจาก xG และ xGC ต่อนัด (ไม่ใช้แค่สีความยาก)
    txg, gc, gcn = {}, {}, {}
    for p in boot["elements"]:
        t = p["team"]
        txg[t] = txg.get(t, 0) + num(p, "expected_goals")
        if p["element_type"] == 1:
            gc[t] = gc.get(t, 0) + num(p, "expected_goals_conceded_per_90") * p["minutes"]
            gcn[t] = gcn.get(t, 0) + p["minutes"]
    teams = {p["team"] for p in boot["elements"]}
    att = {t: (txg[t] / max(1, played.get(t, 0))) or 1.35 for t in teams}
    dfn = {t: (gc.get(t, 0) / gcn[t] if gcn.get(t) else 0) or 1.35 for t in teams}
    avg_att, avg_def = sum(att.values()) / len(att), sum(dfn.values()) / len(dfn)
    xp = {}
    for p in boot["elements"]:
        pos, t = p["element_type"], p["team"]
        games, n90 = max(1, played.get(t, 0)), p["minutes"] / 90
        mins = min(90, p["minutes"] / games)
        p60 = min(1.0, p.get("starts", p["minutes"] / 90) / games)
        play = min(1.0, max(p60, mins / 60))
        shrink = lambda v, prior: (v * n90 + prior * 5) / (n90 + 5)
        xg = shrink(num(p, "expected_goals_per_90"), {1: 0, 2: .04, 3: .12, 4: .3}[pos])
        xa = shrink(num(p, "expected_assists_per_90"), {1: 0, 2: .06, 3: .12, 4: .1}[pos])
        attack = xg * {1: 6, 2: 6, 3: 5, 4: 4}[pos] + xa * 3
        if p.get("penalties_order") == 1:
            attack *= 1.05                    # น้ำหนักเพิ่มเล็กน้อยสำหรับคนยิงจุดโทษ
        if p.get("corners_and_indirect_freekicks_order") == 1 or p.get("direct_freekicks_order") == 1:
            attack *= 1.03
        thr = {2: 10, 3: 12, 4: 12}.get(pos)
        lam = num(p, "defensive_contribution_per_90")
        defcon = 0
        if thr and lam:                       # โอกาสทำเกมรับถึงเกณฑ์ (Poisson)
            defcon = 2 * (1 - sum(math.exp(-lam) * lam**k / math.factorial(k) for k in range(thr)))
        extra = (p.get("bonus", 0) - p.get("yellow_cards", 0)) / max(n90, 5)
        chance = p["chance_of_playing_next_round"]
        if chance is None:
            chance = 100 if p["status"] == "a" else 0
        xp[p["id"]] = {}
        for i, gw in enumerate(gws):
            avail = chance / 100
            if i > 0 and p["status"] not in ("u", "n"):
                avail = max(avail, 0.5)
            if i == 0:
                avail *= doubts.get(p["id"], 1.0)     # ข่าวแถลง/ไลน์อัพที่ผู้ใช้ใส่เอง
            total = 0.0
            for f in fixtures:
                if f["event"] != gw or t not in (f["team_h"], f["team_a"]):
                    continue
                home = f["team_h"] == t
                opp = f["team_a"] if home else f["team_h"]
                a_fac = dfn[opp] / avg_def * (1.1 if home else 0.9)
                against = dfn[t] * att[opp] / avg_att * (0.9 if home else 1.1)
                pts = play + p60 + (attack * a_fac + extra) * mins / 90
                pts += p60 * math.exp(-against) * {1: 4, 2: 4, 3: 1, 4: 0}[pos]
                if pos <= 2:
                    pts -= p60 * against / 2
                if pos == 1:
                    pts += num(p, "saves_per_90") / 3 * mins / 90
                pts += defcon * p60
                total += 0.8 * pts + 0.2 * num(p, "points_per_game") * play
            xp[p["id"]][gw] = max(0.0, total) * avail
    return xp


def solve(players, xp, gws, budget, current=(), ft=1, free=True, decay=DECAY):
    """เลือก 15 คน + ตัวจริง + กัปตันรายสัปดาห์ (free=True คือย้ายได้ไม่โดนหัก)"""
    ids = [p["id"] for p in players]
    info = {p["id"]: p for p in players}
    m = pulp.LpProblem("fpl", pulp.LpMaximize)
    sq = pulp.LpVariable.dicts("sq", ids, cat="Binary")
    st = pulp.LpVariable.dicts("st", (ids, gws), cat="Binary")
    cp = pulp.LpVariable.dicts("cp", (ids, gws), cat="Binary")
    hits = pulp.LpVariable("hits", lowBound=0)
    m += pulp.lpSum(
        decay**k * xp[i][g] * (st[i][g] + cp[i][g] + BENCH * (sq[i] - st[i][g]))
        for k, g in enumerate(gws) for i in ids) - 4 * hits
    m += pulp.lpSum(info[i]["now_cost"] * sq[i] for i in ids) <= budget
    for pos, n in {1: 2, 2: 5, 3: 5, 4: 3}.items():
        m += pulp.lpSum(sq[i] for i in ids if info[i]["element_type"] == pos) == n
    for t in {p["team"] for p in players}:
        club = [i for i in ids if info[i]["team"] == t]
        # ทีมเดิมอาจเกิน 3 คนได้หากนักเตะย้ายสโมสร จึงบังคับตามกติกาเมื่อจัดใหม่
        m += pulp.lpSum(sq[i] for i in club) <= 3
    for g in gws:
        m += pulp.lpSum(st[i][g] for i in ids) == 11
        m += pulp.lpSum(cp[i][g] for i in ids) == 1
        for pos, lo, hi in ((1, 1, 1), (2, 3, 5), (3, 2, 5), (4, 1, 3)):
            s = pulp.lpSum(st[i][g] for i in ids if info[i]["element_type"] == pos)
            m += s >= lo
            m += s <= hi
        for i in ids:
            m += st[i][g] <= sq[i]
            m += cp[i][g] <= st[i][g]
    if current and not free:
        m += hits >= pulp.lpSum(sq[i] for i in ids if i not in current) - ft
        if not ALLOW_HITS:
            m += pulp.lpSum(sq[i] for i in ids if i not in current) <= ft
        m.objective += -ROLL * pulp.lpSum(sq[i] for i in ids if i not in current)
    m.solve(pulp.PULP_CBC_CMD(msg=False, timeLimit=60))
    if pulp.LpStatus[m.status] != "Optimal":
        raise SystemExit("หาทีมที่ตรงกติกาไม่ได้ (ตรวจงบและข้อมูลทีม)")
    on = lambda v: v.value() > 0.5
    return {
        "squad": [i for i in ids if on(sq[i])],
        "start": {g: [i for i in ids if on(st[i][g])] for g in gws},
        "cap": {g: next(i for i in ids if on(cp[i][g])) for g in gws},
    }


def week_points(plan, xp, g):
    return sum(xp[i][g] for i in plan["start"][g]) + xp[plan["cap"][g]][g]


def load_team(team_id, events):
    done = [e["id"] for e in events if e["is_current"] or e["finished"]]
    gw = max(done)
    data = get(f"entry/{team_id}/event/{gw}/picks/")
    if data.get("active_chip") == "freehit":      # หลัง Free Hit ทีมจะกลับเป็นของสัปดาห์ก่อน
        data = get(f"entry/{team_id}/event/{gw - 1}/picks/")
    return [x["element"] for x in data["picks"]], data["entry_history"]["bank"]


def chip_plan(players, xp, gws, budget, current, ft, chips):
    """ลองทุกลำดับการใช้การ์ดใน GW ที่เหลือก่อนหมดเขต (สัปดาห์ละไม่เกิน 1 ใบ)"""
    weeks = [g for g in gws if g <= 19]
    info = {p["id"]: p for p in players}
    base = solve(players, xp, gws, budget, current, ft, free=False)
    hit = 4 * max(0, len(set(base["squad"]) - current) - ft)
    wc = {g: solve(players, xp, [x for x in gws if x >= g], budget) for g in weeks} if "wc" in chips else {}
    fh = {g: solve(players, xp, [g], budget) for g in weeks} if "fh" in chips else {}
    results = []
    for n in range(min(len(chips), len(weeks)) + 1):
        for combo in itertools.permutations(chips, n):
            for slots in itertools.combinations(weeks, n):
                use = dict(zip(slots, combo))
                total = -hit
                for g in gws:
                    plan = base
                    for w, c in use.items():
                        if c == "wc" and g >= w:
                            plan = wc[w]
                            if w == gws[0] and g == w:
                                total += hit          # Wildcard ไม่โดนหักแต้ม
                    if use.get(g) == "fh":
                        plan = fh[g]
                    total += week_points(plan, xp, g)
                    if use.get(g) == "tc":
                        total += xp[plan["cap"][g]][g]
                    if use.get(g) == "bb":
                        total += sum(xp[i][g] for i in plan["squad"] if i not in plan["start"][g])
                results.append((total, use))
    results.sort(key=lambda r: -r[0])
    names = {"tc": "Triple Captain", "bb": "Bench Boost", "fh": "Free Hit", "wc": "Wildcard"}
    none = next(t for t, u in results if not u)
    print("\n=== แผนใช้การ์ดที่แนะนำ (3 อันดับแรก) ===")
    for rank, (total, use) in enumerate(results[:3], 1):
        text = ", ".join(f"GW{g}: {names[c]}" for g, c in sorted(use.items())) or "ไม่ใช้การ์ด"
        print(f"{rank}. {text}  (+{total - none:.1f} แต้ม)")
        for g, c in sorted(use.items()):
            squad = wc[g] if c == "wc" else base
            if c == "bb":
                bench = [i for i in squad["squad"] if i not in squad["start"][g]]
                for w, chip in use.items():          # ถ้า Wildcard ก่อนหน้า ใช้ม้านั่งของทีมใหม่
                    if chip == "wc" and w < g:
                        bench = [i for i in wc[w]["squad"] if i not in wc[w]["start"][g]]
                detail = ", ".join(f'{info[i]["web_name"]} {xp[i][g]:.1f}' for i in bench)
                print(f"   เหตุผล BB GW{g}: ได้แต้มตัวสำรองเพิ่ม ({detail})")
            elif c == "tc":
                i = squad["cap"][g]
                print(f'   เหตุผล TC GW{g}: {info[i]["web_name"]} คาด {xp[i][g]:.1f} ได้เพิ่มอีกหนึ่งเท่า')
            elif c == "fh":
                gain = week_points(fh[g], xp, g) - week_points(base, xp, g)
                print(f"   เหตุผล FH GW{g}: ทีมชั่วคราวคาดได้มากกว่าทีมหลัก {gain:.1f} แต้ม")
            else:
                print(f"   เหตุผล WC GW{g}: จัดทีมใหม่ได้โดยไม่โดนหัก คิดผลรวม {len(gws)} สัปดาห์")
    if len(results) > 1:
        gap = results[0][0] - results[1][0]
        note = "ต่างกันน้อยมาก ให้ตัดสินจากข่าวตัวจริง" if gap < 2 else "ตามการคำนวณอันดับ 1 นำชัดกว่า"
        print(f"อันดับ 1 ต่างจากอันดับ 2 อยู่ {gap:.1f} แต้ม: {note}")


def account(team_id):
    """ดึงการ์ดที่เหลือ (ชุดแรก/ชุดหลังตาม GW ถัดไป) และคำนวณย้ายฟรีจากประวัติทีม"""
    h = get(f"entry/{team_id}/history/")
    used = {c["event"]: c["name"] for c in h["chips"]}
    ft = 1
    for i, row in enumerate(sorted(h["current"], key=lambda r: r["event"])):
        if i == 0 or used.get(row["event"]) in ("wildcard", "freehit"):
            continue                       # สัปดาห์แรก / Wildcard / Free Hit: สิทธิ์คงเดิม
        ft = min(5, max(0, ft - row["event_transfers"]) + 1)
    return used, ft


def remaining(used, gw):
    codes = {"3xc": "tc", "bboost": "bb", "freehit": "fh", "wildcard": "wc"}
    spent = {codes.get(n) for e, n in used.items() if (e <= 19) == (gw <= 19)}
    return [c for c in ("tc", "bb", "fh", "wc") if c not in spent]


def alerts(deadline, squad, info):
    end = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
    left = (end - datetime.now(timezone.utc)).total_seconds() / 3600
    local = end.astimezone(timezone(timedelta(hours=7)))
    print("\n=== แจ้งเตือน ===")
    print(f"เดดไลน์ (เวลาไทย): {local:%d/%m/%Y %H:%M} เหลือประมาณ {max(0, left):.1f} ชั่วโมง")
    bad = [info[i] for i in squad
           if info[i]["status"] != "a" or info[i]["chance_of_playing_next_round"] not in (None, 100)]
    for p in bad:
        chance = p["chance_of_playing_next_round"]
        chance = "ไม่ระบุ" if chance is None else f"{chance}%"
        print(f'- {p["web_name"]}: โอกาสลง {chance} {p.get("news", "")}')
    for i in squad:
        if info[i].get("yellow_cards", 0) in (4, 9):
            print(f'- {info[i]["web_name"]}: ใบเหลือง {info[i]["yellow_cards"]} ใบ เสี่ยงโดนแบน')
    if not bad:
        print("- ไม่มีนักเตะในทีมที่ติดธงบาดเจ็บ/โทษแบนในข้อมูล FPL")


def explain(boot, fixtures, gws, xp, plan, current, info):
    """เหตุผลของคำแนะนำ โดยใช้ตัวเลขชุดเดียวกับที่ใช้คำนวณ"""
    teams = {t["id"]: t.get("short_name", str(t["id"])) for t in boot.get("teams", [])}
    g = gws[0]

    def why(i):
        p = info[i]
        games = []
        for f in fixtures:
            if f["event"] == g and p["team"] in (f["team_h"], f["team_a"]):
                home = f["team_h"] == p["team"]
                opp = f["team_a"] if home else f["team_h"]
                diff = f["team_h_difficulty" if home else "team_a_difficulty"]
                games.append(f'{teams.get(opp, opp)} {"เหย้า" if home else "เยือน"} ความยาก {diff}/5')
        chance = p["chance_of_playing_next_round"]
        flag = "" if chance is None or chance == 100 else f", โอกาสลง {chance}%"
        return (f'{p["web_name"]}: คาด {xp[i][g]:.1f} แต้ม (รวม {len(gws)} สัปดาห์ {sum(xp[i].values()):.1f}), '
                f'ฟอร์ม {p["form"]}, ลงแล้ว {p["minutes"]} นาที, '
                f'{" + ".join(games) or "ไม่มีแข่ง"}{flag}')

    print(f"\n=== เหตุผล (GW{g}) ===")
    if current:
        out = [i for i in current if i not in plan["squad"]]
        inn = [i for i in plan["squad"] if i not in current]
        for label, group in (("ขาย", out), ("ซื้อ", inn)):
            for i in group:
                print(f"{label} {why(i)}")
        if inn:
            diff = sum(sum(xp[i].values()) for i in inn) - sum(sum(xp[i].values()) for i in out)
            print(f"  -> รวมแล้วนักเตะที่ซื้อคาดว่าได้มากกว่าที่ขาย {diff:.1f} แต้ม (ยังไม่หักแต้มย้ายเกิน)")
        else:
            print("ไม่ย้ายตัว: ไม่มีตัวเลือกที่คุ้มกว่าทีมเดิมตามการคำนวณ")
    ranked = sorted(plan["start"][g], key=lambda i: -xp[i][g])
    print("กัปตัน", why(plan["cap"][g]))
    print(f"  -> คาดแต้มสูงสุดในตัวจริง อันดับสองคือ {info[ranked[1]]['web_name']} ({xp[ranked[1]][g]:.1f})")
    print("ตัวสำรอง: คาดแต้มรวมทีมแล้วน้อยกว่าตัวจริงภายใต้กติกาตำแหน่ง")


def sell_prices(team_id, squad, info, used):
    """ราคาขายจริง = ราคาซื้อ + ครึ่งหนึ่งของกำไร (ปัดลงทีละ 0.1m)"""
    bought = {}
    for t in sorted(get(f"entry/{team_id}/transfers/"), key=lambda t: t["time"]):
        if used.get(t["event"]) != "freehit":
            bought[t["element_in"]] = t["element_in_cost"]
    out = {}
    for i in squad:
        now = info[i]["now_cost"]
        buy = bought.get(i, now - info[i].get("cost_change_start", 0))
        out[i] = buy + (now - buy) // 2 if now > buy else now
    return out


def show_squad(title, plan, boot, fixtures, gws, xp, info, budget, current):
    teams = {t["id"]: t.get("short_name", str(t["id"])) for t in boot.get("teams", [])}

    def games(team, g):
        r = []
        for f in fixtures:
            if f["event"] != g:
                continue
            if f["team_h"] == team:
                r.append(f'{teams.get(f["team_a"], f["team_a"])}(H{f["team_h_difficulty"]})')
            elif f["team_a"] == team:
                r.append(f'{teams.get(f["team_h"], f["team_h"])}(A{f["team_a_difficulty"]})')
        return "+".join(r) or "-"

    g = gws[0]
    print(f"\n=== {title} (GW{gws[0]}-{gws[-1]}) ===")
    print("* = ซื้อใหม่ | คุ้มค่า = แต้มคาดรวม / ราคา(m) | H/A ตามด้วยความยาก 1-5")
    for pos, label in {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}.items():
        for i in sorted((i for i in plan["squad"] if info[i]["element_type"] == pos),
                        key=lambda i: -sum(xp[i].values())):
            p, total = info[i], sum(xp[i].values())
            price = p["now_cost"] / 10
            role = "C" if i == plan["cap"][g] else "ตัวจริง" if i in plan["start"][g] else "สำรอง"
            new = "*" if current and i not in current else " "
            nxt3 = " ".join(games(p["team"], x) for x in gws[:3])
            print(f'{label:<3} {new}{p["web_name"]:<16} £{price:>4.1f}m  GW{g} {xp[i][g]:>4.1f}  '
                  f'รวม {total:>5.1f}  คุ้ม {total / price:>4.1f}  {role:<7} ถือ {p.get("selected_by_percent", "?")}% {nxt3}')
    cost = sum(info[i]["now_cost"] for i in plan["squad"])
    print(f"ใช้งบ £{cost / 10:.1f}m จาก £{budget / 10:.1f}m เหลือ £{(budget - cost) / 10:.1f}m")


def shortlist(players, xp, keep):
    """ตัดเหลือตัวเลือกที่น่าสนใจ เพื่อให้คำนวณระยะยาวได้เร็ว"""
    ids = set(keep)
    for pos in (1, 2, 3, 4):
        group = [p for p in players if p["element_type"] == pos]
        score = lambda p: sum(xp[p["id"]].values())
        ids.update(p["id"] for p in sorted(group, key=score, reverse=True)[:40])
        ids.update(p["id"] for p in sorted(group, key=lambda p: score(p) / p["now_cost"], reverse=True)[:20])
        ids.update(p["id"] for p in sorted(group, key=lambda p: (p["now_cost"], -score(p)))[:8])
    return [p for p in players if p["id"] in ids]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--team-id", type=int)
    ap.add_argument("--ft", type=int, help="ใส่เฉพาะเมื่อต้องการแก้ค่าที่คำนวณได้")
    ap.add_argument("--hits", action="store_true", help="ยอมให้แนะนำย้ายเกินโควตา (หัก 4 แต้ม)")
    ap.add_argument("--doubt", default="", help="ข่าวล่าสุด เช่น \"Haaland=0.5,Saka=0\"")
    ap.add_argument("--long", type=int, default=8, help="จำนวนสัปดาห์ที่มองระยะยาวสำหรับ Wildcard")
    ap.add_argument("--weeks", type=int, default=5)
    ap.add_argument("--chips", help="ใส่เฉพาะเมื่อต้องการแก้ เช่น bb,fh")
    a = ap.parse_args()
    global ALLOW_HITS
    ALLOW_HITS = a.hits
    chips = [c.strip().lower() for c in (a.chips or "").split(",") if c.strip()]
    if set(chips) - {"tc", "bb", "fh", "wc"} or len(set(chips)) != len(chips):
        raise SystemExit("--chips ใส่ได้เฉพาะ tc,bb,fh,wc และห้ามซ้ำ")
    if chips and not a.team_id:
        raise SystemExit("--chips ต้องใช้คู่กับ --team-id")

    boot, fixtures = get("bootstrap-static/"), get("fixtures/")
    nxt = next((e for e in boot["events"] if e["is_next"]), None)
    if not nxt:
        raise SystemExit("ไม่มีสัปดาห์ถัดไป")
    first = nxt["id"]
    gws = list(range(first, min(39, first + a.weeks)))
    players = boot["elements"]
    info = {p["id"]: p for p in players}
    doubts = {}
    for item in filter(None, a.doubt.split(",")):
        nm, _, val = item.partition("=")
        hit = [p["id"] for p in players if p["web_name"].lower() == nm.strip().lower()]
        if not hit:
            print("ไม่พบชื่อ:", nm)
        for i in hit:
            doubts[i] = float(val or 0)
    xp = predict(boot, fixtures, gws, doubts)
    name = lambda i: f'{info[i]["web_name"]} ({xp[i][first]:.1f})'

    current, budget = [], 1000
    if a.team_id:
        used, auto_ft = account(a.team_id)
        a.ft = auto_ft if a.ft is None else a.ft
        chips = chips if a.chips is not None else remaining(used, first)
        names = {"tc": "Triple Captain", "bb": "Bench Boost", "fh": "Free Hit", "wc": "Wildcard"}
        print("การ์ดที่เหลือ:", ", ".join(names[c] for c in chips) or "ไม่มี")
        print("ย้ายฟรี:", a.ft, "ครั้ง")
        current, bank = load_team(a.team_id, boot["events"])
        sell = sell_prices(a.team_id, current, info, used)
        budget = bank + sum(sell.values())
        players = [{**p, "now_cost": sell.get(p["id"], p["now_cost"])} for p in players]
        info = {p["id"]: p for p in players}
    a.ft = 1 if a.ft is None else a.ft
    plan = solve(players, xp, gws, budget, set(current), a.ft, free=not current)

    print(f'\n=== GW{first} เดดไลน์ {nxt["deadline_time"]} (UTC) ===')
    if current:
        out = [name(i) for i in current if i not in plan["squad"]]
        inn = [name(i) for i in plan["squad"] if i not in current]
        print("ขาย:", ", ".join(out) or "-")
        print("ซื้อ:", ", ".join(inn) or "-")
        print(f"โดนหัก: {4 * max(0, len(inn) - a.ft)} แต้ม")
    start = sorted(plan["start"][first], key=lambda i: info[i]["element_type"])
    print("ตัวจริง:", ", ".join(map(name, start)))
    bench = [i for i in plan["squad"] if i not in start]
    print("สำรอง:", ", ".join(map(name, bench)))
    print("กัปตัน:", name(plan["cap"][first]))
    print("รองกัปตัน:", name(sorted((i for i in start if i != plan["cap"][first]), key=lambda i: -xp[i][first])[0]))

    print("\n=== ค่าการ์ด (แต้มคาดว่าจะได้เพิ่ม) ===")
    print("GW   TripleCaptain  BenchBoost  FreeHit")
    for g in gws:
        tc = xp[plan["cap"][g]][g]
        bb = sum(xp[i][g] for i in plan["squad"] if i not in plan["start"][g])
        fh = week_points(solve(players, xp, [g], budget), xp, g) - week_points(plan, xp, g)
        print(f"{g:<4} {tc:>13.1f} {bb:>11.1f} {max(0, fh):>8.1f}")
    if current and "wc" in chips:
        wc = solve(players, xp, gws, budget)
        gain = sum(week_points(wc, xp, g) - week_points(plan, xp, g) for g in gws)
        print(f"Wildcard ตอนนี้: +{gain:.1f} แต้ม รวม {len(gws)} สัปดาห์ (เทียบกับแผนย้ายตัวด้านบน)")
    if chips and first <= 19:
        chip_plan(players, xp, gws, budget, set(current), a.ft, chips)
    if first <= 19:
        print("\nเตือน: GW19 คือโอกาสสุดท้ายของการ์ดชุดแรก")
    explain(boot, fixtures, gws, xp, plan, current, info)
    fh_plan = solve(players, xp, [first], budget)
    show_squad("ทีมแนะนำถ้าใช้ Free Hit (สัปดาห์เดียว)", fh_plan, boot, fixtures, [first], xp, info, budget, set(current))
    long_gws = list(range(first, min(39, first + a.long)))
    long_xp = predict(boot, fixtures, long_gws, doubts)
    wc_plan = solve(shortlist(players, long_xp, current), long_xp, long_gws, budget, decay=0.95)
    show_squad("ทีมแนะนำถ้าใช้ Wildcard (ระยะยาว)", wc_plan, boot, fixtures, long_gws, long_xp, info, budget, set(current))
    print("หมายเหตุ: ยิ่งไกลยิ่งไม่แน่นอน นัดเลื่อน/แข่ง 2 นัดที่ยังไม่ประกาศจะไม่ถูกนับ")
    alerts(nxt["deadline_time"], current or plan["squad"], info)


if __name__ == "__main__":
    main()
