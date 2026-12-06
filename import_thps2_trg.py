#############################################
# THPS2 LEVEL TRIGGER FILE (_T.TRG) IMPORT
#############################################
# The parts of a level's trigger file the THPS2 level export writes back: its start points
# (restart nodes) as Restart empties, its rails as Rail curves, and the scripts of its trigger
# zones (command points) on the objects whose models hold the zones' faces. Other nodes
# (goals, objects, sounds, cameras) are not imported. The file format is in thps2_trg.py.

import base64
import bpy
import json
import os
import math
import struct
from . import thps2_trg as tg
from . import_thps2_park import game_to_blender
from . export_thps2_level import RAIL_TRIGGER_PROP, RESTART_SCRIPT_PROP, AUTOEXEC_PROP, NODE_INDEX_PROP, MODEL_PROP, TRIGGER_PROP, \
    TRG_SOURCE_PROP, TRG_NAME_PROP, RAIL_NODES_PROP

EMPTY_SIZE = 40


def _collection(context, name):
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
        context.scene.collection.children.link(coll)
    return coll


def restart_rotation(yaw):
    """Blender Z rotation of a restart empty facing the game's `yaw` (see restart_yaw in
    export_thps2_level: the empty's -Y axis is the way the skater faces)."""
    return -yaw * 2 * math.pi / 4096


def import_triggers(context, trg, offsets):
    """Stores each command point's script and links on the imported objects of its model
    (found by the model's name checksum). Returns how many zones were stored."""
    by_model = {}
    for ob in context.scene.objects:
        key = ob.get(MODEL_PROP)
        if key:
            by_model.setdefault(int(key, 16), []).append(ob)
    zones = 0
    for node, offset in zip(trg.nodes, offsets):
        if node.type != tg.NODE_COMMAND_POINT:
            continue
        links, key, start = tg.trigger_info(node.data, offset)
        if key not in by_model:
            continue
        try:
            script = tg.script_to_json(tg.script_commands(node.data, offset, start))
        except (tg.TrgFormatError, ValueError, IndexError, struct.error):
            continue
        stored = json.dumps({"script": script, "links": links})
        for ob in by_model[key]:
            ob[TRIGGER_PROP] = stored
        zones += 1
    return zones


def import_trg(context, path, name):
    """Adds the start points and rails of the trigger file at `path` to a collection named
    after `name`, and the scripts of its trigger zones to the level's objects. Returns
    (start points, rails)."""
    with open(path, "rb") as f:
        data = f.read()
    trg = tg.Trg.from_bytes(data)
    offsets = struct.unpack_from("<{}I".format(len(trg.nodes)), data, 12)
    coll = _collection(context, "{} Nodes".format(name))
    p1, p2 = tg.start_names(data)
    try:
        autoexec = tg.autoexec_script(data)
    except (tg.TrgFormatError, ValueError, IndexError, struct.error):
        autoexec = None
    if autoexec is not None:
        context.scene[AUTOEXEC_PROP] = json.dumps(tg.script_to_json(autoexec))
    # The whole file: exported over the same level, its other nodes (objects, goals, gaps,
    # cameras, ...) are written back where they were
    context.scene[TRG_SOURCE_PROP] = base64.b64encode(data).decode("ascii")
    context.scene[TRG_NAME_PROP] = os.path.splitext(os.path.basename(path))[0].upper()

    import_triggers(context, trg, offsets)

    starts = 0
    for index, (node, offset) in enumerate(zip(trg.nodes, offsets)):
        if node.type != tg.NODE_RESTART:
            continue
        position, angles, restart = tg.restart_info(node.data, offset)
        try:
            script = json.dumps(tg.script_to_json(tg.restart_script(node.data, offset)))
        except (tg.TrgFormatError, ValueError, IndexError, struct.error):
            script = None
        ob = bpy.data.objects.new(restart, None)
        ob.empty_display_type = 'SINGLE_ARROW'
        ob.empty_display_size = EMPTY_SIZE
        ob.location = game_to_blender(position)
        # the arrow is +Z: lay it along -Y, then turn it to the restart's yaw
        ob.rotation_euler = (math.pi / 2, 0, restart_rotation(angles[1]))
        coll.objects.link(ob)
        ob.thug_empty_props.empty_type = 'Restart'
        props = ob.thug_restart_props
        props.restart_name = restart
        ob[NODE_INDEX_PROP] = index
        if script:
            ob[RESTART_SCRIPT_PROP] = script
        if restart == p1:
            props.restart_type = 'Player1'
            props.primary_restart = True
        elif restart == p2:
            props.restart_type = 'Player2'
        elif restart.lower().startswith("ho_"):
            props.restart_type = 'Horse'
        else:
            props.restart_type = 'Generic'
        starts += 1

    # One curve per trigger word, a spline per rail
    curves = {}
    rails = 0
    for chain, closed in tg.rail_chains(data):
        if len(chain) < 2:
            continue
        points, game_points, trigger = [], [], None
        for i in chain:
            position, _angles, word = tg.rail_info(trg.nodes[i].data, offsets[i])
            points.append(game_to_blender(position))
            game_points.append(list(position))
            if trigger is None:
                trigger = word
        if trigger not in curves:
            cd = bpy.data.curves.new("{} Rails".format(name), 'CURVE')
            cd.dimensions = '3D'
            label = "{} Rails".format(name) if trigger == 0 else "{} Rails 0x{:04x}".format(name, trigger)
            ob = bpy.data.objects.new(label, cd)
            coll.objects.link(ob)
            ob.thug_path_type = "Rail"
            if trigger:
                ob[RAIL_TRIGGER_PROP] = trigger
            curves[trigger] = ob
            ob[RAIL_NODES_PROP] = "[]"
        spline = curves[trigger].data.splines.new('POLY')
        spline.points.add(len(points) - 1)
        for point, co in zip(spline.points, points):
            point.co = (co[0], co[1], co[2], 1)
        spline.use_cyclic_u = closed
        stored = json.loads(curves[trigger][RAIL_NODES_PROP])
        stored.append({"nodes": chain, "points": game_points, "closed": closed, "trigger": trigger})
        curves[trigger][RAIL_NODES_PROP] = json.dumps(stored)
        rails += 1
    return starts, rails
