"""Reconcile Dawn of Fire's native iOS progression with its local NPS profile."""

from hashlib import sha256
from copy import deepcopy
import json
import logging
import re
import struct


XP_ITEM = 149
CONTINENT = 1
PURCHASE_AND_RUN = 101
ENTITY_BUY = 1100
ENTITY_SELL = 1102
STRUCTURE_ADD_SLOT = 1105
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
        for kind in ("monsters", "structures", "decorations"):
            for entity in island.get(kind, ()):
                yield (island["id"], kind, entity["instance_id"], entity["databasae_id"]), entity


def preserve_entity_progress(entity, prior, kind):
    previous = nonnegative(prior.get("level")), nonnegative(prior.get("xp"))
    current = nonnegative(entity.get("level")), nonnegative(entity.get("xp"))
    changed = previous > current
    slots = max(
        nonnegative((entity.get("craft") or {}).get("slots")),
        nonnegative((prior.get("craft") or {}).get("slots")),
    )
    if changed:
        entity["level"] = previous[0]
        if kind == "monsters":
            entity["xp"] = previous[1]
    if kind == "structures":
        if "craft" not in entity and "craft" in prior:
            entity["craft"] = deepcopy(prior["craft"])
            changed = True
        current_craft = entity.get("craft")
        if isinstance(current_craft, dict) and slots > nonnegative(current_craft.get("slots")):
            current_craft["slots"] = slots
            changed = True
    return changed


def placement(island_id, kind, entity):
    return (island_id, kind, entity["databasae_id"],
            entity.get("grid_id"), entity.get("x"), entity.get("y"))


def merge_islands(save, snapshot, merge_into_save):
    current = save["sync_data"]["islands"]
    baseline = save.get("ios_island_baseline")
    if baseline is None:
        baseline = deepcopy(current)
    native_baseline = deepcopy(snapshot)
    built = {tuple(key) for key in save.get("ios_placed_entities", [])}
    sold = {tuple(key) for key in save.get("ios_sold_entities", [])}
    for island in snapshot["islands"]:
        for kind in ("structures", "monsters", "decorations"):
            if kind in island:
                island[kind] = [e for e in island[kind]
                    if (island["id"], kind, e["instance_id"], e["databasae_id"]) not in sold]
    areas = {island["id"]: island for island in snapshot["islands"]}
    baseline_keys = {key for key, _ in entities(baseline)}
    native = dict(entities(snapshot))
    placements = {placement(key[0], key[1], entity): (key, entity) for key, entity in native.items()}
    # A provisional purchase can get a different instance ID on the client.
    # Carry its progress into the actual entity and remove the provisional copy.
    replaced = set()
    for key, entity in entities(current):
        if key in native:
            preserve_entity_progress(native[key], entity, key[1])
            if key not in baseline_keys:
                replaced.add(key)
        else:
            match = placements.get(placement(key[0], key[1], entity))
            if match is not None and (key in built or key not in baseline_keys):
                preserve_entity_progress(match[1], entity, key[1])
                replaced.add(key)
                if key in built:
                    built.remove(key)
                    built.add(match[0])
            elif key in built and key[0] in areas:
                areas[key[0]].setdefault(key[1], []).append(deepcopy(entity))
            elif key in baseline_keys:
                replaced.add(key)
    for island in current["islands"]:
        for kind in ("monsters", "structures", "decorations"):
            if kind in island:
                island[kind][:] = [
                    e for e in island[kind]
                    if (island["id"], kind, e["instance_id"], e["databasae_id"]) not in replaced
                ]

    # Keep a separate baseline so a later native snapshot only changes what
    # the game actually changed after its previous checkpoint.
    merge_into_save(save, {"islands": baseline}, {"islands": snapshot})
    save["ios_island_baseline"] = native_baseline
    save["ios_placed_entities"] = [list(key) for key in sorted(built)]


def structure_commands(upgrades, save, commands):
    structures = {
        entity["instance_id"]: (database, entity)
        for (_, kind, _, database), entity in entities(save["sync_data"]["islands"])
        if kind == "structures"
    }
    if not structures:
        return
    previous = save.pop("ios_castle_upgrades", {})
    events = save.setdefault("ios_structure_upgrades", previous)
    for command in commands:
        if command.get("command") == PURCHASE_AND_RUN:
            command = command.get("child")
            if not isinstance(command, dict):
                continue
        entity_id = command.get("entity")
        timestamp = nonnegative(command.get("when"))
        if entity_id not in structures or not timestamp:
            continue
        code = command.get("command")
        if code not in (STRUCTURE_ADD_SLOT, CRAFT_ADD, CRAFT_COLLECT, CRAFT_CANCEL):
            continue
        database, building = structures[entity_id]
        state = events.setdefault(str(entity_id), {})
        if code == STRUCTURE_ADD_SLOT:
            if timestamp <= state.get("last_slot", 0):
                continue
            # A native checkpoint taken after this command already includes it.
            if timestamp > save.get("ios_island_snapshot_ms", 0):
                craft = building.get("craft")
                if isinstance(craft, dict):
                    craft["slots"] = nonnegative(craft.get("slots")) + 1
            state["last_slot"] = timestamp
            continue
        if code == CRAFT_ADD:
            if timestamp <= state.get("last_add", state.get("last", 0)) or timestamp < state.get("last_finish", 0):
                continue
            target = upgrades.get(str(database), {}).get(str(command.get("recipe")))
            if target is None:
                continue
            if target == 0 and timestamp > save.get("ios_island_snapshot_ms", 0):
                target = nonnegative(building.get("level")) + 1
            if target > nonnegative(building.get("level")):
                state["target"] = target
                state["last_add"] = timestamp
        elif command.get("slot") == 0:
            if timestamp <= state.get("last_finish", state.get("last", 0)) or timestamp < state.get("last_add", 0):
                continue
            target = state.pop("target", None)
            if target is not None:
                if code == CRAFT_COLLECT and target > building["level"]:
                    building["level"] = target
                    logger.info("Building upgrade saved: instance=%s level=%s", entity_id, target)
                state["last_finish"] = timestamp


def place_purchased_entity(bridge, save, command, replay):
    item = command.get("item")
    if type(item) is not int or item <= 0:
        return
    kind = bridge._placeable_map().get(item) or "structure"
    kind = {"monster": "monsters", "decoration": "decorations"}.get(kind, "structures")
    islands = save["sync_data"]["islands"]["islands"]
    target = next((island for island in islands if island.get("id") == command.get("island")), None)
    if target is None:
        return
    grid, x, y = command.get("grid", 3), command.get("x", 0), command.get("y", 0)
    when = nonnegative(command.get("when"))
    purchase = json.dumps([when, target["id"], item, grid, x, y])
    processed = save.setdefault("ios_purchase_events", {})
    if purchase in processed:
        return
    placed = next((
        e for e in target.get(kind, ())
        if e.get("databasae_id") == item and (e.get("grid_id"), e.get("x"), e.get("y")) == (grid, x, y)
    ), None)
    if placed is None:
        if replay and when <= save.get("ios_island_snapshot_ms", 0):
            return
        bridge._cmd_entity_buy(save, command, kind=kind)
        placed = target[kind][-1]
    key = [target["id"], kind, placed["instance_id"], item]
    receipts = save.setdefault("ios_placed_entities", [])
    if key not in receipts:
        receipts.append(key)
    processed[purchase] = True


def sell_entity(bridge, save, command):
    for key, _ in entities(save["sync_data"]["islands"]):
        if key[2] != command.get("entity"):
            continue
        key = list(key)
        receipts = save.setdefault("ios_placed_entities", [])
        if key in receipts:
            receipts.remove(key)
        sold = save.setdefault("ios_sold_entities", [])
        if key not in sold:
            sold.append(key)
        break
    bridge._cmd_entity_sell(save, command)


def submit_island_commands(upgrades, bridge, save, commands, replay=False):
    extra = []
    for command in commands:
        if not isinstance(command, dict):
            continue
        if command.get("command") == PURCHASE_AND_RUN:
            command = command.get("child")
            if not isinstance(command, dict):
                continue
        code = command.get("command")
        if code == ENTITY_BUY:
            place_purchased_entity(bridge, save, command, replay)
        elif code == ENTITY_SELL:
            sell_entity(bridge, save, command)
        elif not replay:
            handler = bridge.COMMAND_HANDLERS.get(code)
            if handler:
                extra.extend(handler(save, command) or ())
        structure_commands(upgrades, save, (command,))
    return extra


class LiveCheckpoint:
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
            try:
                if save is None:
                    save = json.loads(self.save_path.read_bytes())
                restored = restore_native_progress(self.documents, save, self.bridge.merge_into_save)
                if restored:
                    self.bridge.write_save(save)
                    logger.info("Live save checkpoint: %s sections", restored)
                self.last = stamp
            except (OSError, KeyError, TypeError, ValueError):
                logger.info("Could not import live checkpoint")


def restore_native_progress(documents, save, merge_into_save):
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
        file = directory / filename
        snapshot, digest = read_snapshot(file)
        if (snapshot is None or imported.get(section) == digest
            or not isinstance(snapshot.get(key), shape)):
            continue
        if section == "islands":
            merge_islands(save, snapshot, merge_into_save)
            try:
                save["ios_island_snapshot_ms"] = file.stat().st_mtime_ns // 1_000_000
            except OSError:
                pass
        else:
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


def prepare_login(documents, order_items, upgrades, bridge, save):
    restored = restore_native_progress(documents, save, bridge.merge_into_save)
    if "islands" not in save.get("ios_native_snapshots", {}):
        bridge.repair_islands(save)
    if "ios_island_baseline" not in save:
        save["ios_island_baseline"] = deepcopy(save["sync_data"]["islands"])
    profile = save.get("user_game_id", "")
    if isinstance(profile, str) and PROFILE_ID.fullmatch(profile):
        state, _ = read_snapshot(documents / "playerState" / profile / "state.sav")
        if state is not None and isinstance(state.get("currentQueue"), dict):
            submit_island_commands(upgrades, bridge, save,
                                   state["currentQueue"].get("commands", ()), replay=True)
    added = fill_monster_wants(save, order_items)
    logger.info("Save sync: %s sections; player level=%s; Monster Wants added=%s",
                restored, save["sync_data"]["player_info"]["level"], added)
