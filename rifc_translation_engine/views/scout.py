from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from engine import recruit as R
from engine import scout as S
from engine.schema import METRICS
from ui import (ACCENT, CAND, FAINT, LEAGUE_COLORS, MUTED, RIFC, banner, discovery_table, esc, get_engine,
                get_identity, open_profile, plot, setup, stale_warning)

setup("Scout Search")
eng = get_engine()
stale_warning(eng)
if eng is None:
    st.stop()

st.markdown("<div class='eyebrow'>Scout search</div>", unsafe_allow_html=True)
st.title("Describe the player you need")
st.caption("Type the brief the way you would say it. The app reads it into criteria you can adjust, then ranks every "
           "eligible player on the same Championship projections as Recruitment Discovery and shows why each one "
           "stands out. Scores are pulled towards average when the projections behind them are low confidence.")

idn = get_identity(eng)
T = discovery_table(eng)
P = idn.players
LEAGUES = sorted(T["league"].unique())
ROLES = list(S.ROLE_GROUPS)
LABEL = {k: m.label for k, m in METRICS.items()}
BY_LABEL = {v: k for k, v in LABEL.items()}
SS = st.session_state

EXAMPLES = [
    "A ball-winning 6 under 25 who is secure in possession",
    "Creative winger who can beat his man, from League One or Next Pro",
    "Aerially dominant centre back, comfortable on the ball, 1500+ minutes",
    "A 9 who scores goals and has box presence, not from the Championship",
    "Attacking fullback with good delivery who presses",
]


def _apply(b: S.Brief):
    """Put a reading of the brief into the editable controls (before they are drawn)."""
    SS["sc_brief"] = b
    SS["sc_roles"] = [r for r in b.roles if r in ROLES]
    SS["sc_leagues"] = [x for x in b.leagues if x in LEAGUES]
    SS["sc_age"] = (int(b.age_min or 16), int(b.age_max or 40))
    SS["sc_min"] = int(b.min_minutes)
    SS["sc_foot"] = {"left": "Left", "right": "Right"}.get(b.foot or "", "Any")
    SS["sc_height"] = int(b.height_min or 0)
    SS["sc_like"] = b.like or ""
    SS["sc_younger"] = bool(b.younger_than_like)
    SS["sc_rifc"] = bool(b.include_rifc)
    SS["sc_weights"] = pd.DataFrame({"Quality": [LABEL[m] for m in b.weights],
                                     "Weight": [float(w) for w in b.weights.values()]})
    SS["sc_wver"] = SS.get("sc_wver", 0) + 1


def _example(t):
    SS["sc_text"] = t


# ---------------------------------------------------------------------------
# 1. The brief
# ---------------------------------------------------------------------------
st.text_area("What are you looking for?", key="sc_text", height=90,
             placeholder="e.g. a left footed ball-winning 6 under 25, secure in possession, from League One")
ex = st.columns(len(EXAMPLES))
for i, e in enumerate(EXAMPLES):
    ex[i].button(e, key=f"sc_ex{i}", on_click=_example, args=(e,), width="stretch", type="tertiary")

c1, c2, c3 = st.columns([1.4, 2.2, 1], vertical_alignment="bottom")
reader = c1.radio("Reader", ["Built-in (offline)", "Claude"], horizontal=True, key="sc_reader",
                  help="Built-in reads positions, ages, leagues, minutes, foot, height and common scouting phrases, "
                       "with nothing leaving this Mac. Claude reads any wording; it receives only what you typed and "
                       "the list of metric names, never player data. It needs an Anthropic API key, which is "
                       "separate from a Claude subscription, and costs about a cent per search.")
key = ""
if reader == "Claude":
    key = c2.text_input("Anthropic API key", type="password", key="sc_key",
                        help="Kept only while this browser tab is open. Not saved to disk.")
go_ = c3.button("Search", type="primary", width="stretch")

if go_ and SS.get("sc_text", "").strip():
    text = SS["sc_text"].strip()
    b = None
    if reader == "Claude":
        if not key:
            st.warning("Add an API key, or switch the reader to Built-in.")
        else:
            try:
                with st.spinner("Claude is reading the brief"):
                    b = S.ai_parse(text, LEAGUES, key)
            except ModuleNotFoundError:
                st.warning("The Claude reader needs one more package. In Terminal run: "
                           "\"$HOME/rifc_env/bin/python\" -m pip install anthropic   then restart the app. "
                           "Used the built-in reader this time.")
            except Exception as exc:
                st.warning(f"Claude could not read it ({type(exc).__name__}: {str(exc)[:160]}). "
                           "Used the built-in reader instead.")
    if b is None:
        b = S.parse(text, LEAGUES)
    _apply(b)
    st.rerun()

if "sc_brief" not in SS:
    st.info("Write a brief and press Search, or start from an example above.")
    st.stop()

brief: S.Brief = SS["sc_brief"]

# ---------------------------------------------------------------------------
# 2. How it was read (editable)
# ---------------------------------------------------------------------------
st.markdown("#### How the brief was read")
st.caption(("Read by Claude. " if brief.source == "ai" else "Read by the built-in reader. ")
           + "Change anything below; the list updates at once.")
for n in brief.notes:
    st.markdown(f"<div style='color:{MUTED};font-size:.9rem'>• {esc(n)}</div>", unsafe_allow_html=True)

like_row = None
if SS.get("sc_like"):
    like_row = S.find_like(T, P, SS["sc_like"])

f1, f2, f3 = st.columns([2, 2, 1.4])
roles = f1.multiselect("Role", ROLES, key="sc_roles")
if not roles and like_row is not None:
    roles = [{g: r for r, gs in S.ROLE_GROUPS.items() for g in gs}[like_row["position_group"]]]
    f1.caption(f"Role taken from {like_row['display_name']}: {roles[0]}.")
leagues = f2.multiselect("Leagues (empty: all)", LEAGUES, key="sc_leagues")
f3.text_input("Similar to player", key="sc_like", help="A player's name. Ranks players by how close their profile is.")
g1, g2, g3, g4 = st.columns([2, 1.2, 1, 1])
age = g1.slider("Age now", 16, 40, key="sc_age")
min_min = g2.number_input("Minimum minutes (latest season)", 0, 4000, step=100, key="sc_min")
foot = g3.selectbox("Foot", ["Any", "Left", "Right"], key="sc_foot")
height = g4.number_input("Min height (cm, 0 = any)", 0, 210, step=1, key="sc_height")

if like_row is not None:
    st.caption(f"Similar to: {like_row['display_name']} ({like_row['team']}, {like_row['league']} {like_row['season']}, "
               f"{like_row['position_group']}).")
    if SS.get("sc_younger") and pd.notna(like_row.get("age_at_season")):
        st.caption("'Younger' applied: the age range ends below his age.")
elif SS.get("sc_like"):
    st.warning(f"No player in the database matches '{SS['sc_like']}' closely enough. Check the spelling "
               "(the database uses names like 'K. Yao').")

if not roles:
    st.warning("Choose a role (or name a player to be similar to).")
    st.stop()

# Qualities and weights
st.markdown("##### Qualities that matter, and how much")
h1, h2, h3 = st.columns([1.2, 1.2, 1.6])
use_needs = h1.toggle("Add RIFC's weak spots", key="sc_needs",
                      help="Adds the role's metrics where RIFC's current players sit below the Championship 40th "
                           "percentile, at half weight.")
recent = h2.selectbox("Seasons", ["Last 2 seasons", "Last 4 seasons"], key="sc_recent")
learn = h3.button("Weight like my shortlist", help="Finds the metrics your shortlisted players in this role share and "
                                                   "uses them as weights.")

if learn:
    sl = R.shortlist()
    res = S.learn_from_shortlist(T, list(sl["key"]), roles[0])
    SS["sc_learn_msg"] = res["message"]
    if res["weights"]:
        SS["sc_weights"] = pd.DataFrame({"Quality": [LABEL[m] for m in res["weights"]],
                                         "Weight": list(res["weights"].values())})
        SS["sc_wver"] = SS.get("sc_wver", 0) + 1
        st.rerun()
if SS.get("sc_learn_msg"):
    st.caption(SS["sc_learn_msg"])

wdf = SS.get("sc_weights")
if wdf is None or wdf.empty:
    wdf = pd.DataFrame({"Quality": [LABEL[m] for m in S.default_weights(roles)],
                        "Weight": [1.0] * len(S.default_weights(roles))})
    st.caption("No qualities named, so the role's standard metrics count equally.")
wdf = st.data_editor(
    wdf, num_rows="dynamic", hide_index=True, key=f"sc_w_{SS.get('sc_wver', 0)}", width="stretch",
    column_config={"Quality": st.column_config.SelectboxColumn(options=sorted(LABEL.values()), required=True),
                   "Weight": st.column_config.NumberColumn(min_value=0.1, max_value=1.0, step=0.1, format="%.1f")})
weights = {BY_LABEL[q]: float(w) for q, w in zip(wdf["Quality"], wdf["Weight"]) if q in BY_LABEL and pd.notna(w)}

# ---------------------------------------------------------------------------
# 3. Rank
# ---------------------------------------------------------------------------
b = S.Brief(text=brief.text, roles=roles, leagues=leagues, age_min=age[0] if age[0] > 16 else None,
            age_max=age[1] if age[1] < 40 else None, min_minutes=int(min_min),
            foot={"Left": "left", "Right": "right"}.get(foot), height_min=float(height) or None,
            include_rifc=SS.get("sc_rifc", False))
if like_row is not None and SS.get("sc_younger") and pd.notna(like_row.get("age_at_season")):
    b.age_max = min(b.age_max or 40, int(like_row["age_at_season"]) - 1)
n_seasons = 2 if recent.startswith("Last 2") else 4

sl_keys = set(R.shortlist()["key"])
tabs = st.tabs(roles) if len(roles) > 1 else [st.container()]
for role, tab in zip(roles, tabs):
    with tab:
        w = dict(weights) or S.default_weights([role])
        needs = S.rifc_needs(T, role)
        if use_needs:
            for m in needs:
                w.setdefault(m, 0.5)
        med = S.rifc_medians(T, role, set(w) | set(S.ROLE_METRICS[role]))
        a = S.pool(T, P, b, [role], recent_seasons=n_seasons)
        if like_row is not None:
            a = a[a["uid"] != like_row["uid"]]
        sc = S.score(a, w, like_row, S.ROLE_METRICS[role] if like_row is not None else None, med)
        sc = sc[sc["match"].notna()].sort_values("match", ascending=False)
        if needs:
            st.caption("RIFC's current " + role.lower() + "s are below the Championship 40th percentile on: "
                       + ", ".join(f"{LABEL[m]} ({v:.0f}th)" for m, v in needs.items()) + ".")
        if sc.empty:
            st.info("No player fits every filter. Widen the age range, leagues or minutes.")
            continue
        top = sc.head(40).copy()
        top["Player"] = top["display_name"].fillna(top["player_name"])
        top["Why"] = [S.why(S.reasons(r, w, med)) for _, r in top.iterrows()]
        top["Trust"] = pd.cut(top["reliability"], [-1, .5, .75, 2], labels=["Low", "Medium", "High"]).astype(str)
        top["Shortlisted"] = top["uid"].isin(sl_keys).map({True: "Yes", False: ""})
        show = pd.DataFrame({
            "#": range(1, len(top) + 1), "Player": top["Player"], "Age": top["age_now"].round().astype("Int64"),
            "Club": top["team"], "League": top["league"], "Season": top["season"],
            "Min": top["minutes"].round().astype(int), "Match": top["match"].round(0),
            "Trust": top["Trust"], "vs RIFC": top["vs_rifc"].round(0),
            **({"Similarity": top["similarity"].round(0)} if like_row is not None else {}),
            "Why": top["Why"], "Shortlisted": top["Shortlisted"]})
        st.markdown(f"##### Watchlist: {len(sc)} {role.lower()}s fit, top {len(top)} shown")
        ev = st.dataframe(
            show, hide_index=True, width="stretch", on_select="rerun", selection_mode="multi-row",
            key=f"sc_tab_{role}", height=min(38 * len(show) + 40, 560),
            column_config={
                "Match": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d",
                                                         help="Weighted projected Championship percentile, pulled "
                                                              "towards 50 when the projections are low confidence."),
                "vs RIFC": st.column_config.NumberColumn(format="%+d", help="Percentile points above (+) or below "
                                                         "RIFC's current players in this role, on these qualities."),
                "Trust": st.column_config.TextColumn(help="How much of the score rests on validated, High or "
                                                          "Medium confidence projections."),
                "Why": st.column_config.TextColumn(width="large")})
        st.download_button("Download watchlist (CSV)", show.drop(columns=["Shortlisted"]).to_csv(index=False),
                           file_name=f"scout_{role.split()[0].lower()}.csv", mime="text/csv", key=f"sc_dl_{role}")

        sel = ev.selection.rows if ev and ev.selection else []
        picked = top.iloc[sel] if sel else top.head(1)

        # ---- the map: everyone who fits ------------------------------------------------------------------
        v1, v2 = st.columns([1.15, 1])
        with v1:
            fig = go.Figure()
            pts = sc.head(150)
            for lg, d in pts.groupby("league"):
                fig.add_trace(go.Scatter(
                    x=d["age_now"], y=d["match"], mode="markers", name=lg,
                    marker=dict(size=np.clip(d["minutes"] / 180, 6, 18), color=LEAGUE_COLORS.get(lg, MUTED),
                                opacity=.75, line=dict(width=0)),
                    text=d["display_name"].fillna(d["player_name"]) + "<br>" + d["team"],
                    hovertemplate="%{text}<br>Age %{x:.0f} · Match %{y:.0f}<extra></extra>"))
            fig.add_trace(go.Scatter(
                x=picked["age_now"], y=picked["match"], mode="markers+text", name="Selected",
                text=picked["display_name"].fillna(picked["player_name"]), textposition="top center",
                marker=dict(size=16, color=CAND, line=dict(width=2, color="#0B1220")), hoverinfo="skip"))
            fig.update_layout(height=380, title="Match against age (size: minutes)", xaxis_title="Age now",
                              yaxis_title="Match", legend=dict(orientation="h", y=-0.2), margin=dict(t=40, b=10))
            plot(fig, key=f"sc_map_{role}")
        with v2:
            mets = [m for m in sorted(w, key=lambda k: -w[k]) if f"{m}_pctl" in sc][:10]
            if mets:
                fig = go.Figure()
                theta = [LABEL[m] for m in mets] + [LABEL[mets[0]]]
                if med:
                    rv = [med.get(m, np.nan) for m in mets]
                    fig.add_trace(go.Scatterpolar(r=rv + rv[:1], theta=theta, name="RIFC current (median)",
                                                  line=dict(color=RIFC, dash="dot"), fill=None))
                cols = [CAND, ACCENT, "#F472B6"]
                for i, (_, r) in enumerate(picked.head(3).iterrows()):
                    rv = [float(r[f"{m}_pctl"]) if pd.notna(r[f"{m}_pctl"]) else 0 for m in mets]
                    fig.add_trace(go.Scatterpolar(r=rv + rv[:1], theta=theta, fill="toself", opacity=.55,
                                                  name=str(r["display_name"] or r["player_name"]),
                                                  line=dict(color=cols[i])))
                fig.update_layout(height=380, title="Projected Championship percentile", margin=dict(t=40, b=10),
                                  polar=dict(radialaxis=dict(range=[0, 100], showticklabels=False)),
                                  legend=dict(orientation="h", y=-0.15))
                plot(fig, key=f"sc_radar_{role}")

        # ---- why each selected player stands out ---------------------------------------------------------
        st.caption("Select rows in the watchlist to compare up to three players above and read why below.")
        for _, r in picked.head(3).iterrows():
            rs = S.reasons(r, w, med, top=4)
            name = r["display_name"] or r["player_name"]
            with st.container(border=True):
                a1, a2 = st.columns([3, 1])
                a1.markdown(f"**{esc(name)}**, {int(r['age_now']) if pd.notna(r['age_now']) else '?'} · "
                            f"{esc(r['team'])} · {esc(r['league'])} {esc(r['season'])} · {int(r['minutes']):,} min"
                            + (f" · contract to {esc(r['contract_expires'])}" if pd.notna(r.get('contract_expires'))
                               else ""))
                a1.markdown(f"Match **{r['match']:.0f}** · trust {r['reliability']:.0%} of the weight rests on "
                            f"High or Medium confidence"
                            + (f" · {r['vs_rifc']:+.0f} vs RIFC's current {role.lower()}s" if pd.notna(r['vs_rifc'])
                               else "")
                            + (f" · similarity {r['similarity']:.0f}" if pd.notna(r.get('similarity')) else ""))
                if rs["strengths"]:
                    a1.markdown("**Stands out**\n" + "\n".join(f"- {esc(x)}" for x in rs["strengths"]))
                if rs["gaps"]:
                    a1.markdown("**Below the brief**\n" + "\n".join(f"- {esc(x)}" for x in rs["gaps"]))
                if rs["missing"]:
                    a1.caption("No projection for: " + ", ".join(rs["missing"]) + ".")
                if rs["low"]:
                    a1.caption("Low confidence (rough): " + ", ".join(rs["low"]) + ".")
                # bars: percentile per quality with RIFC median marker
                mets = [m for m in sorted(w, key=lambda k: -w[k]) if pd.notna(r.get(f"{m}_pctl"))][:8]
                if mets:
                    fig = go.Figure(go.Bar(
                        y=[LABEL[m] for m in mets], x=[r[f"{m}_pctl"] for m in mets], orientation="h",
                        marker_color=[CAND if r[f"{m}_conf"] in ("High", "Medium") else FAINT for m in mets],
                        hovertemplate="%{y}: %{x:.0f}th percentile<extra></extra>"))
                    mm = [m for m in mets if m in med]
                    if mm:
                        fig.add_trace(go.Scatter(y=[LABEL[m] for m in mm], x=[med[m] for m in mm], mode="markers",
                                                 marker=dict(symbol="line-ns", size=18, color=RIFC,
                                                             line=dict(width=3, color=RIFC)),
                                                 name="RIFC median", hovertemplate="RIFC median %{x:.0f}<extra></extra>"))
                    fig.update_layout(height=60 + 28 * len(mets), xaxis=dict(range=[0, 100], title=None),
                                      yaxis=dict(autorange="reversed"), showlegend=False, margin=dict(t=6, b=6, l=6))
                    with a2:
                        plot(fig, key=f"sc_bar_{role}_{r['uid']}")
                        st.caption("Gold: High/Medium confidence. Grey: low. Teal line: RIFC median.")
                b1, b2 = a1.columns(2)
                if b1.button("Open profile", key=f"sc_open_{role}_{r['uid']}"):
                    open_profile(r["uid"], r.get("rec_key"))
                if r["uid"] in sl_keys:
                    b2.caption("On the shortlist.")
                elif b2.button("Add to shortlist", key=f"sc_add_{role}_{r['uid']}", type="primary"):
                    R.shortlist_add(r["uid"], role, f"Scout search: {brief.text[:180]}")
                    st.toast(f"{name} added to the shortlist.")
                    st.rerun()

banner("Projections, not certainties. Match is only as good as the projections under it: check Trust, the "
       "confidence notes and the player's profile before acting.", "exp")
