"""Scout Search (brief reader, scoring, shortlist learning) and StatsBomb player import mapping."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import scout as S  # noqa: E402
from engine.ingest import ImportOptions, auto_map, build_player_rows, looks_statsbomb  # noqa: E402
from engine.schema import METRICS  # noqa: E402

LEAGUES = ["MLS Next Pro", "USL Championship", "USL League One"]


# ---------------------------------------------------------------------------
# Reader
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text,role", [
    ("A left footed ball-winning 6 under 25", "Central or defensive midfielder"),
    ("our 9 is leaving", "Center forward"),
    ("need a number 10", "Attacking midfielder"),
    ("creative winger", "Winger"),
    ("attacking full back", "Fullback"),
    ("aerially dominant centre-back", "Center back"),
])
def test_roles(text, role):
    assert role in S.parse(text, LEAGUES).roles


@pytest.mark.parametrize("text", ["top 10 percent", "8 goals a season", "over 6 feet", "under 25", "1500+ minutes",
                                  "6'2 centre back"])
def test_numbers_that_are_not_shirt_numbers(text):
    roles = S.parse(text, LEAGUES).roles
    assert "Central or defensive midfielder" not in roles and "Attacking midfielder" not in roles \
        and "Winger" not in roles


def test_ages_minutes_foot_height():
    b = S.parse("left footed, under 25, 1500+ minutes, over 185cm", LEAGUES)
    assert (b.age_max, b.min_minutes, b.foot, b.height_min) == (24, 1500, "left", 185.0)
    assert S.parse("U23 striker", LEAGUES).age_max == 23
    b = S.parse("age 22-27", LEAGUES)
    assert (b.age_min, b.age_max) == (22, 27)
    assert S.parse("tall cb over 6'2", LEAGUES).height_min == 188
    b = S.parse("a young winger", LEAGUES)
    assert b.age_max == 23 and any("Young" in n for n in b.notes)


def test_leagues_and_exclusion():
    assert set(S.parse("from League One or Next Pro", LEAGUES).leagues) == {"USL League One", "MLS Next Pro"}
    assert S.parse("a 9, not from the Championship", LEAGUES).leagues == ["MLS Next Pro", "USL League One"]
    assert S.parse("a winger", LEAGUES).leagues == []


def test_phrases_to_metrics_and_proxy_notes():
    b = S.parse("ball-winning 6 who is secure in possession and presses", LEAGUES)
    assert b.weights["def_duels_won"] == 1 and b.weights["pass_pct"] == 1 and b.weights["recoveries"] == 1
    assert any("no pressure counts" in n for n in b.notes)
    b = S.parse("quick winger", LEAGUES)
    assert any("Pace is not in the data" in n for n in b.notes)


def test_like_player():
    b = S.parse("a centre back like K. Yao but younger", LEAGUES)
    assert b.like == "K. Yao" and b.younger_than_like
    assert S.parse("replacement for M. Ybarra", LEAGUES).like == "M. Ybarra"


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------
def _pool(rows):
    """rows: list of dicts with xa/key_passes percentiles and confidences."""
    base = []
    for i, r in enumerate(rows):
        d = {"uid": f"u{i}", "role": "Winger", "player_name": f"P{i}", "display_name": f"P{i}", "team": "X",
             "league": "USL League One", "season": "2026", "minutes": 2000, "age_now": 22}
        for m in METRICS:
            d[f"{m}_pctl"], d[f"{m}_conf"], d[f"{m}_status"] = np.nan, "None", "not available"
        for m, (p, c, s) in r.items():
            d[f"{m}_pctl"], d[f"{m}_conf"], d[f"{m}_status"] = p, c, s
        base.append(d)
    return pd.DataFrame(base)


def test_low_confidence_cannot_top_the_list_alone():
    a = _pool([
        {"xa": (95, "Low", "unvalidated"), "key_passes": (95, "Low", "unvalidated")},
        {"xa": (85, "High", "validated"), "key_passes": (85, "High", "validated")},
    ])
    sc = S.score(a, {"xa": 1, "key_passes": 1})
    assert sc.loc[1, "match"] > sc.loc[0, "match"]
    assert sc.loc[0, "reliability"] < 0.5 <= sc.loc[1, "reliability"]
    assert sc.loc[0, "raw_score"] == pytest.approx(95)


def test_missing_metrics_lower_coverage_and_match():
    a = _pool([{"xa": (90, "High", "validated")},
               {"xa": (90, "High", "validated"), "key_passes": (90, "High", "validated")}])
    sc = S.score(a, {"xa": 1, "key_passes": 1})
    assert sc.loc[0, "coverage"] == 0.5 and sc.loc[1, "coverage"] == 1
    assert sc.loc[1, "match"] > sc.loc[0, "match"]


def test_vs_rifc_and_similarity():
    a = _pool([{"xa": (80, "High", "validated"), "key_passes": (40, "High", "validated"),
                "goals": (50, "High", "validated")},
               {"xa": (20, "High", "validated"), "key_passes": (90, "High", "validated"),
                "goals": (50, "High", "validated")}])
    sc = S.score(a, {"xa": 1}, rifc_med={"xa": 50})
    assert sc.loc[0, "vs_rifc"] == pytest.approx(30) and sc.loc[1, "vs_rifc"] == pytest.approx(-30)
    target = pd.Series({"xa_pctl": 78, "key_passes_pctl": 42, "goals_pctl": 50})
    sim = S.score(a, {}, like_row=target, like_metrics=["xa", "key_passes", "goals"])
    assert sim.loc[0, "similarity"] > 90 > sim.loc[1, "similarity"]
    assert sim.loc[0, "match"] == sim.loc[0, "similarity"]


def test_reasons_wording():
    a = _pool([{"xa": (92, "High", "validated"), "key_passes": (20, "Low", "validated")}])
    sc = S.score(a, {"xa": 1, "key_passes": 1}, rifc_med={"xa": 50})
    r = S.reasons(sc.iloc[0], {"xa": 1, "key_passes": 1}, {"xa": 50})
    assert r["strengths"][0].startswith("Expected assists (xA): projected 92nd percentile")
    assert "+42 vs RIFC" in r["strengths"][0]
    assert r["gaps"] and "low confidence" in r["gaps"][0]
    assert S.why(r).startswith("Stands out: expected assists")


def test_learn_from_shortlist_needs_enough_players():
    rows = []
    for i in range(40):
        rows.append({"xa": (90 if i < 4 else 40, "High", "validated"),
                     "goals": (50, "High", "validated")})
    T = _pool(rows)
    T["position_group"], T["season_start"] = "W", 2026.2
    few = S.learn_from_shortlist(T, ["u0", "u1"], "Winger")
    assert few["weights"] == {} and "at least 3" in few["message"]
    res = S.learn_from_shortlist(T, ["u0", "u1", "u2", "u3"], "Winger")
    assert list(res["weights"]) == ["xa"] and res["gaps"]["xa"] == pytest.approx(50)
    assert "hint, not a model" in res["message"]


# ---------------------------------------------------------------------------
# StatsBomb player season import
# ---------------------------------------------------------------------------
SB_IQ = ["Player", "Team", "Competition", "Season", "Primary Position", "Age", "Minutes", "NP Goals", "NP xG",
         "xG Assisted", "Shots", "Key Passes", "Successful Dribbles", "Passing%", "PAdj Tackles", "Tackles",
         "Interceptions", "Aerial Wins", "Aerial Win%", "Ball Recoveries", "OBV", "Deep Progressions"]


def test_statsbomb_detected_and_mapped_as_per90():
    assert looks_statsbomb(SB_IQ)
    assert not looks_statsbomb(["Player", "Team within selected timeframe", "Minutes played", "Goals", "xG"])
    m = {c.source: (c.target, c.unit) for c in auto_map(SB_IQ, "player_season", "StatsBomb")}
    assert m["Shots"] == ("shots", "p90") and m["NP xG"] == ("npxg", "p90") and m["xG Assisted"] == ("xa", "p90")
    assert m["Passing%"] == ("pass_pct", "pct") and m["Aerial Win%"] == ("aerial_win_pct", "pct")
    for unmapped in ("PAdj Tackles", "OBV", "Deep Progressions"):
        assert m[unmapped][0] == "(ignore)"
    # API style keys, provider left unset: recognised from the headers
    api = ["player_name", "team_name", "competition_name", "season_name", "primary_position",
           "player_season_minutes", "player_season_np_xg_90", "player_season_obv_90", "player_season_passing_ratio"]
    m = {c.source: (c.target, c.unit) for c in auto_map(api, "player_season")}
    assert m["player_season_np_xg_90"] == ("npxg", "p90") and m["player_season_passing_ratio"][0] == "pass_pct"


def test_statsbomb_rows_keep_per90_and_scale_ratios():
    df = pd.DataFrame({"player_name": ["A Test", "B Test"], "team_name": ["Club", "Club"],
                       "competition_name": ["USL League One"] * 2, "season_name": ["2025"] * 2,
                       "primary_position": ["Centre Forward", "Left Back"], "player_season_minutes": [1800, 900],
                       "player_season_np_xg_90": [0.40, 0.05], "player_season_passing_ratio": [0.71, 0.82],
                       "player_season_obv_90": [0.1, 0.2]})
    maps = auto_map(list(df.columns), "player_season", "StatsBomb")
    res = build_player_rows(df, maps, ImportOptions(provider="StatsBomb"))
    f = res.frame
    assert f["npxg_p90"].tolist() == pytest.approx([0.40, 0.05])
    assert f["npxg_total"].tolist() == pytest.approx([8.0, 0.5])            # per 90 x minutes / 90
    assert f["pass_pct_p90"].tolist() == pytest.approx([71.0, 82.0])        # 0-1 ratio stored as %
    assert (f["provider"] == "StatsBomb").all()


# ---------------------------------------------------------------------------
# Optional Claude reader (API faked: no network, no key)
# ---------------------------------------------------------------------------
def test_ai_parse_request_and_reply(monkeypatch):
    anthropic = pytest.importorskip("anthropic")
    import json
    from types import SimpleNamespace
    sent = {}

    class Fake:
        def __init__(self, **kw):
            sent["client"] = kw
            self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

        def _create(self, **kw):
            sent["req"] = kw
            out = {"roles": ["Winger"], "leagues": ["USL League One"], "age_min": None, "age_max": 23,
                   "min_minutes": 900, "foot": "left", "height_min_cm": None, "like_player": None,
                   "weights": [{"metric": "xa", "weight": 1.0}, {"metric": "succ_dribbles", "weight": 0.7},
                               {"metric": "not_a_metric", "weight": 1.0}],
                   "notes": ["Pace is not measured; used ball carrying as a proxy."]}
            return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(out))])

    monkeypatch.setattr(anthropic, "Anthropic", Fake)
    b = S.ai_parse("quick left footed creative winger from League One, U23", LEAGUES, "sk-test")
    req = sent["req"]
    assert req["model"] == "claude-opus-5-5" and req["fallbacks"] == "default"
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["messages"] == [{"role": "user", "content": "quick left footed creative winger from League One, U23"}]
    assert "Player" not in json.dumps(req["system"])          # no player data goes out, only the metric list
    assert sent["client"]["api_key"] == "sk-test"
    assert (b.source, b.roles, b.leagues, b.age_max, b.foot) == ("ai", ["Winger"], ["USL League One"], 23, "left")
    assert b.weights == {"xa": 1.0, "succ_dribbles": 0.7}


def test_ai_parse_refusal_raises(monkeypatch):
    anthropic = pytest.importorskip("anthropic")
    from types import SimpleNamespace

    class Fake:
        def __init__(self, **kw):
            self.beta = SimpleNamespace(messages=SimpleNamespace(
                create=lambda **k: SimpleNamespace(stop_reason="refusal", content=[])))
    monkeypatch.setattr(anthropic, "Anthropic", Fake)
    with pytest.raises(RuntimeError):
        S.ai_parse("anything", LEAGUES, "sk-test")
