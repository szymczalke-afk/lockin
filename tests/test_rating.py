"""Rating tests on a real OP.GG snapshot (patch 16.24, jungle details).

Run:  .venv\\Scripts\\python -m pytest -s   (-s prints each draft's suggestions)
"""
import copy
import json
from pathlib import Path

import pytest

from app import config, rating
from app.rating import Draft
from app.sources.opgg import api_name, decode

FIX = Path(__file__).parent / "fixtures"
STATS = json.loads((FIX / "stats_snapshot.json").read_text(encoding="utf-8"))
CHAMPS = json.loads((FIX / "ddragon_snapshot.json").read_text(encoding="utf-8"))["champions"]
CFG = config.weights()
TAGS = config.champion_tags()
FAVS = ["LeeSin", "Viego", "Kindred"]


def run(d: Draft, favs=FAVS, stats=STATS):
    return rating.suggest(d, stats, CFG, TAGS, CHAMPS, favs)


def show(title, res):
    print(f"\n=== {title}")
    for group in ("favourites", "meta"):
        for s in res[group]:
            parts = " ".join(f"{k}={'-' if p['score'] is None else round(p['score'])}" for k, p in s["parts"].items())
            print(f"  {group[:4]} {s['name']:<14} {s['score']:>3}  {parts}  | {'; '.join(s['reasons'])}")


def all_ids(res):
    return [s["id"] for g in ("favourites", "meta") for s in res[g]]


# ---------- 5+ drafts ----------

def test_draft1_empty_uses_meta_only():
    res = run(Draft("jungle"))
    show("Draft 1: empty draft", res)
    for s in res["favourites"] + res["meta"]:
        p = s["parts"]
        assert p["matchup"]["note"] == "no lane opponent yet"
        assert p["synergy"]["note"] == "no allies yet"
        assert p["team_fit"]["score"] is None
        # Only meta has data, so after rescaling the score IS the meta score.
        assert s["score"] == round(p["meta"]["score"])
    scores = [s["score"] for s in res["meta"]]
    assert scores == sorted(scores, reverse=True)
    assert len(res["meta"]) == CFG["suggestions"]["meta_count"]


def test_draft2_enemy_lee_sin_matchup_from_real_data():
    d = Draft("jungle", enemies={"jungle": "LeeSin"}, bans=["Sion", "Lillia"])
    res = run(d)
    show("Draft 2: enemy Lee Sin jungle, Sion + Lillia banned", res)
    assert "LeeSin" not in all_ids(res) and "Sion" not in all_ids(res) and "Lillia" not in all_ids(res)
    viego = next(s for s in res["favourites"] if s["id"] == "Viego")
    play, win = STATS["details"]["jungle"]["Viego"]["matchups"]["LeeSin"]
    m = viego["parts"]["matchup"]
    assert m["score"] is not None
    assert (m["score"] > 50) == (win / play > 0.5)
    assert f"{100 * win / play:.1f}%" in m["note"]


def test_draft3_all_ad_team_wants_magic_damage():
    d = Draft("jungle", allies={"top": "Darius", "mid": "Zed", "adc": "Jinx"},
              enemies={"top": "Malphite", "jungle": "Graves"})
    res = run(d, favs=["Lillia", "LeeSin", "Diana"])
    show("Draft 3: allies Darius/Zed/Jinx (all AD)", res)
    by = {s["id"]: s for s in res["favourites"]}
    assert "Your team has no magic damage" in by["Lillia"]["parts"]["team_fit"]["note"]
    assert by["Lillia"]["parts"]["team_fit"]["score"] > 50
    assert by["LeeSin"]["parts"]["team_fit"]["score"] < 50  # full AD
    assert by["Lillia"]["parts"]["team_fit"]["score"] > by["LeeSin"]["parts"]["team_fit"]["score"]


def test_draft4_no_engage_team():
    d = Draft("jungle", allies={"mid": "Viktor", "adc": "Ezreal", "support": "Soraka"},
              enemies={"jungle": "Kayn", "mid": "Ahri"}, bans=["Zed", "Yasuo"])
    res = run(d, favs=["JarvanIV", "Kindred"])
    show("Draft 4: allies Viktor/Ezreal/Soraka (no frontline/engage)", res)
    by = {s["id"]: s for s in res["favourites"]}
    note = by["JarvanIV"]["parts"]["team_fit"]["note"]
    assert "no frontline" in note and "no engage" in note
    assert by["JarvanIV"]["parts"]["team_fit"]["score"] > by["Kindred"]["parts"]["team_fit"]["score"]


def test_draft5_full_draft_scores_valid_and_rescaled():
    d = Draft("jungle",
              allies={"top": "Aatrox", "mid": "Ahri", "adc": "Jhin", "support": "Nautilus"},
              enemies={"top": "Ornn", "jungle": "Viego", "mid": "Syndra", "adc": "Kaisa", "support": "Rakan"},
              bans=["Zed", "Yasuo", "Yone", "Smolder", "Ambessa", "Mel", "Aurora", "Skarner", "Rell", "Vayne"])
    res = run(d)
    show("Draft 5: full draft, 10 bans", res)
    taken = d.taken()
    w = CFG["weights"]
    for s in res["favourites"] + res["meta"]:
        assert s["id"] not in taken
        assert 0 <= s["score"] <= 100
        used = {k: p["score"] for k, p in s["parts"].items() if p["score"] is not None}
        expect = sum(w[k] * v for k, v in used.items()) / sum(w[k] for k in used)
        assert abs(expect - s["score"]) <= 0.6  # parts are rounded to 0.1
        assert 1 <= len(s["reasons"]) <= 2 or all(abs(v - 50) < CFG["min_reason_delta"] for v in used.values())


def test_draft6_missing_matchup_is_no_data_not_invented():
    # Malphite jungle (role rate < 10%) is in the meta list but has no fetched details.
    d = Draft("jungle", enemies={"jungle": "Graves"})
    r = rating.rate("Malphite", d, STATS, CFG, TAGS, CHAMPS)
    assert r["parts"]["matchup"]["score"] is None and r["parts"]["matchup"]["note"] == "no data"
    assert r["score"] == round(r["parts"]["meta"]["score"])


# ---------- rating math ----------

def test_rare_champion_is_pulled_toward_50():
    stats = copy.deepcopy(STATS)
    # Synthetic rows (test only): same 60% win rate, very different sample sizes.
    stats["meta"]["jungle"]["Ivern"] = {"play": 200, "win": 120, "pick_rate": 0.001, "role_rate": 1}
    stats["meta"]["jungle"]["Udyr"] = {"play": 50000, "win": 30000, "pick_rate": 0.05, "role_rate": 1}
    d = Draft("jungle")
    rare = rating.rate("Ivern", d, stats, CFG, TAGS, CHAMPS)["parts"]["meta"]["score"]
    common = rating.rate("Udyr", d, stats, CFG, TAGS, CHAMPS)["parts"]["meta"]["score"]
    assert 50 < rare < common


def test_favourite_without_role_data_has_no_score_parts():
    r = rating.rate("Soraka", Draft("jungle"), STATS, CFG, TAGS, CHAMPS)
    assert r["parts"]["meta"]["note"] == "no data" and r["score"] is None


@pytest.mark.parametrize("name,expected", [
    ("Dr. Mundo", "DR_MUNDO"), ("Kai'Sa", "KAISA"), ("Nunu & Willump", "NUNU_WILLUMP"),
    ("Lee Sin", "LEE_SIN"), ("Jarvan IV", "JARVAN_IV"), ("K'Sante", "KSANTE")])
def test_api_name(name, expected):
    assert api_name(name) == expected


def test_decode_compact_format():
    text = 'class Root: data\nclass Row: name,play,ok,delta\n\nRoot([Row("Cho\'Gath",10,true,-1),Row("A",2,false,null)])'
    assert decode(text) == {"data": [{"name": "Cho'Gath", "play": 10, "ok": True, "delta": -1},
                                     {"name": "A", "play": 2, "ok": False, "delta": None}]}


# ---------- Counter Radar ----------

def test_radar_worst_case_is_a_real_counter_pick():
    res = run(Draft("jungle"))
    for s in res["favourites"] + res["meta"]:
        r = s["radar"]
        assert r["state"] in ("ok", "nodata")
        if r["state"] != "ok":
            continue
        assert r["worst"] <= r["now"] and r["label"] in ("safe", "risky") and r["tested"] >= CFG["radar"]["min_tested"]
        assert len(r["threats"]) <= 3 and [t["score"] for t in r["threats"]] == sorted(t["score"] for t in r["threats"])
        # the worst case is exactly the rating with that threat placed in the enemy jungle
        if r["threats"]:
            t = r["threats"][0]
            again = rating.rate(s["id"], Draft("jungle", enemies={"jungle": t["id"]}), STATS, CFG, TAGS, CHAMPS)
            assert again["score"] == r["worst"] == t["score"]
            assert STATS["details"]["jungle"][s["id"]]["matchups"][t["id"]] == [t["play"], t["win"]]


def test_radar_ignores_banned_and_picked_champions():
    some = next(s for s in run(Draft("jungle"))["meta"] if s["radar"]["state"] == "ok" and s["radar"]["threats"])
    top = some["radar"]["threats"][0]["id"]
    again = next(s for s in run(Draft("jungle", bans=[top]))["meta"] + run(Draft("jungle", bans=[top]))["favourites"]
                 if s["id"] == some["id"])
    assert top not in [t["id"] for t in again["radar"]["threats"]]
    assert again["radar"]["pool"] == some["radar"]["pool"] - 1


def test_radar_lane_known_and_missing_data():
    res = run(Draft("jungle", enemies={"jungle": "LeeSin"}))
    assert all(s["radar"]["state"] == "set" for s in res["meta"])
    no_details = copy.deepcopy(STATS) | {"details": {}}
    assert all(s["radar"]["state"] == "nodata" for s in run(Draft("jungle"), stats=no_details)["meta"])
