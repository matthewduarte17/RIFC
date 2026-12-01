"""Scout Search: describe what you are looking for, get a ranked watchlist with the reasons.

How it works
* A brief ("a left footed ball-winning 6 under 25 from League One") is read into structured criteria: roles, ages,
  leagues, minutes, foot, height, and weighted metrics. The built-in reader is offline. An optional Claude reading
  (when an Anthropic API key is given) sends only the typed request and the list of metric names, never player data.
* Every candidate is scored on the same neutral Championship projections as Recruitment Discovery (the translation
  model, one latest eligible season per player). A metric's percentile is against Championship players in that role.
* Scores are shrunk towards 50 when the projections behind them are low confidence, so a thin, unvalidated number
  cannot top the list on its own. Reliability is shown next to every score.
* "Upgrade over RIFC" compares the candidate with RIFC's current players in the role on the same metrics.

Nothing here changes a projection, the model or the shortlist; the page decides what to save.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from .schema import METRICS, USLC

ROLE_GROUPS = {"Center forward": ["ST"], "Winger": ["W"], "Attacking midfielder": ["AM"],
               "Central or defensive midfielder": ["CM", "DM"], "Fullback": ["FB"], "Center back": ["CB"]}
ROLE_METRICS = {
    "Center forward": ["goals", "np_goals", "xg", "shots", "assists", "xa", "succ_dribbles", "aerials_won",
                       "aerial_win_pct", "touches_att_box"],
    "Winger": ["goals", "xg", "assists", "xa", "prog_carries", "succ_dribbles", "key_passes", "passes_to_box",
               "touches_att_box", "final_third_entries"],
    "Attacking midfielder": ["key_passes", "xa", "passes_to_box", "prog_passes", "prog_carries", "goal_contributions",
                             "xg", "final_third_entries"],
    "Central or defensive midfielder": ["prog_passes", "final_third_entries", "pass_pct", "interceptions",
                                        "succ_def_actions", "def_duels_won", "def_duel_win_pct", "aerials_won"],
    "Fullback": ["prog_passes", "prog_carries", "crosses", "accurate_crosses", "key_passes", "xa", "def_duels_won",
                 "def_duel_win_pct", "interceptions", "succ_def_actions"],
    "Center back": ["aerials_won", "aerial_win_pct", "def_duels_won", "def_duel_win_pct", "prog_passes", "pass_pct",
                    "interceptions", "succ_def_actions"],
}

# Confidence of a projected metric -> how much it counts (validated Low counts more than unvalidated Low)
CONF_WEIGHT = {"High": 1.0, "Medium": 0.85, "Low": 0.55, "None": 0.0}
UNVALIDATED_LOW = 0.35


# ---------------------------------------------------------------------------
# The brief
# ---------------------------------------------------------------------------
@dataclass
class Brief:
    text: str = ""
    roles: list = field(default_factory=list)
    leagues: list = field(default_factory=list)          # empty: every league
    age_min: int | None = None
    age_max: int | None = None
    min_minutes: int = 900
    weights: dict = field(default_factory=dict)          # metric -> weight (0..1)
    foot: str | None = None                              # "left" / "right"
    height_min: float | None = None                      # cm
    like: str | None = None                              # a player's name, as typed
    younger_than_like: bool = False                      # "like X but younger"
    include_rifc: bool = False
    notes: list = field(default_factory=list)            # how the request was read, proxies, ignored words
    source: str = "offline"

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @staticmethod
    def from_json(s: str) -> "Brief":
        return Brief(**json.loads(s))


# ---------------------------------------------------------------------------
# Offline reader
# ---------------------------------------------------------------------------
_ROLE_WORDS = [
    # (pattern, role)  checked in order; several roles can match
    (r"\b(striker|centre[- ]forward|center[- ]forward|no\.? ?9|number 9|target (man|forward)|poacher|cf|st)\b"
     r"|\b(a|an|the|our) 9\b", "Center forward"),
    (r"\b(winger|wide (player|forward|attacker)|inverted winger|wide man|wingers)\b|\b(a|an|the|our) (7|11)\b",
     "Winger"),
    (r"\b(attacking mid(fielder)?|no\.? ?10|number 10|playmaker|cam|am)\b|\b(a|an|the|our) 10\b",
     "Attacking midfielder"),
    (r"\b(defensive mid(fielder)?|holding mid(fielder)?|central mid(fielder)?|midfielder|pivot|anchor|"
     r"box[- ]to[- ]box|dm|cdm|cm|regista|destroyer)\b|\b(a|an|the|our) (6|8)\b", "Central or defensive midfielder"),
    (r"\b(full[- ]?back|wing[- ]?back|left back|right back|lb|rb|lwb|rwb|fullbacks)\b", "Fullback"),
    (r"\b(centre[- ]back|center[- ]back|central defender|cb|centre[- ]half|center[- ]half|stopper|"
     r"centre[- ]backs|center[- ]backs)\b", "Center back"),
]

# Scouting language -> metrics. Weights: 1 = what the phrase is about, lower = supporting evidence.
LEXICON: list[tuple[str, dict, str | None]] = [
    (r"goal ?scor|finisher|clinical|goal threat|scores goals|goals\b", {"np_goals": 1, "goals": .6, "xg": .8}, None),
    (r"box presence|poacher|in the box|penalty area", {"touches_att_box": 1, "xg": 1, "shots": .5}, None),
    (r"shot volume|shooter|shoots", {"shots": 1, "xg": .5}, None),
    (r"\bxg\b|expected goals|chance quality|gets into (good )?positions", {"xg": 1, "npxg": .8}, None),
    (r"creat|chance creat|playmak|final ball|assist|\bxa\b|key pass",
     {"xa": 1, "key_passes": 1, "assists": .6, "passes_to_box": .6}, None),
    (r"line[- ]?break|progressive pass|progress(es|ing)? the ball|ball progress|switch(es)? play|deep[- ]lying|regista",
     {"prog_passes": 1, "final_third_entries": .8, "pass_pct": .4}, None),
    (r"progressive|progressor|progression", {"prog_passes": .8, "prog_carries": .8, "final_third_entries": .6}, None),
    (r"carr(y|ies|ier|ying)|drive[sn]? forward|runs with the ball",
     {"prog_carries": 1, "succ_dribbles": .5}, None),
    (r"dribbl|1v1|one[- ]v[- ]one|take[- ]?on|beats? (his|a|their) man|flair",
     {"succ_dribbles": 1, "prog_carries": .5}, None),
    (r"cross(er|es|ing)?\b|delivery|whip", {"accurate_crosses": 1, "crosses": .5, "xa": .4}, None),
    (r"ball[- ]?win|destroyer|tackl|combative|aggressive|duel winner|wins the ball",
     {"def_duels_won": 1, "tackles": .8, "succ_def_actions": .7, "def_duel_win_pct": .5}, None),
    (r"reads? the game|intercept|anticipat|positional(ly)? (sense|good|aware)",
     {"interceptions": 1, "recoveries": .6}, None),
    (r"aerial|in the air|header|heading|dominant in the box|tall",
     {"aerials_won": 1, "aerial_win_pct": 1}, None),
    (r"press(ing|es|er)?\b|counter[- ]?press|work rate|high energy|engine\b|recover",
     {"recoveries": 1, "def_duels_won": .5, "tackles": .5},
     "Pressing is read from ball recoveries, tackles and duels won: the data has no pressure counts."),
    (r"secure in possession|press[- ]resistant|tidy|retain|keeps? the ball|composed|pass(ing)? accura|ball[- ]playing|"
     r"(comfortable|good|calm) (on|with) the ball|distribution",
     {"pass_pct": 1, "prog_passes": .4},
     None),
    (r"defensiv(e|ely) (solid|strong|reliable)|good defender|defends well|1v1 defend",
     {"def_duel_win_pct": 1, "def_duels_won": .8, "interceptions": .6}, None),
    (r"physical|strong|robust|duels?\b", {"def_duels_won": .8, "aerials_won": .6, "ground_duels_won": .8},
     "Physical presence is read from duels won: the data has no physical or speed numbers."),
    (r"\bfast\b|pace|quick|rapid|speed|athletic",
     {"prog_carries": .6, "succ_dribbles": .4},
     "Pace is not in the data. Read as ball carrying, which only partly reflects speed."),
    (r"overlap|attacking full ?back|attacking wing ?back|gets forward",
     {"prog_carries": .8, "accurate_crosses": .8, "xa": .6, "final_third_entries": .5}, None),
]

_LEAGUE_WORDS = {
    "USL League One": r"\b(usl ?l?1|league one|usl one|l1)\b",
    "MLS Next Pro": r"\b(next ?pro|mls ?np|mlsnp|mls next pro|mls 2|mls ii)\b",
    "USL Championship": r"\b(championship|uslc|usl c\b|usl championship)\b",
}

_SHIRT = {"6": "Central or defensive midfielder", "8": "Central or defensive midfielder", "9": "Center forward",
          "10": "Attacking midfielder", "7": "Winger", "11": "Winger"}
_NOT_SHIRT_BEFORE = {"under", "over", "age", "aged", "top", "than", "u", "of", "last", "first", "past", "within", "least",
                     "most", "about", "around", "x", "max", "min"}


def _shirt_roles(t: str) -> list[str]:
    """'a ball-winning 6', 'our 9', 'number 10': shirt numbers as roles, not when the number is an age, a height,
    a count or part of a range."""
    out = []
    for m in re.finditer(r"(?<![\d'.\-])\b(6|7|8|9|10|11)\b(?!\s*(?:'|ft|foot|feet|cm|min|minutes|\+|%|games|apps|"
                         r"goals|years|yrs|seasons|-\s*\d|to\s+\d|or\s+\d))", t):
        before = t[:m.start()].split()[-1:] or [""]
        if before[0].strip(",.") in _NOT_SHIRT_BEFORE:
            continue
        role = _SHIRT[m[1]]
        if role not in out:
            out.append(role)
    return out


_NAME = r"([A-ZÀ-Ý][\w'\.\-À-ÿ]+(?:\s+[A-ZÀ-Ý][\w'\.\-À-ÿ]+){0,3})"


def _ages(t: str, b: Brief):
    m = re.search(r"\b(?:age[sd]?\s*)?(\d{2})\s*(?:-|to|–)\s*(\d{2})\b(?!\s*(?:min|cm|%))", t)
    if m and 15 <= int(m[1]) < int(m[2]) <= 40:
        b.age_min, b.age_max = int(m[1]), int(m[2])
    m = re.search(r"\b(under|younger than|below|less than|u|max(?:imum)? age|up to)\s?-?(\d{2})\b", t)
    if m and 15 <= int(m[2]) <= 40:
        strict = m[1] in ("under", "younger than", "below", "less than")      # "under 24" means 23 or younger
        b.age_max = int(m[2]) - (1 if strict else 0)                           # "U23", "up to 25" include the age
    m = re.search(r"\b(?:over|older than|above|at least|min(?:imum)? age)\s(\d{2})\b(?!\s*(?:min|cm|%|games|apps))", t)
    if m and 15 <= int(m[1]) <= 40:
        b.age_min = int(m[1]) + (1 if ("over" in m[0] or "older" in m[0] or "above" in m[0]) else 0)
    if b.age_max is None and re.search(r"\b(young|youngster|prospect|upside|development)\b", t):
        b.age_max = 23
        b.notes.append("'Young' read as 23 or under.")
    if b.age_min is None and re.search(r"\b(experienced|veteran|proven)\b", t):
        b.age_min = 26
        b.notes.append("'Experienced' read as 26 or over.")


def _minutes(t: str, b: Brief):
    m = re.search(r"(\d{3,4})\s*\+?\s*(?:min|mins|minutes)", t)
    if m:
        b.min_minutes = int(m[1])
    elif re.search(r"\b(regular starter|nailed on|starter|ever ?present|reliable availability)\b", t):
        b.min_minutes = 1500
        b.notes.append("'Starter' read as 1,500 or more minutes in his latest season.")


def parse(text: str, leagues_available: list[str], player_names: list[str] | None = None) -> Brief:
    """Offline reading of a scouting brief. Every interpretation is written to Brief.notes."""
    b = Brief(text=text)
    t = " " + text.lower().replace("’", "'") + " "
    for pat, role in _ROLE_WORDS:
        if re.search(pat, t) and role not in b.roles:
            b.roles.append(role)
    for role in _shirt_roles(t):
        if role not in b.roles:
            b.roles.append(role)
    for lg, pat in _LEAGUE_WORDS.items():
        if re.search(pat, t) and lg in leagues_available:
            b.leagues.append(lg)
    for lg in leagues_available:                          # any other league named in full
        if lg.lower() in t and lg not in b.leagues:
            b.leagues.append(lg)
    if re.search(r"\b(not|outside|excluding|except|outside of|no)\s+(from\s+|in\s+)?(the\s+)?(usl\s+)?"
                 r"(championship|uslc)\b", t):
        b.leagues = [x for x in ([y for y in b.leagues if y != USLC] or leagues_available) if x != USLC]
    _ages(t, b)
    _minutes(t, b)
    if re.search(r"\bleft[- ]?(footed|foot|sided)\b", t):
        b.foot = "left"
    elif re.search(r"\bright[- ]?(footed|foot|sided)\b", t):
        b.foot = "right"
    m = re.search(r"\b(1[6-9]\d|20\d)\s*cm\b", t)
    if m:
        b.height_min = float(m[1])
    else:
        m = re.search(r"\b([56])\s*(?:'|ft|foot|feet)\s*(\d{1,2})?", t)
        if m:
            b.height_min = round((int(m[1]) * 12 + int(m[2] or 0)) * 2.54)
        elif re.search(r"\btall\b", t):
            b.height_min = 185.0
            b.notes.append("'Tall' read as 185 cm or more.")
    m = re.search(r"\b(?:like|similar to|replace(?:ment for)?|in the mould of|a younger|another)\s+" + _NAME, text)
    if m:
        b.like = m[1].strip()
        b.younger_than_like = bool(re.search(r"\byounger\b", t))
    w: dict[str, float] = {}
    for pat, metrics, note in LEXICON:
        if re.search(pat, t):
            for k, v in metrics.items():
                w[k] = max(w.get(k, 0), float(v))
            if note and note not in b.notes:
                b.notes.append(note)
    for k, meta in METRICS.items():                      # a metric named directly
        lab = meta.label.lower().split(" (")[0]
        if len(lab) > 4 and lab in t:
            w[k] = 1.0
    b.weights = w
    if re.search(r"\b(include|including|and) (our|rifc|rhode island)\b", t):
        b.include_rifc = True
    return b


def default_weights(roles: list[str]) -> dict:
    """When a brief names a role but no qualities: the role's standard metrics, equally weighted."""
    w = {}
    for r in roles:
        for m in ROLE_METRICS.get(r, []):
            w[m] = 1.0
    return w


# ---------------------------------------------------------------------------
# Optional Claude reading (only the request text and the metric names are sent)
# ---------------------------------------------------------------------------
AI_MODEL = "claude-opus-5-5"


def ai_parse(text: str, leagues_available: list[str], api_key: str) -> Brief:
    """Read a free-form brief with Claude into the same Brief. Raises on any failure; the caller falls back to the
    offline reader. Needs the 'anthropic' package and an API key (separate from a Claude subscription)."""
    import anthropic

    metric_keys = list(METRICS)
    schema = {
        "type": "object",
        "properties": {
            "roles": {"type": "array", "items": {"type": "string", "enum": list(ROLE_GROUPS)}},
            "leagues": {"type": "array", "items": {"type": "string", "enum": list(leagues_available)}},
            "age_min": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
            "age_max": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
            "min_minutes": {"type": "integer"},
            "foot": {"anyOf": [{"type": "string", "enum": ["left", "right"]}, {"type": "null"}]},
            "height_min_cm": {"anyOf": [{"type": "number"}, {"type": "null"}]},
            "like_player": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "weights": {"type": "array", "items": {
                "type": "object",
                "properties": {"metric": {"type": "string", "enum": metric_keys},
                               "weight": {"type": "number"}},
                "required": ["metric", "weight"], "additionalProperties": False}},
            "notes": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["roles", "leagues", "age_min", "age_max", "min_minutes", "foot", "height_min_cm",
                     "like_player", "weights", "notes"],
        "additionalProperties": False,
    }
    catalog = "\n".join(f"- {k}: {m.label} ({m.group}, {'percentage' if m.kind == 'pct' else 'per 90'})"
                        for k, m in METRICS.items())
    system = (
        "You turn a football (soccer) recruitment brief into search criteria for a player database of USL "
        "Championship, USL League One and MLS Next Pro players. Use only the metrics listed. Give each relevant "
        "metric a weight from 0.3 (supporting) to 1.0 (central to the request); include 3 to 8 metrics. Leave "
        "leagues empty unless the brief names leagues. Use null for anything not stated; min_minutes 900 unless the "
        "brief says otherwise. When a quality is not measured by any listed metric (pace, height, personality), "
        "say so in notes and use the closest proxies, naming them. Notes are short plain sentences.\n\n"
        f"Metrics:\n{catalog}")
    client = anthropic.Anthropic(api_key=api_key, timeout=60.0, max_retries=1)
    resp = client.beta.messages.create(
        model=AI_MODEL,
        max_tokens=4000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        system=system,
        messages=[{"role": "user", "content": text}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude declined to read this request.")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("Claude's reading was cut off.")
    raw = json.loads(next(blk.text for blk in resp.content if blk.type == "text"))
    b = Brief(text=text, source="ai")
    b.roles = [r for r in raw["roles"] if r in ROLE_GROUPS]
    b.leagues = [x for x in raw["leagues"] if x in leagues_available]
    b.age_min, b.age_max = raw["age_min"], raw["age_max"]
    b.min_minutes = int(raw["min_minutes"] or 900)
    b.foot = raw["foot"]
    b.height_min = raw["height_min_cm"]
    b.like = raw["like_player"]
    b.weights = {x["metric"]: float(min(1.0, max(0.1, x["weight"]))) for x in raw["weights"] if x["metric"] in METRICS}
    b.notes = [str(n) for n in raw["notes"]][:8]
    return b


# ---------------------------------------------------------------------------
# Candidate pool and scoring
# ---------------------------------------------------------------------------
def _season_year(s) -> float:
    try:
        return float(s)
    except Exception:
        return np.nan


def pool(T: pd.DataFrame, players: pd.DataFrame, b: Brief, roles: list[str], recent_seasons: int = 2) -> pd.DataFrame:
    """One row per player: his latest record in the role with at least the brief's minutes, from the last
    `recent_seasons` seasons in the data. Filters: leagues, age now, foot, height, RIFC."""
    groups = sorted({g for r in roles for g in ROLE_GROUPS[r]})
    a = T[T["position_group"].isin(groups) & (T["minutes"] >= b.min_minutes)]
    if a.empty:
        return a
    newest = np.floor(T["season_start"].max())
    a = a[np.floor(a["season_start"]) >= newest - (recent_seasons - 1)]
    a = a.sort_values(["season_start", "minutes"], ascending=[False, False]).drop_duplicates("uid")
    if b.leagues:
        a = a[a["league"].isin(b.leagues)]
    p = players.set_index("uid")
    a = a.copy()
    by = a["uid"].map(p["birth_year"]) if "birth_year" in p else pd.Series(np.nan, index=a.index)
    a["age_now"] = np.where(by.notna(), newest - by, a["age_at_season"] + (newest - np.floor(a["season_start"])))
    a["foot"] = a["uid"].map(p["foot"]) if "foot" in p else None
    a["height_cm"] = a["uid"].map(p["height_cm"]) if "height_cm" in p else np.nan
    a["rifc_now"] = a["uid"].map(p["is_rifc_now"]).fillna(False).astype(bool) if "is_rifc_now" in p else a["is_rifc"]
    a["role"] = a["position_group"].map({g: r for r, gs in ROLE_GROUPS.items() for g in gs})
    if b.age_min is not None:
        a = a[a["age_now"] >= b.age_min]
    if b.age_max is not None:
        a = a[a["age_now"] <= b.age_max]
    if b.foot:
        a = a[a["foot"].fillna("").isin([b.foot, "both"])]
    if b.height_min:
        a = a[a["height_cm"] >= b.height_min]
    if not b.include_rifc:
        a = a[~a["rifc_now"] & ~a["is_rifc"]]
    return a


def _metric_cols(a: pd.DataFrame, m: str):
    p = a[f"{m}_pctl"].astype(float).to_numpy()
    conf = a[f"{m}_conf"].astype(str).to_numpy()
    status = a[f"{m}_status"].astype(str).to_numpy()
    cw = np.array([CONF_WEIGHT.get(c, 0.0) for c in conf])
    cw = np.where((conf == "Low") & (status == "unvalidated"), UNVALIDATED_LOW, cw)
    cw = np.where(np.isnan(p), 0.0, cw)
    return p, cw


def rifc_reference(T: pd.DataFrame, role: str, min_minutes: int = 450) -> pd.DataFrame:
    """RIFC's players in the role in the latest Championship season, with their actual Championship percentiles."""
    groups = ROLE_GROUPS[role]
    r = T[T["is_rifc"] & T["position_group"].isin(groups) & (T["league"] == USLC) & (T["minutes"] >= min_minutes)]
    if r.empty:
        return r
    latest = r["season_start"].max()
    return r[r["season_start"] == latest]


def rifc_medians(T: pd.DataFrame, role: str, metrics) -> dict:
    r = rifc_reference(T, role)
    out = {}
    for m in metrics:
        col = f"{m}_now_pctl_uslc"
        if not r.empty and col in r and r[col].notna().any():
            out[m] = float(r[col].median())
    return out


def rifc_needs(T: pd.DataFrame, role: str, threshold: float = 40.0) -> dict:
    """Role metrics where RIFC's current players sit below the Championship 40th percentile (median of them)."""
    med = rifc_medians(T, role, ROLE_METRICS[role])
    return {m: v for m, v in med.items() if v < threshold}


def find_like(T: pd.DataFrame, players: pd.DataFrame, name: str) -> pd.Series | None:
    """The player a brief refers to ('like K. Yao', 'replacement for Ybarra'): best name match, his latest record."""
    from difflib import SequenceMatcher

    from .normalize import norm_name
    q = norm_name(name)
    if not q:
        return None
    cand = players[["uid", "display_name"]].dropna().copy()
    cand["n"] = cand["display_name"].map(norm_name)
    last = q.split()[-1]

    def sim(n):
        s = SequenceMatcher(None, q, n).ratio()
        if n.split() and n.split()[-1] == last:
            s += 0.3
        return s
    cand["s"] = cand["n"].map(sim)
    best = cand.sort_values("s", ascending=False).head(1)
    if best.empty or best["s"].iloc[0] < 0.75:
        return None
    rows = T[T["uid"] == best["uid"].iloc[0]].sort_values(["season_start", "minutes"], ascending=False)
    return None if rows.empty else rows.iloc[0]


def score(a: pd.DataFrame, weights: dict, like_row: pd.Series | None = None, like_metrics: list | None = None,
          rifc_med: dict | None = None) -> pd.DataFrame:
    """Adds match (0-100), raw_score, reliability (0-1), coverage, similarity, vs_rifc to the pool."""
    a = a.copy()
    n = len(a)
    if n == 0:
        return a.assign(match=[], raw_score=[], reliability=[], coverage=[], similarity=[], vs_rifc=[])
    num = np.zeros(n)
    den = np.zeros(n)
    have = np.zeros(n)
    tot = sum(weights.values()) or 1.0
    vs_num = np.zeros(n)
    vs_den = np.zeros(n)
    for m, w in weights.items():
        if f"{m}_pctl" not in a:
            continue
        p, cw = _metric_cols(a, m)
        ok = cw > 0
        num += np.where(ok, w * cw * np.nan_to_num(p), 0)
        den += np.where(ok, w * cw, 0)
        have += np.where(ok, w, 0)
        if rifc_med and m in rifc_med:
            vs_num += np.where(ok, w * (np.nan_to_num(p) - rifc_med[m]), 0)
            vs_den += np.where(ok, w, 0)
    raw = np.where(den > 0, num / np.where(den > 0, den, 1), np.nan)
    reliability = np.where(have > 0, den / np.where(have > 0, have, 1), 0.0)
    coverage = have / tot
    match = 50 + (raw - 50) * (0.5 + 0.5 * reliability) * np.clip(coverage, 0, 1)
    a["raw_score"], a["reliability"], a["coverage"] = raw, reliability, coverage
    a["vs_rifc"] = np.where(vs_den > 0, vs_num / np.where(vs_den > 0, vs_den, 1), np.nan)
    a["similarity"] = np.nan
    if like_row is not None and like_metrics:
        diffs = np.zeros(n)
        cnt = np.zeros(n)
        for m in like_metrics:
            t = like_row.get(f"{m}_pctl")
            if t is None or pd.isna(t):
                continue
            p, cw = _metric_cols(a, m)
            ok = cw > 0
            diffs += np.where(ok, np.abs(np.nan_to_num(p) - float(t)), 0)
            cnt += ok
        sim = np.where(cnt >= max(3, len(like_metrics) // 2), 100 - diffs / np.where(cnt > 0, cnt, 1), np.nan)
        a["similarity"] = sim
        match = np.where(np.isnan(match), sim, np.where(np.isnan(sim), match, 0.5 * match + 0.5 * sim)) \
            if weights else sim
    a["match"] = match
    return a


def reasons(row: pd.Series, weights: dict, rifc_med: dict | None = None, top: int = 3) -> dict:
    """Plain language: strengths, gaps against the brief, and how far to trust the numbers."""
    items = []
    for m, w in weights.items():
        p = row.get(f"{m}_pctl")
        if p is None or pd.isna(p):
            continue
        items.append((m, w, float(p), str(row.get(f"{m}_conf")), str(row.get(f"{m}_status"))))
    strengths = sorted([x for x in items if x[2] >= 60], key=lambda x: -x[1] * x[2])[:top]
    gaps = sorted([x for x in items if x[2] < 35 and x[1] >= 0.6], key=lambda x: x[2])[:2]
    missing = [METRICS[m].label for m in weights if m in METRICS
               and (row.get(f"{m}_pctl") is None or pd.isna(row.get(f"{m}_pctl")))]
    low = [METRICS[x[0]].label for x in items if x[3] == "Low"]

    def line(x, kind):
        m, w, p, c, s = x
        txt = f"{METRICS[m].label}: projected {ordinal(p)} percentile of Championship {row['role'].lower()}s"
        if rifc_med and m in rifc_med:
            d = p - rifc_med[m]
            txt += f" ({'+' if d >= 0 else ''}{d:.0f} vs RIFC's current median)"
        return txt + (" · low confidence" if c == "Low" else "")
    return {"strengths": [line(x, "s") for x in strengths], "gaps": [line(x, "g") for x in gaps],
            "missing": missing, "low": low}


def ordinal(p: float) -> str:
    n = int(round(p))
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def why(r: dict) -> str:
    """The reasons only (no name), for a table column."""
    bits = []
    if r["strengths"]:
        bits.append("Stands out: " + ", ".join(x.split(":")[0].lower() for x in r["strengths"]))
    if r["gaps"]:
        bits.append("Below the brief: " + ", ".join(g.split(":")[0].lower() for g in r["gaps"]))
    if r["low"]:
        bits.append(f"{len(r['low'])} low confidence")
    return ". ".join(bits) + ("." if bits else "No clear strength on these qualities.")


def headline(row: pd.Series, r: dict) -> str:
    bits = [f"{row.get('display_name') or row['player_name']}, {int(row['age_now']) if pd.notna(row['age_now']) else '?'}"
            f", {row['team']} ({row['league']}, {row['season']}, {int(row['minutes']):,} min)"]
    if r["strengths"]:
        bits.append("Stands out: " + r["strengths"][0].split(":")[0].lower()
                    + ("" if len(r["strengths"]) == 1 else ", " + ", ".join(s.split(":")[0].lower()
                                                                          for s in r["strengths"][1:])))
    if r["gaps"]:
        bits.append("Below the brief: " + ", ".join(g.split(":")[0].lower() for g in r["gaps"]))
    return ". ".join(bits) + "."


# ---------------------------------------------------------------------------
# Learning from your shortlist
# ---------------------------------------------------------------------------
def learn_from_shortlist(T: pd.DataFrame, uids: list[str], role: str, min_players: int = 3,
                         min_gap: float = 8.0) -> dict:
    """Which of the role's metrics your shortlisted players share. Compares the median projected percentile of the
    shortlisted players in this role with the median of every eligible player in the role. Returns
    {"n": players used, "weights": {metric: weight}, "gaps": {metric: points above the pool}, "message": str}."""
    groups = ROLE_GROUPS[role]
    a = T[T["position_group"].isin(groups) & (T["minutes"] >= 450)]
    a = a.sort_values(["season_start", "minutes"], ascending=[False, False]).drop_duplicates("uid")
    mine = a[a["uid"].isin(uids)]
    n = len(mine)
    if n < min_players:
        return {"n": n, "weights": {}, "gaps": {},
                "message": f"{n} shortlisted {role.lower()}{'s' if n != 1 else ''} with data; at least {min_players} "
                           "are needed before a pattern means anything."}
    gaps = {}
    for m in ROLE_METRICS[role] + [x for x in METRICS if x not in ROLE_METRICS[role]]:
        c = f"{m}_pctl"
        if c not in a or mine[c].notna().sum() < min_players:
            continue
        g = float(mine[c].median() - a[c].median())
        if g >= min_gap:
            gaps[m] = g
    top = dict(sorted(gaps.items(), key=lambda kv: -kv[1])[:6])
    mx = max(top.values()) if top else 1
    w = {m: round(0.4 + 0.6 * v / mx, 2) for m, v in top.items()}
    msg = (f"From {n} shortlisted {role.lower()}s. " + (
        "They sit clearly above the pool on: " + ", ".join(f"{METRICS[m].label} (+{v:.0f})" for m, v in top.items())
        + "." if top else "No metric separates them clearly from the pool: your choices are not about one profile.")
        + (" With fewer than 8 players this is a hint, not a model." if n < 8 else ""))
    return {"n": n, "weights": w, "gaps": top, "message": msg}
