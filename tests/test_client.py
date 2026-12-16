"""Live client tests with a fake League client (shaped like the real LCU responses)."""
import json
from pathlib import Path

from app import config, main, rating
import pytest

from app.client import lp_history
from app.client.account import Account, champion_stats
from app.client.champselect import infer_roles, to_draft

FIX = Path(__file__).parent / "fixtures"
STATS = json.loads((FIX / "stats_snapshot.json").read_text(encoding="utf-8"))
DD = json.loads((FIX / "ddragon_snapshot.json").read_text(encoding="utf-8"))
KEYS = {c["key"]: cid for cid, c in DD["champions"].items()} if "key" in next(iter(DD["champions"].values())) else None


def keys():
    if KEYS:
        return KEYS
    from app.sources import ddragon
    return ddragon.key_to_id()


@pytest.fixture(autouse=True)
def lp_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(lp_history, "DATA_DIR", tmp_path)  # keep test LP files out of data/
    from app.client import social
    monkeypatch.setattr(social, "ACCOUNTS", tmp_path / "accounts.json")  # keep test accounts out of data/
    from app.client import players_index
    monkeypatch.setattr(players_index, "FILE", tmp_path / "players_index.json")
    monkeypatch.setattr(players_index, "_rows", None)


def k(cid):  # Data Dragon id -> client numeric id
    return int({v: kk for kk, v in keys().items()}[cid])


def session(**over):
    s = {
        "localPlayerCellId": 1,
        "myTeam": [
            {"cellId": 0, "assignedPosition": "top", "championId": k("Darius"), "championPickIntent": 0},
            {"cellId": 1, "assignedPosition": "jungle", "championId": 0, "championPickIntent": k("LeeSin")},
            {"cellId": 2, "assignedPosition": "middle", "championId": 0, "championPickIntent": k("Ahri")},
            {"cellId": 3, "assignedPosition": "bottom", "championId": 0, "championPickIntent": 0},
            {"cellId": 4, "assignedPosition": "utility", "championId": k("Nautilus"), "championPickIntent": 0},
        ],
        "theirTeam": [{"cellId": 5 + i, "championId": c} for i, c in
                      enumerate([k("Graves"), k("Jinx"), 0, k("Malphite"), 0])],
        "bans": {"myTeamBans": [k("Zed")], "theirTeamBans": [k("Yasuo")]},
        "actions": [[{"type": "ban", "completed": True, "championId": k("Yone")},
                     {"type": "ban", "completed": False, "championId": k("Smolder")}]],
        "timer": {"phase": "BAN_PICK"},
    }
    return s | over


def test_session_to_draft():
    d = to_draft(session(), keys(), STATS["meta"], "top")
    assert d["my_role"] == "jungle" and d["role_source"] == "assigned"
    assert d["my_pick"] == "LeeSin"                     # your hover
    assert d["allies"] == {"top": "Darius", "mid": "Ahri", "support": "Nautilus"}
    assert d["enemies"] == {"jungle": "Graves", "adc": "Jinx", "top": "Malphite"}  # roles guessed from stats
    assert d["bans"] == sorted(["Zed", "Yasuo", "Yone"])  # unfinished ban (Smolder) not counted
    assert "LeeSin" not in d["allies"].values()           # your own pick stays out of "taken"


def test_blind_pick_uses_settings_role():
    s = session()
    for p in s["myTeam"]:
        p["assignedPosition"] = ""
    d = to_draft(s, keys(), STATS["meta"], "mid")
    assert d["my_role"] == "mid" and d["role_source"] == "settings"
    assert "mid" not in d["allies"]                       # your slot stays free
    assert set(d["allies"].values()) == {"Darius", "Ahri", "Nautilus"}


def test_infer_roles_prefers_main_roles():
    got = infer_roles(["Jinx", "Graves", "Malphite"], STATS["meta"], list(config.ROLES))
    assert got == {"adc": "Jinx", "jungle": "Graves", "top": "Malphite"}


def game(champ, win, lane="JUNGLE", role="NONE", queue=420, dur=1800):
    return {"gameId": hash((champ, win, lane, dur, queue)) & 0xFFFFFFF, "queueId": queue, "gameDuration": dur,
            "gameCreation": 0, "participants": [{"championId": k(champ), "stats": {"win": win},
                                                 "timeline": {"lane": lane, "role": role}}]}


def test_champion_stats_counts_only_sr_games():
    games = [game("LeeSin", True), game("LeeSin", False), game("LeeSin", True),
             game("Thresh", True, "BOTTOM", "DUO_SUPPORT"),
             game("Jinx", False, queue=450),      # ARAM: ignored
             game("Viego", True, dur=200)]        # remake: ignored
    st = champion_stats(games, keys())
    assert st["counted"] == 4
    assert st["by_role"]["jungle"]["LeeSin"] == [3, 2]
    assert st["by_role"]["support"]["Thresh"] == [1, 1]


def test_personal_part_in_rating():
    cfg = config.weights()
    names = {c: v["name"] for c, v in DD["champions"].items()}
    d = rating.Draft("jungle", personal={"by_role": {"jungle": {"LeeSin": [20, 14], "Viego": [4, 1]}},
                                         "season": {"Viego": [60, 33]}})
    p = rating.personal_part("LeeSin", d, cfg, names)
    assert p["score"] > 50 and "70.0% in 20 recent jungle games" in p["reason"]
    v = rating.personal_part("Viego", d, cfg, names)       # season beats 4 recent games
    assert "55.0% in 60 ranked games this season" in v["reason"]
    assert rating.personal_part("Kindred", d, cfg, names)["score"] is None
    assert rating.personal_part("LeeSin", rating.Draft("jungle"), cfg, names)["note"] == "client not connected"


class FakeLcu:
    """Answers like the real client for the paths Lockin reads."""
    http = True

    def __init__(self, phase="ChampSelect"):
        self.routes = {
            "/lol-gameflow/v1/gameflow-phase": phase,
            "/lol-summoner/v1/current-summoner": {"gameName": "Tester", "tagLine": "EUW", "summonerLevel": 321,
                                                  "profileIconId": 1, "puuid": "p1"},
            "/lol-ranked/v1/current-ranked-stats": {"queueMap": {"RANKED_SOLO_5x5": {
                "tier": "GOLD", "division": "II", "leaguePoints": 45, "wins": 30, "losses": 25}}},
            "/lol-champ-select/v1/session": session(),
        }
        self.games = [game("LeeSin", w, dur=1800 + i) for i, w in
                                                   enumerate([1, 1, 1, 0, 1])]

    def get(self, path):
        if path.startswith("/lol-match-history"):
            start = int(path.split("begIndex=")[1].split("&")[0])
            return {"games": {"games": self.games[start:start + 20]}}
        return self.routes.get(path)


def test_live_endpoint_end_to_end(monkeypatch):
    fake = FakeLcu()
    monkeypatch.setattr(main, "lcu", fake)
    monkeypatch.setattr(main, "account", Account(fake))
    monkeypatch.setattr(main.stats_store, "_stats", STATS)
    out = main.live()
    assert out["connected"] and out["phase"] == "ChampSelect"
    assert out["account"]["ranked"]["solo"]["tier"] == "Gold"
    assert out["account"]["champions"]["by_role"]["jungle"]["LeeSin"] == [5, 4]
    d = out["draft"]
    res = main.suggest(main.DraftIn(my_role=d["my_role"], allies=d["allies"], enemies=d["enemies"], bans=d["bans"]))
    assert res["role"] == "jungle"
    lee = [c for c in res["pool"] + res["favourites"] + res["meta"] if c["id"] == "LeeSin"]
    assert lee and lee[0]["parts"]["personal"]["score"] is not None
    assert lee[0]["parts"]["matchup"]["score"] is not None    # vs Graves, from real OP.GG data
    taken = set(d["allies"].values()) | set(d["enemies"].values()) | set(d["bans"])
    assert not taken & {c["id"] for c in res["pool"] + res["favourites"] + res["meta"]}


def test_live_when_client_closed(monkeypatch):
    class Closed:
        http = None
        def get(self, path): return None
    monkeypatch.setattr(main, "lcu", Closed())
    assert main.live() == {"connected": False}


def test_season_stats_from_opgg_profile():
    class FakeOpgg:
        calls = []
        def fetch_profile(self, name, tag, region):
            self.calls.append((name, tag, region))
            return {"season_id": 33, "updated_at": "2026-12-07", "total": [192, 98],
                    "champions": {"Rengar": [75, 42], "Jarvan IV": [8, 5], "Nobody": [1, 1]}}
    fake, src = FakeLcu(), FakeOpgg()
    fake.routes["/riotclient/region-locale"] = {"region": "EUNE"}
    acc = Account(fake, season_source=src).get(keys(), champions=DD["champions"])
    assert src.calls == [("Tester", "EUW", "EUNE")]
    assert acc["season"]["champions"] == {"Rengar": [75, 42], "JarvanIV": [8, 5]}   # unknown names dropped
    d = rating.Draft("jungle", personal={"by_role": {}, "season": acc["season"]["champions"]})
    res = rating.suggest(d, STATS, config.weights(), config.champion_tags(), DD["champions"], [])
    assert {c["id"] for c in res["pool"]} == {"Rengar", "JarvanIV"}


def test_experience_bonus_rewards_mains():
    cfg = config.weights()
    names = {c: v["name"] for c, v in DD["champions"].items()}
    # Same 56% win rate: 75 games should beat 9 games, and 75 games reads as "Your main".
    d = rating.Draft("jungle", personal={"by_role": {}, "season": {"Rengar": [75, 42], "Kindred": [9, 5]}})
    main_ = rating.personal_part("Rengar", d, cfg, names)
    few = rating.personal_part("Kindred", d, cfg, names)
    assert main_["score"] > few["score"] + 10
    assert main_["reason"].startswith("Your main: Rengar")


def test_lp_history_records_only_changes(tmp_path):
    d2 = {"tier": "Diamond", "division": "II", "lp": 75, "wins": 59, "losses": 57}
    lp_history.record("abc", {"solo": d2, "flex": None}, now=1)
    lp_history.record("abc", {"solo": d2, "flex": None}, now=2)                    # nothing changed
    h = lp_history.record("abc", {"solo": d2 | {"lp": 93, "wins": 60}, "flex": None}, now=3)
    assert [p["lp"] for p in h["solo"]] == [75, 93] and h["flex"] == []
    assert h["solo"][0]["value"] == 6 * 400 + 2 * 100 + 75
    assert lp_history.ladder_value("Master", None, 120) == 2800 + 120


def test_match_score_mvp_and_ace():
    from app.client.matches import parse_game, rank_share
    assert rank_share([1, 2, 3]) == [0.0, 0.5, 1.0] and rank_share([5, 5]) == [0.5, 0.5]
    def pl(pid, team, k, d, a, dmg, win):
        return {"participantId": pid, "teamId": team, "championId": k_ids[pid], "spell1Id": 4, "spell2Id": 11,
                "stats": {"kills": k, "deaths": d, "assists": a, "totalDamageDealtToChampions": dmg, "win": win,
                          "totalDamageTaken": 10000, "goldEarned": 8000 + 500 * k, "visionScore": 20,
                          "totalMinionsKilled": 150, "neutralMinionsKilled": 0, "largestMultiKill": 3 if pid == 1 else 1}}
    k_ids = {i: k(c) for i, c in enumerate(["Darius", "LeeSin", "Ahri", "Jinx", "Thresh",
                                             "Garen", "Viego", "Zed", "Ezreal", "Leona"], 1)}
    stats = [(1, 100, 10, 1, 5, 30000, True), (2, 100, 3, 3, 10, 12000, True), (3, 100, 4, 4, 6, 15000, True),
             (4, 100, 6, 2, 4, 20000, True), (5, 100, 0, 4, 15, 5000, True),
             (6, 200, 2, 6, 3, 9000, False), (7, 200, 5, 4, 2, 18000, False), (8, 200, 1, 5, 2, 8000, False),
             (9, 200, 2, 5, 1, 11000, False), (10, 200, 0, 3, 4, 4000, False)]
    game = {"gameId": 1, "queueId": 420, "gameDuration": 1800, "gameCreation": 0,
            "participants": [pl(*s) for s in stats],
            "participantIdentities": [{"participantId": i, "player": {"gameName": f"P{i}", "tagLine": "EUNE",
                                                                      "puuid": "me" if i == 2 else f"x{i}"}} for i in range(1, 11)],
            "teams": [{"teamId": 100, "win": "Win", "baronKills": 1, "bans": [{"championId": k("Zed")}]},
                      {"teamId": 200, "win": "Fail", "bans": []}]}
    g = parse_game(game, keys(), "me", config.weights()["match_score"])
    by = {p["name"]: p for p in g["players"]}
    assert by["P1"]["badge"] == "MVP" and by["P1"]["score_rank"] == 1     # 10/1/5, top damage
    assert by["P7"]["badge"] == "ACE"                                       # best on losing team
    assert sorted(p["score_rank"] for p in g["players"]) == list(range(1, 11))
    assert all(0 <= p["score"] <= 10 for p in g["players"])
    assert g["me"]["name"] == "P2" and by["P1"]["multikill"] == "Triple Kill"
    assert g["teams"][0]["win"] and g["teams"][0]["bans"] == ["Zed"] and g["teams"][0]["kills"] == 23


def test_patch_notes_parse():
    from app.sources.patchnotes import parse, clean
    assert clean("{{as|{{ap|0 to 15}}% AD}}") == "0 to 15% AD"
    wt = """==Current version==
;[[V26.04]]
* {{ai|Savagery|Rengar}}
** Damage increased to {{ap|50}} from {{ap|40}}.
** Cooldown increased to 8 from 6.
;[[V26.03]] - Hotfix
* {{ai|Battle Roar|Rengar}}
** {{sbc|Bug Fix:}} Fixed a bug.
** Mana cost reduced to 0 from 20.
*** ''Note.''
"""
    p = parse(wt)
    assert [x["patch"] for x in p] == ["V26.04", "V26.03"] and p[1]["note"] == "Hotfix"
    assert [l["kind"] for l in p[0]["topics"][0]["lines"]] == ["buff", "nerf"] and p[0]["verdict"] == "adjusted"
    assert [l["kind"] for l in p[1]["topics"][0]["lines"]] == ["fix", "buff", "note"] and p[1]["verdict"] == "buff"



def test_players_index_search(tmp_path):
    from app.client import players_index as pi
    pi.add([{"name": "LeeOneTrick", "tag": "EUW", "region": "EUW", "source": "Top player"},
            {"name": "Lee Sin Main", "tag": "1234", "region": "NA"},
            {"name": "Ahri", "tag": "KR1", "region": "KR"}])
    assert [r["name"] for r in pi.search("lee o")] == ["LeeOneTrick"]
    assert {r["name"] for r in pi.search("lee")} == {"LeeOneTrick", "Lee Sin Main"}
    assert [r["name"] for r in pi.search("lee#12")] == ["Lee Sin Main"]
    assert pi.search("") == []



def test_loading_tags():
    from app.client.loading import tags
    g = lambda c, w, cs=8.0, d=2: {"champ": c, "win": w, "k": 5, "d": d, "a": 5, "cspm": cs, "role": "top", "time": 0}  # noqa: E731
    games = [g("1", True)] * 4 + [g("1", False)] * 12
    t = [x["t"] for x in tags(games, "1", [120, 70])]
    assert "One-trick" in t and "4 wins in a row" in t and "Big farmer" in t and "5.0 KDA" in t
    t = [x["t"] for x in tags([g("2", False, 4.0, 10)] * 6, "1", None)]
    assert "First time" in t and "Low farm" in t and "Inter" in t and "6 losses in a row" in t



def test_auth(tmp_path, monkeypatch):
    from app import auth
    monkeypatch.setattr(auth, "USERS", tmp_path / "u.json")
    monkeypatch.setattr(auth, "SESSIONS", tmp_path / "s.json")
    monkeypatch.setattr(auth, "DATA_DIR", tmp_path)
    auth.register("Tester_1", "correct horse")
    assert "correct horse" not in (tmp_path / "u.json").read_text()
    for bad in [("x", "correct horse"), ("Tester2", "short")]:
        try:
            auth.register(*bad)
            assert False
        except ValueError:
            pass
    assert auth.check("tester_1", "correct horse") == "Tester_1"
    try:
        auth.check("Tester_1", "wrong password")
        assert False
    except ValueError:
        pass
    t = auth.new_session("Tester_1")
    assert auth.user_for(t) == "Tester_1" and auth.user_for("nope") is None
    auth.end_session(t)
    assert auth.user_for(t) is None


def test_accounts_per_lockin_user(tmp_path, monkeypatch):
    from app import auth
    from app.client import social
    monkeypatch.setattr(social, "DATA_DIR", tmp_path)
    monkeypatch.setattr(social, "ACCOUNTS", tmp_path / "accounts.json")
    summ = lambda p, n: {"puuid": p, "gameName": n, "tagLine": "EUW"}
    social.remember(summ("a", "Main"))
    social.remember(summ("b", "Smurf"))
    assert [a["name"] for a in social.accounts()] == ["Smurf", "Main"]  # guest: all on this PC
    tok = auth.current_user.set("ola")
    try:
        assert social.accounts() == []          # new Lockin user starts empty
        social.link("ola", "a")
        social.link("ola", "a")                 # no duplicates
        assert [a["name"] for a in social.accounts()] == ["Main"]
        social.remember(summ("a", "Renamed"))   # name change follows
        assert social.accounts()[0]["name"] == "Renamed"
    finally:
        auth.current_user.reset(tok)


def test_enemy_picks_from_actions():
    # the client often leaves theirTeam championId at 0; the completed pick action has it
    s = session(theirTeam=[{"cellId": 5 + i, "championId": 0} for i in range(5)],
                actions=[[{"type": "pick", "completed": True, "actorCellId": 6, "championId": k("Graves")},
                          {"type": "pick", "completed": False, "actorCellId": 7, "championId": k("Ahri")},
                          {"type": "pick", "completed": True, "actorCellId": 0, "championId": k("Darius")}]])
    d = to_draft(s, keys(), STATS["meta"], "jungle")
    assert list(d["enemies"].values()) == ["Graves"]  # hovers and your own team's picks don't count


def test_loading_summary():
    from app.client.loading import summary
    g = lambda c, w, cs: {"champ": c, "win": w, "k": 6, "d": 3, "a": 9, "cspm": cs, "role": "jungle", "time": 0}  # noqa: E731
    s = summary([g("1", True, 7.0), g("1", True, 6.0), g("2", False, 5.0), g("2", False, 1.0)], "1")
    assert s["games"] == 4 and s["wins"] == 2 and s["kda"] == [6.0, 3.0, 9.0]
    assert s["cspm"] == 6.0  # the 1.0 CS/min game (support/remake) is left out
    assert s["on_champ"] == 2 and s["main_role"] == "jungle" and s["streak"] == 2 and s["form"] == ["W", "W", "L", "L"]
    assert summary([], "1") == {"games": 0}


def test_hidden_losses_of_other_players():
    from app.client.account import fix_hidden_losses
    r = {"solo": {"wins": 385, "losses": 351}, "flex": {"wins": 94, "losses": 0}}
    fix_hidden_losses(r, {"flex": {"wins": 94, "losses": 80}})
    assert r["flex"] == {"wins": 94, "losses": 80} and r["solo"]["losses"] == 351
    r = {"solo": {"wins": 50, "losses": 0}, "flex": None}
    fix_hidden_losses(r, {})
    assert r["solo"]["wins"] is None and r["solo"]["losses"] is None  # unknown, not 100%


def test_build_advice_vs_enemy_team():
    from app import build_advice, config
    from app.sources import ddragon
    dd = ddragon.load()
    adv = lambda me, en: build_advice.advise(me, en, dd["champions"], config.champion_tags(), dd["items"])  # noqa: E731
    names = lambda r: {a["key"] for a in r["advice"]}  # noqa: E731
    r = adv("Jinx", ["Soraka", "Vladimir", "Ahri", "Syndra", "Lux"])  # heals + almost all magic damage
    assert names(r) >= {"heal", "ap"} and r["damage"]["ap"] >= 0.6
    assert dd["items"][str(r["advice"][0]["items"][0])]["name"] in ("Mortal Reminder", "Chempunk Chainsword", "Executioner's Calling")
    r = adv("Zac", ["Darius", "Draven", "Zed", "Talon", "Jinx"])  # all physical, Zac is a tank
    assert "ad" in names(r) and r["me"] == "tank"
    assert adv("Ahri", [])["advice"] == []


def test_updater_finds_newer_release(monkeypatch):
    from app import updater

    class R:
        def raise_for_status(self): pass
        def json(self):
            return {"tag_name": "v1.2.0", "body": "notes", "assets": [
                {"name": "LockinSetup.exe", "size": 5, "browser_download_url": "https://github.com/me/lockin/releases/download/v1.2.0/LockinSetup.exe"}]}
    monkeypatch.setattr(updater, "REPO", "me/lockin")
    monkeypatch.setattr(updater, "VERSION", "1.0.0")
    monkeypatch.setattr(updater.httpx, "get", lambda *a, **k: R())
    updater._cache.clear()
    u = updater.check(force=True)
    assert u["available"] and u["latest"] == "1.2.0"
    monkeypatch.setattr(updater, "VERSION", "1.10.0")  # numeric compare, not text
    updater._cache.clear()
    assert not updater.check(force=True)["available"]
    monkeypatch.setattr(updater, "REPO", "")
    assert not updater.check(force=True)["available"]


def test_select_champion_and_auto_import_helpers():
    from app.client import importer

    class L:
        def __init__(self, s, pickable):
            self.s, self.pickable, self.sent = s, pickable, []
        def get(self, path):
            return self.pickable if path.endswith("pickable-champion-ids") else self.s
        def send(self, method, path, body=None):
            self.sent.append((method, path, body)); return 204, None
    s = {"localPlayerCellId": 2, "actions": [[{"id": 7, "actorCellId": 2, "type": "pick", "completed": False}]]}
    lcu = L(s, [103, 154])
    assert importer.select_champion(lcu, 103)["ok"] and lcu.sent == [("PATCH", "/lol-champ-select/v1/session/actions/7", {"championId": 103})]
    assert not importer.select_champion(L(s, [154]), 103)["ok"]  # not pickable
    assert importer.my_locked_pick(s) is None
    s["actions"][0][0].update(completed=True, championId=103)
    assert importer.my_locked_pick(s) == 103
    assert importer.flash_side([14, 4], "D") == [4, 14] and importer.flash_side([4, 14], "F") == [14, 4]


def test_played_with_keeps_last_game(tmp_path, monkeypatch):
    from app import config
    from app.client import played_with
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(played_with, "_mem", None)
    me, a, b = "me", "p-a", "p-b"
    g = lambda t, champ, team_b, win: {"created": t, "queue": "Ranked", "remake": False, "players": [  # noqa: E731
        {"puuid": me, "team": 100, "win": win, "champion": "Zac"}, {"puuid": a, "team": 100, "champion": champ},
        {"puuid": b, "team": team_b, "champion": "Zed"}]}
    played_with.record([g(200, "Ahri", 200, True), g(100, "Lux", 100, False)], me)
    assert played_with.last_game(a) == {"time": 200, "champ": "Ahri", "with": True, "win": True, "queue": "Ranked"}
    assert played_with.last_game(b)["with"] is False and played_with.last_game(me) is None
    monkeypatch.setattr(played_with, "_mem", None)  # saved on disk
    assert played_with.last_game(a)["champ"] == "Ahri"


def test_stats_stale(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app import main, stats_store
    for at, stale in ((None, True), ("bad", True), (datetime.now(timezone.utc).isoformat(), False),
                      ((datetime.now(timezone.utc) - timedelta(days=2)).isoformat(), True)):
        full = {r: {} for r in ("top", "jungle", "mid", "adc", "support")}
        monkeypatch.setattr(stats_store, "_stats", {"fetched_at": at, "details": full} if at else {})
        assert main.stats_stale() is stale

    monkeypatch.setattr(stats_store, "_stats", {"fetched_at": datetime.now(timezone.utc).isoformat(), "details": {"jungle": {}}})
    assert main.stats_stale() is True  # a role without matchup data


def test_refresh_downloads_every_role_own_role_first(tmp_path, monkeypatch):
    from app import stats_store
    from app.sources import ddragon
    champs = {c: {"name": c} for c in ("Ahri", "Zed", "Lux", "Vi")}
    monkeypatch.setattr(ddragon, "load", lambda refresh=False: {"champions": champs, "version": "1"})
    monkeypatch.setattr(stats_store, "CACHE", tmp_path / "stats.json")
    monkeypatch.setattr(stats_store, "_stats", None)
    row = {"play": 9000, "win": 4600, "role_rate": 0.9, "pick_rate": 0.05}
    calls = []

    class Fake:
        name = "fake"
        def fetch_meta(self):
            return {r: {"Ahri": row, "Zed": row} for r in ("top", "jungle", "mid", "adc", "support")}
        def fetch_details(self, name, role):
            calls.append(role)
            if name == "Zed" and role == "top":
                raise RuntimeError("one call failed")  # skipped, not fatal
            return {"patch": "16.24", "matchups": {"Zed" if name == "Ahri" else "Ahri": [100, 55]}, "synergy": {}}

    stats_store.refresh("mid", {"mid": ["Lux"]}, source=Fake())
    st = stats_store.load()
    assert calls[0] == "mid" and set(st["details"]) == {"top", "jungle", "mid", "adc", "support"}
    assert set(st["details"]["mid"]) == {"Lux", "Ahri", "Zed"} and "Zed" not in st["details"]["top"]
    assert st["details"]["mid"]["Ahri"]["matchups"] == {"Zed": [100, 55]} and stats_store.progress["error"] is None


def test_weights_merge_keeps_edits_and_adds_new_keys():
    from app.config import _merge
    shipped = {"weights": {"meta": 0.3, "matchup": 0.2}, "radar": {"min_tested": 5}, "x": 1}
    mine = {"weights": {"meta": 0.5, "matchup": 0.2}, "x": 2}
    assert _merge(shipped, mine) == {"weights": {"meta": 0.5, "matchup": 0.2}, "radar": {"min_tested": 5}, "x": 2}


def test_installed_copy_with_old_weights_gets_radar_defaults(tmp_path, monkeypatch):
    import json
    from app import config
    old = json.loads((config.DEFAULT_CONFIG_DIR / "weights.json").read_text(encoding="utf-8"))
    old.pop("radar")
    old["weights"]["meta"] = 0.5  # a user edit
    (tmp_path / "weights.json").write_text(json.dumps(old), encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    w = config.weights()
    assert w["radar"]["safe_floor"] == 45 and w["weights"]["meta"] == 0.5


def test_league_process_lookup_never_opens_a_console_window(monkeypatch):
    import subprocess
    from app.client import lcu
    seen = {}

    def fake_run(*a, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(a, 0, stdout="", stderr="")
    monkeypatch.setattr(lcu.subprocess, "run", fake_run)
    lcu._lockfile_from_process()
    assert seen["creationflags"] & 0x08000000  # CREATE_NO_WINDOW
