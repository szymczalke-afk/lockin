"""Turn the client's champ select session into a Lockin draft.

Only champions, positions and bans are used. Player names are never read.
"""
from itertools import permutations

from app.config import ROLES

POSITIONS = {"top": "top", "jungle": "jungle", "middle": "mid", "bottom": "adc", "utility": "support"}


def infer_roles(champ_ids: list, meta: dict, free_roles: list) -> dict:
    """Give each champion the most likely free role, using OP.GG games played per role.
    Tries every assignment (at most 5! = 120) and keeps the most likely one."""
    if not champ_ids:
        return {}

    def share(cid, role):
        total = sum(meta.get(r, {}).get(cid, {}).get("play", 0) for r in ROLES) or 1
        return meta.get(role, {}).get(cid, {}).get("play", 0) / total

    k = min(len(champ_ids), len(free_roles))
    best = max(permutations(free_roles, k), key=lambda roles: sum(share(c, r) for c, r in zip(champ_ids, roles)))
    return dict(zip(best, champ_ids))


def to_draft(session: dict, key_to_id: dict, meta: dict, fallback_role: str) -> dict:
    """LCU session -> {my_role, role_source, allies, enemies, bans, my_pick, phase}.

    key_to_id maps the client's numeric champion ids to Data Dragon ids.
    Roles: your team's assigned positions (draft/ranked); otherwise guessed from stats.
    """
    cid = lambda n: key_to_id.get(str(n)) if n else None
    me_cell = session.get("localPlayerCellId")
    my_team = session.get("myTeam") or []
    me = next((p for p in my_team if p.get("cellId") == me_cell), {})

    my_role = POSITIONS.get(me.get("assignedPosition") or "")
    role_source = "assigned" if my_role else "settings"
    my_role = my_role or fallback_role
    my_pick = cid(me.get("championId")) or cid(me.get("championPickIntent"))

    allies, unassigned = {}, []
    for p in my_team:
        if p.get("cellId") == me_cell:
            continue
        champ = cid(p.get("championId")) or cid(p.get("championPickIntent"))  # locked or hovered
        if not champ:
            continue
        role = POSITIONS.get(p.get("assignedPosition") or "")
        if role and role not in allies and role != my_role:
            allies[role] = champ
        else:
            unassigned.append(champ)
    allies |= infer_roles(unassigned, meta, [r for r in ROLES if r not in allies and r != my_role])

    # enemy picks: theirTeam often stays 0 until the end, the completed pick actions don't
    their_cells = {p.get("cellId") for p in session.get("theirTeam") or []}
    enemy_champs = [c for c in (cid(p.get("championId")) for p in session.get("theirTeam") or []) if c]
    for group in session.get("actions") or []:
        for a in group:
            if (a.get("type") == "pick" and a.get("completed") and a.get("actorCellId") in their_cells
                    and (c := cid(a.get("championId"))) and c not in enemy_champs):
                enemy_champs.append(c)
    enemies = infer_roles(enemy_champs, meta, list(ROLES))

    bans = set()
    b = session.get("bans") or {}
    bans.update(cid(x) for x in (b.get("myTeamBans") or []) + (b.get("theirTeamBans") or []))
    for group in session.get("actions") or []:
        for a in group:
            if a.get("type") == "ban" and a.get("completed"):
                bans.add(cid(a.get("championId")))
    bans.discard(None)

    return {"my_role": my_role, "role_source": role_source, "allies": allies, "enemies": enemies,
            "bans": sorted(bans), "my_pick": my_pick,
            "phase": (session.get("timer") or {}).get("phase"),
            "time_left": (session.get("timer") or {}).get("adjustedTimeLeftInPhase")}
