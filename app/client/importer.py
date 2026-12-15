"""Import a rune page and summoner spells into the League client. Only runs when you click Import."""

PAGE_PREFIX = "Lockin"


def import_runes(lcu, name: str, primary: int, secondary: int, perks: list[int]) -> dict:
    """Writes the page into an existing 'Lockin' page, a new page, or (if you're out of
    page slots) your current editable page, then makes it the active page."""
    pages = lcu.get("/lol-perks/v1/pages")
    if pages is None:
        return {"ok": False, "error": "League client not running"}
    body = {"name": f"{PAGE_PREFIX}: {name}"[:25], "primaryStyleId": primary, "subStyleId": secondary,
            "selectedPerkIds": perks, "current": True}
    mine = next((p for p in pages if p.get("isEditable") and str(p.get("name", "")).startswith(PAGE_PREFIX)), None)
    inv = lcu.get("/lol-perks/v1/inventory") or {}
    if mine is None and not inv.get("canAddCustomPage"):
        cur = lcu.get("/lol-perks/v1/currentpage") or {}
        mine = cur if cur.get("isEditable") else next((p for p in pages if p.get("isEditable")), None)
    if mine is not None:
        lcu.send("DELETE", f"/lol-perks/v1/pages/{mine['id']}")
    status, res = lcu.send("POST", "/lol-perks/v1/pages", body)
    if status not in (200, 201):
        return {"ok": False, "error": (res or {}).get("message", f"client said {status}")}
    lcu.send("PUT", "/lol-perks/v1/currentpage", res["id"])
    return {"ok": True, "replaced": (mine or {}).get("name")}


def import_spells(lcu, spell1: int, spell2: int) -> dict:
    """Only possible in champ select."""
    if lcu.get("/lol-gameflow/v1/gameflow-phase") != "ChampSelect":
        return {"ok": False, "error": "Spells can only be set in champ select"}
    status, res = lcu.send("PATCH", "/lol-champ-select/v1/session/my-selection", {"spell1Id": spell1, "spell2Id": spell2})
    if status not in (200, 204):
        return {"ok": False, "error": (res or {}).get("message", f"client said {status}")}
    return {"ok": True}


def select_champion(lcu, champ_key: int) -> dict:
    """Hovers the champion in your pick slot (you still press Lock In yourself)."""
    s = lcu.get("/lol-champ-select/v1/session")
    if not s:
        return {"ok": False, "error": "Not in champ select"}
    pickable = lcu.get("/lol-champ-select/v1/pickable-champion-ids") or []
    if pickable and champ_key not in pickable:
        return {"ok": False, "error": "You can't pick it (not owned, banned or taken)"}
    me = s.get("localPlayerCellId")
    act = next((a for g in s.get("actions") or [] for a in g
                if a.get("actorCellId") == me and a.get("type") == "pick" and not a.get("completed")), None)
    if act is None:
        return {"ok": False, "error": "You have no pick left"}
    status, res = lcu.send("PATCH", f"/lol-champ-select/v1/session/actions/{act['id']}", {"championId": champ_key})
    if status not in (200, 204):
        return {"ok": False, "error": (res or {}).get("message", f"client said {status}")}
    return {"ok": True}


def flash_side(spells: list[int], flash_key: str = "D") -> list[int]:
    """Put Flash (id 4) on the key from Settings (D = first slot, F = second)."""
    if 4 in spells and len(spells) == 2:
        other = spells[1 - spells.index(4)]
        return [other, 4] if flash_key == "F" else [4, other]
    return spells


def my_locked_pick(session: dict) -> int | None:
    """Your champion once you pressed Lock In (None while hovering)."""
    me = session.get("localPlayerCellId")
    for g in session.get("actions") or []:
        for a in g:
            if a.get("actorCellId") == me and a.get("type") == "pick" and a.get("completed") and a.get("championId"):
                return a["championId"]
    return None
