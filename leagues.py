"""หน้าลีกของฉัน: รายชื่อลีกทั้งหมดและตารางคะแนน พร้อมรหัสทีม"""
import pandas as pd
import streamlit as st

import fpl_ai_v5 as fpl


@st.cache_data(ttl=300, show_spinner="กำลังดึงข้อมูลลีก...")
def get(path):
    return fpl.get(path)


def use_team(team):
    st.session_state.team_raw = str(team)
    st.session_state.page = "วิเคราะห์ทีม"
    st.session_state.go = True
    st.query_params["team"] = str(team)


def show(team_id):
    me = get(f"entry/{team_id}/")
    found = [(kind, lg) for kind in ("classic", "h2h") for lg in me.get("leagues", {}).get(kind, [])]
    if not found:
        st.info("ทีมนี้ยังไม่มีลีก")
        return
    st.write(f"ทีมนี้อยู่ใน {len(found)} ลีก")
    st.dataframe(pd.DataFrame([{
        "ลีก": lg["name"], "รหัสลีก": str(lg["id"]),
        "แบบ": "ตัวต่อตัว" if kind == "h2h" else "สะสมคะแนน",
        "อันดับ": lg.get("entry_rank"), "อันดับก่อนหน้า": lg.get("entry_last_rank"),
    } for kind, lg in found]), hide_index=True)

    kind, lg = found[st.selectbox("เลือกลีกเพื่อดูคะแนน", range(len(found)),
                                  format_func=lambda i: found[i][1]["name"])]
    page = st.number_input("หน้า (หน้าละ 50 ทีม)", min_value=1, step=1, key=f"page{lg['id']}")
    data = get(f"leagues-{kind}/{lg['id']}/standings/?page_standings={int(page)}")["standings"]
    rows = data["results"]
    if not rows:
        st.info("หน้านี้ยังไม่มีข้อมูล")
        return
    table = []
    for r in rows:
        row = {"อันดับ": r["rank"], "รหัสทีม": str(r.get("entry") or "-"),
               "ทีม": ("⭐ " if r.get("entry") == team_id else "") + r["entry_name"],
               "ผู้จัดการ": r.get("player_name", "")}
        if kind == "h2h":
            row.update({"ชนะ": r.get("matches_won"), "เสมอ": r.get("matches_drawn"),
                        "แพ้": r.get("matches_lost"), "คะแนนรวม FPL": r.get("points_for"),
                        "แต้มลีก": r.get("total")})
        else:
            row.update({"GW ล่าสุด": r.get("event_total"), "รวม": r.get("total")})
        table.append(row)
    st.dataframe(pd.DataFrame(table), hide_index=True)
    if data.get("has_next"):
        st.caption("ยังมีทีมในหน้าถัดไป")

    others = {r["entry"]: r["entry_name"] for r in rows if r.get("entry")}
    if others:
        chosen = st.selectbox("ดูการวิเคราะห์ของทีม", list(others), format_func=lambda t: f"{others[t]} ({t})")
        st.button("วิเคราะห์ทีมนี้", on_click=use_team, args=(chosen,))
