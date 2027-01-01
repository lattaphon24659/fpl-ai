"""ทดสอบย้อนหลัง + เรียนรู้จากนัดที่ผ่านมา (ต้องมี fpl_ai_v5.py อยู่โฟลเดอร์เดียวกัน)
ใช้:  python fpl_learn.py --team-id 123456     (ใส่ตัวเลือกเดียวกับ v5 ได้)
"""
import csv
import io
import math
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pulp
import requests
import fpl_ai_v5 as fpl
import match

SUM = ["total_points", "minutes", "starts", "expected_goals", "expected_assists",
       "expected_goals_conceded", "bonus", "ict_index", "yellow_cards", "saves",
       "defensive_contribution"]
formula = fpl.predict
WEEKLY = {}   # ผลทายย้อนหลังรายสัปดาห์
PAST = ["2023-24", "2024-25", "2025-26"]
URL = "https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/master/data/{}/gws/merged_gw.csv"


def past_rows():
    """ข้อมูลรายนัดของนักเตะทุกคนจากฤดูกาลก่อนๆ"""
    posn = {"GK": 1, "GKP": 1, "DEF": 2, "MID": 3, "FWD": 4}
    out = []
    for season in PAST:
        r = requests.get(URL.format(season), timeout=60)
        r.raise_for_status()
        players, games, matches, cache = {}, {}, {}, {}
        for row in csv.DictReader(io.StringIO(r.content.decode("utf-8", "replace"))):
            if row["position"] not in posn or not row["team_h_score"]:
                continue
            row["round"] = int(row["round"])
            row["total_points"] = float(row["total_points"])
            row["minutes"] = float(row["minutes"])
            home = row["was_home"] == "True"
            opp = int(row["opponent_team"])
            hs, as_ = float(row["team_h_score"]), float(row["team_a_score"])
            games.setdefault(opp, {})[row["fixture"]] = (row["round"], as_ if home else hs, hs if home else as_)
            players.setdefault(row["element"], []).append(row)
            m = matches.setdefault(row["fixture"], {"gw": row["round"], "score": (hs, as_)})
            m["a" if home else "h"] = opp

        def power(team, g):
            played = [v for v in games.get(team, {}).values() if v[0] < g]
            n = len(played) + 3
            return ((4.05 + sum(v[1] for v in played)) / n, (4.05 + sum(v[2] for v in played)) / n)

        for h in players.values():
            h.sort(key=lambda x: x["round"])
            for x in h:
                past = [y for y in h if y["round"] < x["round"]]
                if len(past) < 3 or not any(y["minutes"] for y in past[-4:]):
                    continue
                g, home = x["round"], x["was_home"] == "True"
                if g not in cache:
                    cache[g] = match.ratings([(m["gw"], m["h"], m["a"], *m["score"]) for m in matches.values()
                                              if m["gw"] < g and "h" in m and "a" in m])
                m = matches[x["fixture"]]
                if "h" not in m or "a" not in m:
                    continue
                f = features(past, posn[x["position"]], float(home), power(int(x["opponent_team"]), g),
                             market_of(x), odds_for(cache[g], m["h"], m["a"], home))
                out.append((x["round"], None, f, x["total_points"]))
        print(f"เรียนรู้จากฤดูกาล {season} แล้ว (ตัวอย่างสะสม {len(out):,})")
    return out


def download(boot):
    ids = [p["id"] for p in boot["elements"] if p["minutes"] > 0]
    with ThreadPoolExecutor(6) as ex:
        return dict(zip(ids, ex.map(lambda i: fpl.get(f"element-summary/{i}/")["history"], ids)))


def strength(fixtures, team, before):
    """ประตูได้/เสียเฉลี่ยของทีม จากนัดก่อน GW ที่กำหนด"""
    f_, a_, n = 1.35 * 3, 1.35 * 3, 3
    for f in fixtures:
        if f["finished"] and f["event"] and f["event"] < before and team in (f["team_h"], f["team_a"]):
            h = f["team_h"] == team
            f_ += f["team_h_score" if h else "team_a_score"]
            a_ += f["team_a_score" if h else "team_h_score"]
            n += 1
    return f_ / n, a_ / n


def features(past, pos, home, opp, market, odds):
    """market = (ราคา, จำนวนคนถือ, ยอดซื้อสุทธิ) ก่อนเดดไลน์"""
    n = max(1, len(past))
    last = past[-4:]
    avg = lambda rows, k: sum(float(r.get(k) or 0) for r in rows) / max(1, len(rows))
    keys = ["total_points", "minutes", "starts", "expected_goals", "expected_assists",
            "expected_goals_conceded", "bonus", "ict_index"]
    x = [1.0] + [avg(past, k) for k in keys] + [avg(last, k) for k in keys]
    p = [float(pos == k) for k in (1, 2, 3, 4)]
    play = avg(last, "minutes") / 90
    attack = float(pos >= 3)
    num = lambda r, k: float(r.get(k) or 0)
    mins = [num(past[-1], "minutes"), num(past[-1], "starts"),          # สัญญาณนาทีลงสนามล่าสุด
            sum(num(r, "starts") for r in past[-3:]),
            sum(num(r, "minutes") == 0 for r in past[-6:])]
    value, selected, balance = (float(v or 0) for v in market)
    mk = [value, np.log1p(selected), balance / (selected + 1000)]
    return x + p + [home * play, opp[1] * play * attack, opp[0] * play * (1 - attack), len(past) / n] + mins + mk + [play * odds[0], play * odds[1] * attack,
                                                                          play * math.exp(-odds[2]) * (1 - attack)]


def team_ratings(fixtures, before):
    """พลังรุก/รับจากสกอร์ของนัดก่อน GW ที่กำหนด"""
    return match.ratings([(f.get("kickoff_time") or f["event"], f["team_h"], f["team_a"], f["team_h_score"], f["team_a_score"])
                          for f in fixtures if f["finished"] and f["event"] and f["event"] < before])


def odds_for(rating, h, a, home):
    """(โอกาสชนะ, ประตูคาดได้, ประตูคาดเสีย) ของฝั่งที่นักเตะอยู่"""
    w, _, l, lh, la = match.probabilities(rating, h, a)
    return (w, lh, la) if home else (l, la, lh)


def market_of(r):
    return r.get("value"), r.get("selected"), r.get("transfers_balance")


def ridge(X, y, lam=20.0):
    X, y = np.array(X), np.array(y)
    reg = lam * np.eye(X.shape[1])
    reg[0, 0] = 0
    return np.linalg.solve(X.T @ X + reg, X.T @ y)


def dataset(boot, fixtures, hist):
    pos = {p["id"]: p["element_type"] for p in boot["elements"]}
    cache, rows, ratings = {}, [], {}
    by_id = {f.get("id"): f for f in fixtures}
    team_of = {p["id"]: p["team"] for p in boot["elements"]}
    for i, h in hist.items():
        for r in h:
            g = r["round"]
            past = [x for x in h if x["round"] < g]
            if len(past) < 3 or not any(x["minutes"] for x in past[-4:]):
                continue
            key = (r["opponent_team"], g)
            if key not in cache:
                cache[key] = strength(fixtures, *key)
            if g not in ratings:
                ratings[g] = team_ratings(fixtures, g)
            f = by_id.get(r.get("fixture"))
            h_id, a_id = (f["team_h"], f["team_a"]) if f else (
                (team_of[i], r["opponent_team"]) if r["was_home"] else (r["opponent_team"], team_of[i]))
            odds = odds_for(ratings[g], h_id, a_id, r["was_home"])
            rows.append((g, i, features(past, pos[i], float(r["was_home"]), cache[key], market_of(r), odds), r["total_points"]))
    return rows


def snapshot(boot, hist, g):
    """สร้างข้อมูลผู้เล่นเหมือนที่เห็นก่อน GW g เพื่อทดสอบสูตร v5 อย่างยุติธรรม"""
    els = []
    for p in boot["elements"]:
        past = [r for r in hist.get(p["id"], []) if r["round"] < g]
        s = {k: sum(float(r.get(k) or 0) for r in past) for k in SUM}
        n90 = s["minutes"] / 90
        q = dict(id=p["id"], team=p["team"], element_type=p["element_type"], status="a",
                 chance_of_playing_next_round=None, **s)
        for k in ("expected_goals", "expected_assists", "expected_goals_conceded", "saves", "defensive_contribution"):
            q[k + "_per_90"] = s[k] / n90 if n90 else 0
        q["points_per_game"] = s["total_points"] / max(1, sum(r["minutes"] > 0 for r in past))
        els.append(q)
    return {"elements": els}


def self_weight(before):
    """สัดส่วนโมเดลเรียนรู้ (0-1) ที่ผิดพลาดน้อยสุดจากสัปดาห์ที่ผ่านมา สัปดาห์ใหม่มีน้ำหนักมากกว่า"""
    top = bottom = 0.0
    for g, pred in WEEKLY.items():
        if g >= before:
            continue
        w = 0.85 ** (before - g)
        for p in pred.values():
            d = p["เรียนรู้"] - p["สูตรv5"]
            top += w * (p["จริง"] - p["สูตรv5"]) * d
            bottom += w * d * d
    return float(np.clip(top / bottom, 0, 1)) if bottom else 0.5


def backtest(boot, fixtures, hist, old):
    WEEKLY.clear()
    rows = dataset(boot, fixtures, hist)
    last = max(r[0] for r in rows)
    score = {}
    for g in range(4, last + 1):
        train = old + [r for r in rows if r[0] < g]
        test = [r for r in rows if r[0] == g]
        if not train or not test:
            continue
        w = ridge([r[2] for r in train], [r[3] for r in train])
        fx = [{**f, "finished": bool(f["finished"] and f["event"] and f["event"] < g)} for f in fixtures]
        form = formula(snapshot(boot, hist, g), fx, [g])
        actual, pred = {}, {}
        for _, i, x, y in test:                    # รวมสัปดาห์ที่แข่ง 2 นัด
            actual[i] = actual.get(i, 0) + y
            p = pred.setdefault(i, {"ค่าเฉลี่ย": 0, "ฟอร์ม4นัด": 0, "เรียนรู้": 0})
            p["ค่าเฉลี่ย"] += x[1]
            p["ฟอร์ม4นัด"] += x[9]
            p["เรียนรู้"] += float(np.dot(w, x))
        for i, p in pred.items():
            p["สูตรv5"] = form[i][g]
            p["ผสม"] = (p["สูตรv5"] + p["เรียนรู้"]) / 2
            a = self_weight(g)
            p["ปรับเอง"] = a * p["เรียนรู้"] + (1 - a) * p["สูตรv5"]
            p["จริง"] = actual[i]
        WEEKLY[g] = pred
        for m in ("ค่าเฉลี่ย", "ฟอร์ม4นัด", "สูตรv5", "เรียนรู้", "ผสม", "ปรับเอง"):
            top = sorted(pred, key=lambda i: -pred[i][m])[:15]
            err = np.mean([abs(pred[i][m] - actual[i]) for i in pred])
            score.setdefault(m, []).append((err, np.mean([actual[i] for i in top])))
    print(f"\n=== ทดสอบย้อนหลัง GW4-{last} ===")
    print("วิธี          คลาดเคลื่อนเฉลี่ย(ยิ่งน้อยยิ่งดี)  แต้มจริงของ 15 ตัวท็อปที่ทาย(ยิ่งมากยิ่งดี)")
    result = {m: tuple(np.mean(v, axis=0)) for m, v in score.items()}
    for m, (err, top) in result.items():
        print(f"{m:<12} {err:>8.2f} {top:>28.2f}")
    best = max(("สูตรv5", "เรียนรู้", "ผสม", "ปรับเอง"), key=lambda m: result[m][1])
    print("วิธีที่เลือกใช้:", best)
    return best, ridge([r[2] for r in old + rows], [r[3] for r in old + rows])


def main():
    boot, fixtures = fpl.get("bootstrap-static/"), fpl.get("fixtures/")
    print("กำลังดึงข้อมูลรายนัด (ใช้เวลาสักครู่)...")
    hist = download(boot)
    best, w = backtest(boot, fixtures, hist, past_rows())

    def predict(b, fx, gws, doubts=None):
        base = formula(b, fx, gws, doubts)
        if best == "สูตรv5":
            return base
        out = {}
        now = gws[0]
        rating = team_ratings(fx, now)
        for p in b["elements"]:
            i, h = p["id"], hist.get(p["id"], [])
            chance = p["chance_of_playing_next_round"]
            chance = (100 if p["status"] == "a" else 0) if chance is None else chance
            out[i] = {}
            for k, g in enumerate(gws):
                avail = chance / 100
                if k and p["status"] not in ("u", "n"):
                    avail = max(avail, 0.5)
                if k == 0:
                    avail *= (doubts or {}).get(i, 1.0)
                total = 0.0
                for f in fx:
                    if f["event"] == g and p["team"] in (f["team_h"], f["team_a"]) and h:
                        home = f["team_h"] == p["team"]
                        opp = strength(fx, f["team_a"] if home else f["team_h"], now)
                        owned = float(p.get("selected_by_percent") or 0) / 100 * b.get("total_players", 0)
                        flow = (p.get("transfers_in_event", 0) - p.get("transfers_out_event", 0)) if k == 0 else 0
                        market = (p["now_cost"], owned, flow)
                        total += float(np.dot(w, features(h, p["element_type"], float(home), opp, market,
                                                           odds_for(rating, f["team_h"], f["team_a"], home))))
                ml = max(0.0, total) * avail
                a = {"เรียนรู้": 1.0, "ผสม": 0.5}.get(best)
                a = self_weight(now) if a is None else a
                out[i][g] = a * ml + (1 - a) * base[i][g]
        return out

    fpl.predict = predict
    report(boot, fixtures, predict)
    fpl.main()
    weekly_best(boot, fixtures, predict, hist, best)


def best_xi(players, pts):
    """11 ตัวที่ได้แต้มรวมสูงสุด ตามกติกาตำแหน่ง และไม่เกิน 3 คนต่อทีม (ไม่จำกัดงบ)"""
    ids = [i for i in pts if i in players]
    m = pulp.LpProblem("xi", pulp.LpMaximize)
    x = pulp.LpVariable.dicts("x", ids, cat="Binary")
    m += pulp.lpSum(pts[i] * x[i] for i in ids)
    m += pulp.lpSum(x.values()) == 11
    for pos, lo, hi in ((1, 1, 1), (2, 3, 5), (3, 2, 5), (4, 1, 3)):
        total = pulp.lpSum(x[i] for i in ids if players[i]["element_type"] == pos)
        m += total >= lo
        m += total <= hi
    for t in {players[i]["team"] for i in ids}:
        m += pulp.lpSum(x[i] for i in ids if players[i]["team"] == t) <= 3
    m.solve(pulp.PULP_CBC_CMD(msg=False))
    return sorted((i for i in ids if x[i].value() > 0.5),
                  key=lambda i: (players[i]["element_type"], -pts[i]))


def weekly_best(boot, fixtures, predict, hist, method):
    players = {p["id"]: p for p in boot["elements"]}
    pos = ["", "GK", "DEF", "MID", "FWD"]
    out = []

    def actual_points(g):
        return {i: sum(r["total_points"] for r in h if r["round"] == g)
                for i, h in hist.items() if any(r["round"] == g for r in h)}

    print("\n=== ย้อนหลัง: ทีมที่ทาย เทียบกับทีมที่ดีที่สุดจริง ===")
    print("GW   ทายไว้  ได้จริง  ทีมจริงดีสุด  ตรงกัน  กัปตันที่ทาย(แต้มจริง)")
    for g, pred in sorted(WEEKLY.items()):
        pts = {i: p[method] for i, p in pred.items()}
        real = actual_points(g)
        team, ideal = best_xi(players, pts), best_xi(players, real)
        cap = max(team, key=lambda i: pts[i])
        print(f'{g:<4} {sum(pts[i] for i in team):>6.1f} {sum(real.get(i, 0) for i in team):>8.0f} '
              f'{sum(real[i] for i in ideal):>13.0f} {len(set(team) & set(ideal)):>5}/11  '
              f'{players[cap]["web_name"]} ({real.get(cap, 0):.0f})')
        for i in team:
            out.append([g, "ย้อนหลัง", players[i]["web_name"], pos[players[i]["element_type"]],
                        round(pts[i], 2), real.get(i, 0), "ใช่" if i in ideal else ""])

    nxt = next(e["id"] for e in boot["events"] if e["is_next"])
    gws = list(range(nxt, min(39, nxt + 5)))
    xp = predict(boot, fixtures, gws)
    for g in gws:
        pts = {i: v[g] for i, v in xp.items()}
        team = best_xi(players, pts)
        cap = max(team, key=lambda i: pts[i])
        print(f"\n=== ทีมยอดเยี่ยมที่คาด GW{g} (รวม {sum(pts[i] for i in team):.1f} แต้ม ยังไม่นับกัปตัน) ===")
        for n in (1, 2, 3, 4):
            print(f"{pos[n]:<4}", ", ".join(
                f'{players[i]["web_name"]}{" (C)" if i == cap else ""} {pts[i]:.1f}'
                for i in team if players[i]["element_type"] == n))
        for i in team:
            out.append([g, "คาดการณ์", players[i]["web_name"], pos[players[i]["element_type"]],
                        round(pts[i], 2), "", ""])

    with open("weekly_best.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["GW", "ประเภท", "ชื่อ", "ตำแหน่ง", "แต้มทาย", "แต้มจริง", "ติดทีมดีสุดจริง"])
        w.writerows(out)
    print("\nบันทึกไว้ใน weekly_best.csv")


def report(boot, fixtures, predict):
    """บันทึกผลวิเคราะห์นักเตะทุกคนเป็น CSV"""
    nxt = next(e["id"] for e in boot["events"] if e["is_next"])
    gws = list(range(nxt, min(39, nxt + 5)))
    xp = predict(boot, fixtures, gws)
    teams = {t["id"]: t["name"] for t in boot.get("teams", [])}
    rows = []
    for p in boot["elements"]:
        total, price = sum(xp[p["id"]].values()), p["now_cost"] / 10
        rows.append([p["web_name"], teams.get(p["team"], p["team"]),
                     ["", "GK", "DEF", "MID", "FWD"][p["element_type"]], price,
                     round(xp[p["id"]][nxt], 2), round(total, 2), round(total / price, 2),
                     p.get("selected_by_percent"), p["minutes"], p["status"], p.get("news", "")])
    rows.sort(key=lambda r: -r[5])
    with open("players_analysis.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["ชื่อ", "ทีม", "ตำแหน่ง", "ราคา", f"คาด GW{nxt}", "คาดรวม 5 GW",
                    "คุ้มค่า", "% ถือครอง", "นาที", "สถานะ", "ข่าว"])
        w.writerows(rows)
    print(f"\nบันทึกผลวิเคราะห์ {len(rows)} คนไว้ใน players_analysis.csv")


if __name__ == "__main__":
    main()
