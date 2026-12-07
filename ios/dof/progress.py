"""Reconcile Dawn of Fire's native iOS progression with its local NPS profile."""

from hashlib import sha256
from copy import deepcopy
import json
import logging
import re
import struct


XP_ITEM = 149
CONTINENT = 1
CASTLE = 286
PURCHASE_AND_RUN = 101
CRAFT_ADD = 1600
CRAFT_COLLECT = 1601
CRAFT_CANCEL = 1606
MAX_SAVE_BYTES = 8 * 1024 * 1024
PROFILE_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")
SECTIONS = {
    "islands": ("islands.sav", "islands", list),
    "inventory": ("inventory.sav", "inv_items", dict),
    "quests": ("quests.sav", "orders", list),
    "spinners": ("spinners.sav", "data", list),
    "tester": ("tester.sav", "activeTime", int),
    "ad_segment_data": ("AdSegementData.sav", "segment_data", list),
    "global_wants": ("wants.sav", "global_wants", list),
    "completed_global_wants": ("completedWants.sav", "completed_global_wants", list),
    "market": ("market.sav", "market", dict),
    "voterBox": ("voterbox.sav", "voterBox", dict),
    "mail": ("mailbox.sav", "mail", dict),
    "tokenBox": ("tokenbox.sav", "tokenBox", dict),
}
PLAYER_STATE = ("level", "tutorial_complete", "last_save", "last_breeding_combos",
                "airshipShippingTickets", "airshipAssistTickets",
                "shippingMonthlyTickets", "assistMonthlyTickets")
logger = logging.getLogger("nps.dof.ios")


def decode_save(blob):
    if len(blob) < 9 or blob[:4] != b"SMPL":
        raise ValueError("Invalid Unity save header.")
    size = struct.unpack_from("<I", blob, 4)[0]
    if not 0 < size <= MAX_SAVE_BYTES:
        raise ValueError("Invalid Unity save size.")
    output = bytearray()
    pos = 8

    def length(field):
        nonlocal pos
        if field == 15:
            while pos < len(blob):
                extra = blob[pos]
                pos += 1
                field += extra
                if extra < 255:
                    break
        return field

    while pos < len(blob):
        token = blob[pos]
        pos += 1
        count = length(token >> 4)
        end = pos + count
        if end > len(blob) or len(output) + count > size:
            raise ValueError("Truncated Unity save literals.")
        output.extend(blob[pos:end])
        pos = end
        if pos == len(blob):
            break
        if pos + 2 > len(blob):
            raise ValueError("Truncated Unity save offset.")
        distance = struct.unpack_from("<H", blob, pos)[0]
        pos += 2
        count = length(token & 15) + 4
        if not 0 < distance <= len(output) or len(output) + count > size:
            raise ValueError("Invalid Unity save back-reference.")
        # A match can repeat bytes it has just produced.
        pattern = output[-distance:]
        repeats, tail = divmod(count, distance)
        output.extend(pattern * repeats + pattern[:tail])

    if len(output) != size:
        raise ValueError("Truncated Unity save.")
    result = json.loads(output)
    if not isinstance(result, dict):
        raise ValueError("Invalid Unity save object.")
    return result


def read_snapshot(path):
    try:
        with path.open("rb") as source:
            blob = source.read(MAX_SAVE_BYTES + 1)
        if len(blob) > MAX_SAVE_BYTES:
            raise ValueError("Unity save exceeds the size limit.")
        return decode_save(blob), sha256(blob).hexdigest()
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError):
        logger.info("Progress snapshot unreadable: %s", path.name)
        return None, None


def nonnegative(value):
    return value if type(value) is int and value > 0 else 0


def entities(islands):
    for island in islands.get("islands", ()):
        for kind in ("monsters", "structures"):
            for entity in island.get(kind, ()):
                yield (island["id"], kind, entity["instance_id"], entity["databasae_id"]), entity


def preserve_island_levels(destination, source):
    old = dict(entities(source))
    changed = 0
    for key, entity in entities(destination):
        prior = old.get(key)
        if prior is None:
            continue
        previous = nonnegative(prior.get("level")), nonnegative(prior.get("xp"))
        current = nonnegative(entity.get("level")), nonnegative(entity.get("xp"))
        if previous <= current:
            continue
        entity["level"] = previous[0]
        if key[1] == "monsters":
            entity["xp"] = previous[1]
        elif "craft" in prior:
            entity["craft"] = deepcopy(prior["craft"])
        changed += 1
    return changed


def castle_commands(upgrades, save, commands):
    castles = {
        entity["instance_id"]: entity
        for (_, kind, _, database), entity in entities(save["sync_data"]["islands"])
        if kind == "structures" and database == CASTLE
    }
    if not castles:
        return
    events = save.setdefault("ios_castle_upgrades", {})
    for command in commands:
        if command.get("command") == PURCHASE_AND_RUN:
            command = command.get("child")
            if not isinstance(command, dict):
                continue
        entity_id = command.get("entity")
        timestamp = nonnegative(command.get("when"))
        if entity_id not in castles or not timestamp:
            continue
        code = command.get("command")
        if code not in (CRAFT_ADD, CRAFT_COLLECT, CRAFT_CANCEL):
            continue
        castle = castles[entity_id]
        state = events.setdefault(str(entity_id), {})
        if timestamp <= state.get("last", 0):
            continue
        if code == CRAFT_ADD:
            target = upgrades.get(str(command.get("recipe")), 0)
            if target <= nonnegative(castle.get("level")):
                continue
            state["target"] = target
        elif command.get("slot") == 0:
            target = state.pop("target", None)
            if code == CRAFT_COLLECT and target is not None and target > castle["level"]:
                castle["level"] = target
                logger.info("Castle upgrade saved: instance=%s level=%s", entity_id, target)
        else:
            continue
        state["last"] = timestamp


class LiveIslandCheckpoint:
    def __init__(self, documents, bridge, device_id):
        self.documents = documents
        self.bridge = bridge
        self.save_path = bridge._save_path(device_id)
        self.last = None
        self.profile = None
        self.save_stamp = None

    def flush(self):
        # Lock the short save transaction with auth and command handling.
        with self.bridge._save_lock:
            save = None
            try:
                stat = self.save_path.stat()
                save_stamp = (stat.st_mtime_ns, stat.st_size)
                if save_stamp != self.save_stamp:
                    save = json.loads(self.save_path.read_bytes())
                    profile = save["user_game_id"]
                    if not isinstance(profile, str) or not PROFILE_ID.fullmatch(profile):
                        return
                    self.profile = profile
                    self.save_stamp = save_stamp
                path = self.documents / "playerState" / self.profile / "islands.sav"
                info = path.stat()
            except FileNotFoundError:
                return
            except (OSError, KeyError, TypeError, ValueError):
                logger.debug("Island checkpoint is not available")
                return
            stamp = (path, info.st_mtime_ns, info.st_size)
            if stamp == self.last:
                return
            native, _ = read_snapshot(path)
            if native is None or not isinstance(native.get("islands"), list):
                return
            try:
                if save is None:
                    save = json.loads(self.save_path.read_bytes())
                changed = preserve_island_levels(save["sync_data"]["islands"], native)
                if changed:
                    self.bridge.write_save(save)
                    logger.info("Live island checkpoint saved: %s entity upgrades", changed)
                self.last = stamp
            except (OSError, KeyError, TypeError, ValueError):
                logger.info("Could not import island checkpoint")


def restore_native_progress(documents, save):
    profile = save.get("user_game_id", "")
    if not isinstance(profile, str) or not PROFILE_ID.fullmatch(profile):
        return 0
    directory = documents / "playerState" / profile
    player, digest = read_snapshot(directory / "playerInfo.sav")
    if player is None or player.get("user_game_id") != profile:
        return 0
    # LiveContainer exposes the guest's Documents directory to the game and NPS.
    sync = save["sync_data"]
    imported = save.setdefault("ios_native_snapshots", {})
    restored = 0
    if imported.get("player_info") != digest:
        sync["player_info"].update({
            key: player[key]
            for key in PLAYER_STATE
            if key in player
        })
        imported["player_info"] = digest
        restored += 1

    for section, (filename, key, shape) in SECTIONS.items():
        snapshot, digest = read_snapshot(directory / filename)
        if (snapshot is None or imported.get(section) == digest
            or not isinstance(snapshot.get(key), shape)):
            continue
        if section == "islands":
            preserve_island_levels(snapshot, sync["islands"])
        sync[section] = snapshot
        imported[section] = digest
        restored += 1

    inventory = sync["inventory"]
    old_counter = nonnegative(save.get("instance_counter"))
    native_counter = nonnegative(inventory.get("instanceCounter"))
    max_entity = max((
        nonnegative(entity.get("instance_id"))
        for island in sync["islands"]["islands"]
        for key in ("monsters", "structures", "decorations")
        for entity in island.get(key, [])
    ), default=0)
    save["instance_counter"] = inventory["instanceCounter"] = max(old_counter, native_counter, max_entity)
    return restored


def make_want(monster, counter, item):
    return {
        "monster": monster,
        "quest": {
            "log": {"count": 0, "result": False},
            "timer": {"start": 0},
            "isNew": True,
            "questdata": {
                "description": "",
                "database_id": counter,
                "end_time": 0,
                "start_time": 0,
                "next": [],
                "generic_data_type": 0,
                "obsolete": False,
                "active_time": {},
                "properties": 2,
                "sort_priority": 9999,
                "goals": {
                    "goalType": 3, "count": 1, "goals": [
                        {"collect": True, "event": 5, "count": 1, "op": 1,
                         "goalType": 0, "value": str(item)},
                    ],
                },
                "rewards": [{"count": 3, "item": XP_ITEM}],
            },
        },
    }


def fill_monster_wants(save, order_items):
    sync = save["sync_data"]
    player_level = nonnegative(sync["player_info"].get("level"))
    choices = [item["id"] for item in order_items if item["level"] <= player_level]
    if not choices:
        return 0

    quests = sync["quests"]
    orders = quests.setdefault("orders", [])
    assigned = {entry["monster"] for entry in orders if isinstance(entry, dict) and "monster" in entry}
    counter = min(-1, quests.get("questCounter", -1))
    added = 0
    for island in sync["islands"]["islands"]:
        if island.get("id") != CONTINENT:
            continue
        for entity in island.get("monsters", []):
            instance = entity["instance_id"]
            if instance in assigned or entity.get("busy"):
                continue
            counter -= 1
            item = choices[(instance - counter) % len(choices)]
            orders.append(make_want(instance, counter, item))
            assigned.add(instance)
            added += 1
    quests["questCounter"] = counter
    return added


def prepare_login(documents, order_items, upgrades, repair_islands, save):
    restored = restore_native_progress(documents, save)
    if "islands" not in save.get("ios_native_snapshots", {}):
        repair_islands(save)
    profile = save.get("user_game_id", "")
    if isinstance(profile, str) and PROFILE_ID.fullmatch(profile):
        state, _ = read_snapshot(documents / "playerState" / profile / "state.sav")
        if state is not None and isinstance(state.get("currentQueue"), dict):
            castle_commands(upgrades, save, state["currentQueue"].get("commands", ()))
    added = fill_monster_wants(save, order_items)
    logger.info("Save sync: %s sections; player level=%s; Monster Wants added=%s",
                restored, save["sync_data"]["player_info"]["level"], added)
