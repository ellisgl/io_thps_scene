#############################################
# THPS2 LEVEL EXPORT (THPSource2 MOD)
#############################################
# Writes the scene as a THPS2 level that replaces one of the game's level slots, as a
# THPSource2 mod: Mods/<mod>/mod.ini and, in Mods/<mod>/Data, the slot's trigger file
# (<slot>_T.TRG), the level's geometry (<BASE>.PSX) and its textures (<BASE>_L.PSX).
# Meshes become the level's faces, their images its textures, Restart empties its start
# points, and rail curves and autorail edges its rails. The formats are written by
# thps2_level.py, thps2_psx.py and thps2_trg.py.

import base64
import bpy
import bmesh
import json
import math
import os
import re
import struct
import numpy as np
from bpy.props import *
from . constants import ADDON_NAME, FACE_FLAGS
from . import thps2_level as lv
from . import thps2_trg as tg
from . import_thps2_park import blender_to_game

MAX_BASE_NAME = 6           # the texture library adds "_L"; the game's names are at most 8
MAX_NODE_NAME = 31
DEFAULT_BASE = "SkCust"
DEFAULT_SLOT = "12"         # Warehouse, the first level of the career
TWO_PLAYER_TYPES = ("Player2", "Multiplayer", "Team")
RAIL_TRIGGER_PROP = "thps2_rail_trigger"   # curve: the rail's trigger word (kind, players, off)
RESTART_SCRIPT_PROP = "thps2_restart_script"  # restart empty: an imported restart's script (JSON)
MAX_RESTART_NAMES = 19      # the game keeps up to 19 names for its restart menu
AUTOEXEC_PROP = "thps2_autoexec"            # scene: an imported level's autoexec script (JSON)
NODE_INDEX_PROP = "thps2_node_index"
MODEL_PROP = lv.MODEL_PROP
TRG_SOURCE_PROP = "thps2_trg_source"        # scene: the imported trigger file (base64) ...
TRG_NAME_PROP = "thps2_trg_name"            # scene: ... and its name ("SKPH_T")
RAIL_NODES_PROP = "thps2_rail_nodes"        # rail curve: per spline, the imported nodes and their points (JSON)
TRIGGER_PROP = "thps2_trigger"              # object: an imported trigger zone's script and links (JSON)        # restart empty: its node's place in the imported file


# METHODS
#############################################
def exe_path(context):
    prefs = context.preferences.addons[ADDON_NAME].preferences
    return bpy.path.abspath(prefs.thps2_exe_path) if prefs.thps2_exe_path else ""


def default_mods_folder(context):
    """<install>/Mods for an exe at <install>/Data/Game/THawk2.exe (THPSource2's layout)."""
    exe = exe_path(context)
    if not exe:
        return ""
    game = os.path.dirname(exe)
    if os.path.basename(game).lower() == "game" and os.path.basename(os.path.dirname(game)).lower() == "data":
        return os.path.join(os.path.dirname(os.path.dirname(game)), "Mods")
    return ""


_slot_cache = {}


def level_slots(context):
    exe = exe_path(context)
    if not exe or not os.path.isfile(exe):
        return []
    key = (exe, os.path.getmtime(exe))
    if key not in _slot_cache:
        try:
            _slot_cache[key] = lv.level_slots(exe)
        except Exception as e:
            print("THPS2 level slots:", e)
            _slot_cache[key] = []
    return _slot_cache[key]


def _slot_items(self, context):
    slots = level_slots(context)
    if not slots:
        return [("NONE", "(set THawk2.exe in the add-on preferences)", "")]
    _slot_items.cache = [(str(s.index), s.name, "Replaces {} ({})".format(s.name, s.trg)) for s in slots]
    return _slot_items.cache


def _ascii_name(text, limit=MAX_NODE_NAME):
    text = re.sub(r"[^A-Za-z0-9_ ]", "_", text.encode("ascii", "replace").decode("ascii"))
    return text[:limit] or "Restart"


def exported_objects(context, only_selected):
    obs = context.selected_objects if only_selected else context.view_layer.objects
    return [ob for ob in obs if ob.visible_get() and getattr(ob, "thug_export_scene", True)]


#----------------------------------------------------------------------------------
#- Textures
#----------------------------------------------------------------------------------
def material_image(mat):
    """The image a material shows: its THUG texture slot, else its first Image node."""
    if mat is None:
        return None
    try:
        tex = mat.th_texture_slots[0].texture
        image = getattr(tex, "image", None)
        if image:
            return image
    except (AttributeError, IndexError):
        pass
    if mat.node_tree:
        for node in mat.node_tree.nodes:
            if node.type == 'TEX_IMAGE' and node.image:
                return node.image
    return None


def fitted_size(width, height):
    """The size an image is written at: as it is, or scaled down to fit 256 x 256 (texture
    coordinates are bytes). The game's own textures are not all powers of two."""
    scale = min(1.0, lv.MAX_TEXTURE_SIZE / max(width, height))
    return max(1, int(width * scale)), max(1, int(height * scale))


def image_pixels(image, warnings):
    """(width, height, rows from the top as (r, g, b, a) bytes) for `image`, scaled down
    to fit 256 x 256 if it is larger."""
    width, height = image.size
    if width == 0 or height == 0:
        raise ValueError("Image {} has no pixels (is its file missing?)".format(image.name))
    new_w, new_h = fitted_size(width, height)
    source = image
    if (new_w, new_h) != (width, height):
        warnings.append("Image {} ({}x{}) was scaled to {}x{}".format(image.name, width, height, new_w, new_h))
        source = image.copy()
        source.scale(new_w, new_h)
    try:
        buf = np.empty(new_w * new_h * 4, dtype=np.float32)
        source.pixels.foreach_get(buf)
    finally:
        if source is not image:
            bpy.data.images.remove(source)
    rgba = np.clip(np.round(buf.reshape(new_h, new_w, 4)[::-1] * 255), 0, 255).astype(np.uint8)
    return new_w, new_h, [tuple(p) for p in rgba.reshape(-1, 4).tolist()]


class TextureCache:
    def __init__(self):
        self.library = lv.TextureLibrary()
        self.by_image = {}

    def get(self, image, warnings):
        """(checksum, width, height) of `image` in the library (None if it cannot be read)."""
        if image.name not in self.by_image:
            try:
                width, height, pixels = image_pixels(image, warnings)
                checksum = self.library.add(image.name, width, height, pixels)
                self.by_image[image.name] = (checksum, width, height)
            except Exception as e:
                warnings.append("Image {} left out: {}".format(image.name, e))
                self.by_image[image.name] = None
        return self.by_image[image.name]


#----------------------------------------------------------------------------------
#- Faces
#----------------------------------------------------------------------------------
def _texels(uvs, width, height):
    """Blender UVs -> texel (u, v) bytes for one face: v counts down from the image's top
    (as the PSX importer reads them), shifted by whole tiles to start at 0. A coordinate on
    the face's far edge exactly at a tile boundary is pulled in by one texel, as the game's
    own levels have it (0..63 across a 64 texel texture). Returns (texels, clamped)."""
    tx = [u * width for u, v in uvs]
    ty = [-v * height for u, v in uvs]
    out = []
    clamped = False
    for values, size in ((tx, width), (ty, height)):
        shift = math.floor(min(values) / size + 1e-6) * size
        values = [round(t - shift) for t in values]
        top = max(values)
        if top > 0 and top % size == 0 and top > min(values):
            values = [t - 1 if t == top else t for t in values]
        if max(values) > 255:
            clamped = True
            values = [min(t, 255) for t in values]
        out.append(values)
    return list(zip(out[0], out[1])), clamped


def _color_layer(bm, mesh):
    """The loop colour layer to use: "color" (the PSX importer's), else the active one."""
    names = ["color"]
    if mesh.color_attributes.active_color:
        names.append(mesh.color_attributes.active_color.name)
    for name in names:
        for layers in (bm.loops.layers.color, bm.loops.layers.float_color):
            layer = layers.get(name)
            if layer is not None:
                return layer
    return None


# How far (1/4096 units) an imported object may be from its stored place and still count as
# unmoved: the float location drifts by a few
UNMOVED = 64


def imported_origin(ob):
    """(origin in game units, PsxObject fields or None) for `ob`: an imported object that
    has not been moved goes back exactly where it was, with its own fields."""
    origin = blender_to_game(ob.matrix_world.translation)
    stored = ob.get(lv.OBJECT_PROP)
    try:
        stored = [int(v) for v in stored] if stored is not None else None
    except (TypeError, ValueError):
        stored = None
    if not stored or len(stored) != 6:
        return origin, None
    if any(abs(origin[k] * 4096 - stored[k]) > UNMOVED for k in range(3)):
        return origin, tuple(stored[3:])
    return tuple(v / 4096 for v in stored[:3]), tuple(stored[3:])


def mesh_faces(context, ob, builder, textures, counts, warnings, keep_name=False):
    # The object becomes one model at its own location where it fits. A trigger zone's model
    # gets its name back (its command point finds it by it); with the imported level's other
    # nodes kept (`keep_name`), every imported model does, as they find theirs by them too.
    name = zone_key(ob)
    if name is None and keep_name and ob.get(MODEL_PROP):
        try:
            name = int(ob[MODEL_PROP], 16) & 0xffffffff
        except (TypeError, ValueError):
            name = None
    origin, fields = imported_origin(ob)
    builder.set_group(ob.name, origin=origin, name=name, fields=fields)
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = ob.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.transform(ob.matrix_world)
        if ob.matrix_world.determinant() < 0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
        ngons = [f for f in bm.faces if len(f.verts) > 4]
        if ngons:
            bmesh.ops.triangulate(bm, faces=ngons)
        uv_layer = bm.loops.layers.uv.active
        color_layer = _color_layer(bm, mesh)
        collision_layer = bm.faces.layers.int.get("collision_flags")
        flags_layer = bm.faces.layers.int.get("thps2_face_flags")
        surface_layer = bm.faces.layers.int.get("thps2_surface")
        normal_layer = bm.faces.layers.float_vector.get("thps2_normal")
        materials = [slot.material for slot in ob.material_slots]
        zone = is_kill_zone(ob)
        for f in bm.faces:
            mat = materials[f.material_index] if f.material_index < len(materials) else None
            collision = f[collision_layer] if collision_layer else 0
            invisible = bool(
                (mat is not None and mat.name.startswith("THPS2_Invisible"))
                or (flags_layer and f[flags_layer] & lv.FLAGS_INVISIBLE)
                or collision & FACE_FLAGS["mFD_INVISIBLE"])
            loops = list(f.loops)[::-1]           # the game winds faces the other way
            points = [blender_to_game(l.vert.co) for l in loops]
            texture = texels = None
            image = None if invisible else material_image(mat)
            if image is not None and uv_layer is not None:
                entry = textures.get(image, warnings)
                if entry:
                    texture, width, height = entry
                    texels, clamped = _texels([tuple(l[uv_layer].uv) for l in loops], width, height)
                    if clamped:
                        counts["clamped"] += 1
            colors = None
            if color_layer is not None:
                colors = [tuple(max(0, min(255, round(c * 128))) for c in tuple(l[color_layer])[:3]) for l in loops]
            surface = lv.collision_to_surface(collision, f[surface_layer] if surface_layer else 0)
            if zone:
                # a zone's faces only mark it: not solid, not drawn
                surface = (surface & ~(lv.SURFACE_NON_COLLIDABLE | lv.SURFACE_TRIGGER)) | lv.SURFACE_TRIGGER
                invisible, texture, texels = True, None, None
            builder.add(lv.LevelFace(points, uvs=texels, texture=texture, colors=colors, surface=surface,
                                     invisible=invisible, group=ob.name,
                                     flags=f[flags_layer] if flags_layer else None,
                                     normal=tuple(f[normal_layer]) if normal_layer else None))
            counts["faces"] += 1
            if zone:
                # the game only finds a trigger face from its front: a zone works from both sides
                builder.add(lv.LevelFace(points[::-1], colors=colors[::-1] if colors else None, surface=surface,
                                         invisible=True, group=ob.name))
                counts["faces"] += 1
        bm.free()
    finally:
        evaluated.to_mesh_clear()


#----------------------------------------------------------------------------------
#- Nodes: start points and rails
#----------------------------------------------------------------------------------
def is_kill_zone(ob):
    return getattr(ob, "thps2_zone", "NONE") == "KILL"


def zone_key(ob):
    """The model name checksum of a trigger zone's object (an imported zone keeps its own),
    or None."""
    if is_kill_zone(ob):
        return lv.name_checksum("zone " + ob.name)
    key = ob.get(MODEL_PROP)
    if not key or not ob.get(TRIGGER_PROP):
        return None
    try:
        return int(key, 16) & 0xffffffff
    except (TypeError, ValueError):
        return None


def trigger_nodes(objects, restart_index, restart_by_object, p1_index, warnings, imported=True):
    """Command points (type 6) of the trigger zones among `objects`. A kill zone sends the
    skater to its restart (the Player 1 start if it has none), as the game's own do. An
    imported zone's links are turned from the imported file's node indices to
    `restart_index`'s (links to nodes the export does not write are dropped); one that puts
    the skater back at a start point (KILLBRUCE) and has lost that start point is left out."""
    nodes, seen, lost = [], set(), 0
    for ob in objects:
        key = zone_key(ob)
        if key is None or key in seen:
            continue
        if is_kill_zone(ob):
            target = ob.thps2_zone_restart
            link = restart_by_object.get(target.name) if target is not None else None
            if link is None:
                if target is not None:
                    warnings.append("{}: its restart {} is not exported; it sends the skater to the Player 1 start".format(ob.name, target.name))
                link = p1_index
            seen.add(key)
            nodes.append(tg.TriggerNode(key, [(tg.OP_KILL_SKATER, None), (tg.OP_SEND_PULSE, None)], [link]))
            continue
        if not imported:
            continue            # (the imported file's own command points are kept as they were)
        try:
            stored = json.loads(ob[TRIGGER_PROP])
            commands = tg.script_from_json(stored["script"])
        except (ValueError, TypeError, KeyError, IndexError):
            warnings.append("{}: its trigger script could not be read".format(ob.name))
            continue
        links = [restart_index[i] for i in stored.get("links", []) if i in restart_index]
        if any(op == tg.OP_KILL_SKATER for op, _ in commands) and len(links) != 1:
            lost += 1
            continue
        seen.add(key)
        nodes.append(tg.TriggerNode(key, commands, links))
    if lost:
        warnings.append("{} trigger zones that send the skater to a start point were left out: their start point is not exported".format(lost))
    return nodes


def restart_objects(objects):
    return [ob for ob in objects if ob.type == 'EMPTY'
            and getattr(getattr(ob, "thug_empty_props", None), "empty_type", "") == 'Restart']


def restart_yaw(ob):
    """The game's yaw (4096 a turn) for an empty: its -Y axis is the way the skater faces,
    as THUG restarts are placed. The game's angle 0 faces game -Z (Blender -Y) and 1024
    faces game -X (Blender -X), so the angle turns the other way to Blender's."""
    angle = ob.matrix_world.to_euler('XYZ').z
    return int(round(-angle * 4096 / (2 * math.pi))) % 4096


def restart_commands(ob, level, menu, exported=()):
    """The script of a restart: an imported restart's own (its level name replaced, and its
    restart menu too unless all of its names are in `exported`), or the one RestartNode
    writes."""
    exported = set(exported)
    stored = ob.get(RESTART_SCRIPT_PROP)
    if not stored:
        return None
    try:
        commands = tg.script_from_json(json.loads(stored))
    except (ValueError, TypeError, IndexError):
        return None
    out = []
    for opcode, operand in commands:
        if opcode == tg.OP_LOAD_LEVEL:
            operand = level
        elif opcode == tg.OP_RESTART_NAMES:
            # its own menu (horse restarts list the horse ones) while every name is still there
            if not (operand and all(n in exported for n in operand)):
                operand = list(menu)
        out.append((opcode, operand))
    return out


def restart_nodes(restarts, level, warnings):
    """(nodes, one-player start name, two-player start name). Imported restarts keep their
    trigger file order and their names, duplicates included: the game takes the first node
    of a name, so a stock level's starts stay where they were. New restarts follow them,
    primary first, and get names of their own."""
    taken, named = set(), []
    def unique(name):
        base, n = name, 2
        while name.lower() in taken:
            suffix = "_{}".format(n)
            name = base[:MAX_NODE_NAME - len(suffix)] + suffix
            n += 1
        taken.add(name.lower())
        return name
    def order(ob):
        index = ob.get(NODE_INDEX_PROP)
        if index is not None:
            return (0, index, False, "")
        return (1, 0, not ob.thug_restart_props.primary_restart, ob.name)
    p1 = p2 = None
    for ob in sorted(restarts, key=order):
        props = ob.thug_restart_props
        name = props.restart_name or ob.name
        if props.restart_type == "Horse" and not name.lower().startswith("ho_"):
            name = "Ho_" + name
        name = _ascii_name(name)
        if ob.get(NODE_INDEX_PROP) is not None:
            taken.add(name.lower())
        else:
            name = unique(name)
        named.append((ob, name))
        if p1 is None and props.restart_type == "Player1":
            p1 = name
        if p2 is None and props.restart_type in TWO_PLAYER_TYPES:
            p2 = name
    if named and p1 is None:
        p1 = named[0][1]
        warnings.append("No Player 1 restart: the game starts at {}".format(p1))
    if named and p2 is None:
        p2 = p1
    # The restart menu: the one-player start first
    full_menu = sorted(dict.fromkeys(name for _ob, name in named), key=lambda n: n != p1)
    menu = full_menu[:MAX_RESTART_NAMES]
    exported = [n for _ob, n in named]
    nodes, generated = [], False
    for ob, name in named:
        position = blender_to_game(ob.matrix_world.translation)
        commands = restart_commands(ob, level, menu, exported)
        if commands is None or any(op == tg.OP_RESTART_NAMES and operand == menu for op, operand in commands):
            generated = True        # (this restart shows the menu made here, not its own)
        node = tg.RestartNode(name, position, (0, restart_yaw(ob), 0), level=level, names=menu, commands=commands)
        node.source = ob
        nodes.append(node)
    if generated and len(full_menu) > MAX_RESTART_NAMES:
        warnings.append("The game's restart menu holds {} restarts; {} are left out of it".format(
            MAX_RESTART_NAMES, len(full_menu) - MAX_RESTART_NAMES))
    return nodes, p1, p2


def curve_rails(ob):
    """Point chains (game coordinates, closed) of a rail curve's splines."""
    rails = []
    for spline in ob.data.splines:
        if spline.type == 'BEZIER':
            points = [p.co for p in spline.bezier_points]
        else:
            points = [p.co.to_3d() for p in spline.points]
        chain = [blender_to_game(ob.matrix_world @ co) for co in points]
        if len(chain) >= 2:
            rails.append((chain, spline.use_cyclic_u, int(ob.get(RAIL_TRIGGER_PROP, 0)) & 0xffff))
    return rails


def mesh_autorails(ob):
    from .autorail import _get_autorails
    rails = []
    for rail in _get_autorails(ob):
        chain = [blender_to_game(p.position) for p in rail.points]
        closed = rail.is_cyclical()
        if closed:
            chain = chain[:-1]
        if len(chain) >= 2:
            rails.append((chain, closed, 0))
    return rails


def rail_nodes(rails, first_index, extended):
    """Rail nodes for `rails` ((points, closed, trigger word) each), numbered from
    `first_index`, in the layout of the replaced level (see tg.rail_nodes_extended)."""
    nodes = []
    for chain, closed, trigger in rails:
        start = first_index + len(nodes)
        for i, position in enumerate(chain):
            if i + 1 < len(chain):
                links = [start + i + 1]
            else:
                links = [start] if closed else []
            nodes.append(tg.RailNode(position, links, trigger=trigger, extended=extended))
    return nodes


#----------------------------------------------------------------------------------
#- The export
#----------------------------------------------------------------------------------
def build_level(context, objects, base, slot, keep_objects=False):
    """(level Psx, texture library Psx, Trg, warnings, summary) for `objects`."""
    warnings = []
    counts = {"faces": 0, "clamped": 0}
    builder = lv.LevelBuilder()
    textures = TextureCache()
    source = carried_source(context.scene, slot)
    mesh_rails, rail_curves = [], []
    for ob in objects:
        if ob.type == 'MESH':
            mesh_faces(context, ob, builder, textures, counts, warnings, keep_name=source is not None)
            mesh_rails += mesh_autorails(ob)
        elif ob.type == 'CURVE' and getattr(ob, "thug_path_type", "") == "Rail":
            rail_curves.append(ob)
    if not builder.faces:
        raise ValueError("Nothing to export: no visible mesh faces")
    if counts["clamped"]:
        warnings.append("{} faces repeat their texture more than a byte of texture coordinates holds; their UVs were clamped".format(counts["clamped"]))

    restarts = restart_objects(objects)
    if not restarts:
        raise ValueError("Add a Restart empty (Add > Empty, then set its THUG node type to Restart) where the skater starts")
    level = lv.LevelBuilder.build(builder)
    library = textures.library.build()

    nodes, p1, p2 = restart_nodes(restarts, base, warnings)
    autoexec = autoexec_node(context.scene, slot, base, p1, p2, keep_objects)
    extended = tg.rail_nodes_extended(slot.index)
    if source is not None:
        def autoexec_2p(commands):
            return swapped_autoexec(commands, base, p1, p2, keep_objects, add_starts=False)
        trg, rails, zones = carried_trg(source, autoexec, autoexec_2p, nodes, p1, objects, mesh_rails, rail_curves,
                                        extended, warnings)
    else:
        rails = mesh_rails + [rail for ob in rail_curves for rail in curve_rails(ob)]
        trg = tg.Trg()
        trg.nodes = [autoexec] + nodes
        restart_index, restart_by_object, p1_index = _restart_indices(trg.nodes, p1)
        trg.nodes += rail_nodes(rails, len(trg.nodes), extended)
        zones = trigger_nodes(objects, restart_index, restart_by_object, p1_index, warnings)
        trg.nodes += zones
        trg.nodes.append(tg.TerminatorNode())
    summary = "{} faces in {} models, {} textures, {} start points, {} rails, {} trigger zones".format(
        counts["faces"], len(level.models), len(library.textures), len(nodes), len(rails), len(zones))
    if source is not None:
        summary += " (the level's other nodes kept)"
    return level, library, trg, warnings, summary


def _restart_indices(trg_nodes, p1):
    """({imported node index: new index}, {empty name: new index}, the Player 1 start's
    index) of the restart nodes among `trg_nodes`."""
    restart_index, restart_by_object, p1_index = {}, {}, None
    for k, node in enumerate(trg_nodes):
        ob = getattr(node, "source", None)
        if ob is None:
            continue
        imported = ob.get(NODE_INDEX_PROP)
        if imported is not None:
            restart_index.setdefault(imported, k)
        restart_by_object[ob.name] = k
        if node.name == p1 and p1_index is None:
            p1_index = k
    return restart_index, restart_by_object, p1_index if p1_index is not None else 1


def carried_source(scene, slot):
    """The imported trigger file's bytes, if the scene was imported from the level `slot`
    replaces (its other nodes are only valid over that level), else None."""
    name, data = scene.get(TRG_NAME_PROP), scene.get(TRG_SOURCE_PROP)
    if not name or not data or name.upper() != slot.trg.upper():
        return None
    try:
        return base64.b64decode(data)
    except (ValueError, TypeError):
        return None


def _same_rail(stored, current):
    chain, closed, trigger = current
    return (closed == stored.get("closed") and trigger == stored.get("trigger", trigger)
            and [[int(round(v)) for v in p] for p in chain] == stored.get("points"))


def carried_trg(data, autoexec, autoexec_2p, restarts, p1, objects, mesh_rails, rail_curves, extended, warnings):
    """The imported trigger file with this scene's start points, rails and new trigger zones
    in it. Every other node stays at its index, so their links still hold: objects, goals,
    gaps, cameras, the imported trigger zones. The start-up scripts are `autoexec` and,
    for two players, the stock one through `autoexec_2p`. An imported start point goes back to its own
    index with its own links; a rail the scene has not changed keeps its nodes; a start
    point or rail that is gone leaves a bare point (PointNode) in its place. New start
    points, rails and zones go at the end. Returns (Trg, rails written anew, zones)."""
    stock = tg.Trg.from_bytes(data)
    offsets = struct.unpack_from("<{}I".format(len(stock.nodes)), data, 12)
    nodes = list(stock.nodes)
    if nodes and nodes[-1].type == tg.NODE_TERMINATOR:
        nodes.pop()
    for i, node in enumerate(stock.nodes):
        if node.type == tg.NODE_AUTOEXEC:
            nodes[i] = autoexec
        elif node.type == tg.NODE_AUTOEXEC_2P:
            # the two-player start-up: the same swaps (`autoexec_2p`) on its own script
            try:
                nodes[i] = tg.ScriptNode(tg.NODE_AUTOEXEC_2P, autoexec_2p(tg.script_commands(node.data, offsets[i], 2)))
            except (tg.TrgFormatError, ValueError, IndexError, struct.error):
                warnings.append("The level's two-player start-up script could not be read; it is kept as it was")

    # Start points
    linked = {l for n in stock.nodes if n.type != tg.NODE_RESTART for l in (tg.any_node_links(n.data) or ())}
    placed, appended = set(), []
    for node in restarts:
        index = node.source.get(NODE_INDEX_PROP)
        if index is not None and 0 <= index < len(nodes) and stock.nodes[index].type == tg.NODE_RESTART \
                and index not in placed:
            node.links = tg.node_links(stock.nodes[index].data)
            nodes[index] = node
            placed.add(index)
        else:
            appended.append(node)
    for i, node in enumerate(stock.nodes):
        if node.type == tg.NODE_RESTART and i not in placed and i not in linked:
            nodes[i] = tg.PointNode(tg.restart_info(node.data, offsets[i])[0])
    kept_restarts = [i for i, n in enumerate(stock.nodes) if n.type == tg.NODE_RESTART and i not in placed and i in linked]
    if kept_restarts:
        warnings.append("{} start points the level's scripts use were kept, though they are not in the scene".format(len(kept_restarts)))

    # Rails: unchanged splines keep their nodes
    kept, rails = set(), list(mesh_rails)
    for ob in rail_curves:
        current = curve_rails(ob)
        try:
            stored = json.loads(ob.get(RAIL_NODES_PROP, "[]"))
        except ValueError:
            stored = []
        for k, rail in enumerate(current):
            if k < len(stored) and _same_rail(stored[k], rail):
                kept.update(stored[k]["nodes"])
            else:
                rails.append(rail)
    imported = {i for chain, _closed in tg.rail_chains(data) if len(chain) >= 2 for i in chain}
    for i in imported - kept:
        nodes[i] = tg.PointNode(tg.rail_info(stock.nodes[i].data, offsets[i])[0])

    # New things at the end
    nodes += appended
    restart_index, restart_by_object, p1_index = _restart_indices(nodes, p1)
    nodes += rail_nodes(rails, len(nodes), extended)
    zones = trigger_nodes(objects, restart_index, restart_by_object, p1_index, warnings, imported=False)
    nodes += zones
    nodes.append(tg.TerminatorNode())
    trg = tg.Trg()
    trg.nodes = nodes
    return trg, rails, zones


def _is_file(name, suffix):
    return isinstance(name, str) and name.lower().endswith(suffix)


def autoexec_node(scene, slot, base, p1, p2, keep_objects):
    """Node 0. For a scene with an imported level, that level's own autoexec script (its fog
    colour, its vehicles, ...) with the start points and texture library swapped for this
    level's; its objects file and texture library stay when `keep_objects` is set (the
    objects are textured from it). Otherwise the start points, this level's texture
    library and, with `keep_objects`, the replaced level's objects and textures."""
    stored = scene.get(AUTOEXEC_PROP)
    commands = None
    if stored:
        try:
            commands = tg.script_from_json(json.loads(stored))
        except (ValueError, TypeError, IndexError):
            commands = None
    if commands is None:
        libraries = [slot.base + "_L", base + "_L"] if keep_objects else [base + "_L"]
        return tg.AutoexecNode(p1, p2, libraries, slot.base + "_O" if keep_objects else None)
    return tg.ScriptNode(tg.NODE_AUTOEXEC, swapped_autoexec(commands, base, p1, p2, keep_objects))


def swapped_autoexec(commands, base, p1, p2, keep_objects, add_starts=True):
    """An imported autoexec script with this level's start points and texture library (and
    the start point commands if it has none, unless not `add_starts`)."""
    out, library_added = [], False
    for opcode, operand in commands:
        if opcode == tg.OP_START_RESTART:
            operand = p1
        elif opcode == tg.OP_TWO_PLAYER_RESTART:
            operand = p2
        elif opcode == tg.OP_LOAD_RESOURCE and (_is_file(operand, "_l") or _is_file(operand, "_l2")):
            if keep_objects:
                out.append((opcode, operand))
            if not library_added:
                out.append((opcode, base + "_L"))
                library_added = True
            continue
        elif opcode in (tg.OP_LOAD_RESOURCE, tg.OP_OBJECTS_NAME) and _is_file(operand, "_o") and not keep_objects:
            continue
        out.append((opcode, operand))
    if add_starts and not any(op == tg.OP_START_RESTART for op, _ in out):
        out.insert(0, (tg.OP_START_RESTART, p1))
    if add_starts and not any(op == tg.OP_TWO_PLAYER_RESTART for op, _ in out):
        out.insert(1, (tg.OP_TWO_PLAYER_RESTART, p2))
    if not library_added:
        out.append((tg.OP_LOAD_RESOURCE, base + "_L"))
    return out


def write_mod(folder, mod_name, slot, base, level, library, trg):
    """Writes the mod; returns its folder."""
    mod_dir = os.path.join(folder, mod_name)
    data_dir = os.path.join(mod_dir, "Data")
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(mod_dir, "mod.ini"), "w", newline="\r\n") as f:
        f.write("[Mod]\nName = {}\nEnabled = 1\n".format(mod_name))
    level.save(os.path.join(data_dir, base.upper() + ".PSX"))
    library.save(os.path.join(data_dir, base.upper() + "_L.PSX"))
    trg.save(os.path.join(data_dir, slot.trg.upper() + ".TRG"))
    return mod_dir


# OPERATORS
#############################################
class THPS2SceneToLevel(bpy.types.Operator):
    """Export the scene as a THPS2 level, as a THPSource2 mod that replaces one of the game's levels"""
    bl_idname = "export.thps2_scene_to_level"
    bl_label = "Export THPS2 Level (THPSource2 Mod)"
    bl_options = {'REGISTER'}

    directory: StringProperty(name="Mods Folder", subtype='DIR_PATH',
        description="THPSource2's Mods folder. The mod is written to a folder in it")
    filter_folder: BoolProperty(default=True, options={'HIDDEN'})
    mod_name: StringProperty(name="Mod Name", default="Custom Level",
        description="The mod's folder and the name THPSource2 lists it under")
    slot: EnumProperty(name="Replaces", items=_slot_items,
        description="The game level this one replaces: pick it in the game to play this level")
    base_name: StringProperty(name="File Name", default=DEFAULT_BASE, maxlen=MAX_BASE_NAME,
        description="The level's file names (<name>.PSX, <name>_L.PSX), at most 6 letters or digits")
    only_selected: BoolProperty(name="Selection Only", default=False)
    keep_objects: BoolProperty(name="Keep the Level's Objects", default=False,
        description="Also load the replaced level's objects (_O.PSX) and their textures. They are placed for that level: "
                    "turn this on for an edited copy of the same level")

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def invoke(self, context, event):
        if not self.directory:
            self.directory = default_mods_folder(context)
        if not self.properties.is_property_set("slot") and any(i[0] == DEFAULT_SLOT for i in _slot_items(self, context)):
            self.slot = DEFAULT_SLOT
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        slots = {str(s.index): s for s in level_slots(context)}
        slot = slots.get(self.slot)
        if slot is None:
            self.report({'ERROR'}, "Set your THawk2.exe in the add-on preferences (THPS2 parks): the game's levels are read from it.")
            return {'CANCELLED'}
        base = self.base_name.strip()
        if not re.fullmatch(r"[A-Za-z0-9_]{1,%d}" % MAX_BASE_NAME, base):
            self.report({'ERROR'}, "The file name must be 1 to {} letters, digits or _".format(MAX_BASE_NAME))
            return {'CANCELLED'}
        mod_name = self.mod_name.strip()
        if not mod_name or re.search(r'[\\/:*?"<>|]', mod_name):
            self.report({'ERROR'}, "The mod name must be a folder name")
            return {'CANCELLED'}
        folder = bpy.path.abspath(self.directory)
        if not folder or not os.path.isdir(folder):
            self.report({'ERROR'}, "Choose THPSource2's Mods folder")
            return {'CANCELLED'}
        objects = exported_objects(context, self.only_selected)
        try:
            level, library, trg, warnings, summary = build_level(context, objects, base, slot, self.keep_objects)
        except ValueError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        mod_dir = write_mod(folder, mod_name, slot, base, level, library, trg)
        for message in warnings:
            print("THPS2 level warning:", message)
        message = "{}: replaces {}. {}".format(mod_dir, slot.name, summary)
        print("THPS2 level:", message)
        if warnings:
            more = " (and {} more, see the console)".format(len(warnings) - 4) if len(warnings) > 4 else ""
            self.report({'WARNING'}, message + "\n" + "\n".join(warnings[:4]) + more)
        else:
            self.report({'INFO'}, message)
        return {'FINISHED'}


#----------------------------------------------------------------------------------
#- Trigger zones
#----------------------------------------------------------------------------------
def _is_restart(_self, ob):
    return ob.type == 'EMPTY' and getattr(getattr(ob, "thug_empty_props", None), "empty_type", "") == 'Restart'


class THPS2_PT_TriggerZone(bpy.types.Panel):
    bl_label = "THPS2 Trigger Zone"
    bl_region_type = "WINDOW"
    bl_space_type = "PROPERTIES"
    bl_context = "object"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return context.object is not None and context.object.type == 'MESH'

    def draw(self, context):
        ob = context.object
        layout = self.layout
        layout.prop(ob, "thps2_zone")
        if is_kill_zone(ob):
            layout.prop(ob, "thps2_zone_restart")
        elif ob.get(TRIGGER_PROP):
            layout.label(text="Keeps the trigger script of the level it was imported from", icon='INFO')


def register():
    bpy.types.Object.thps2_zone = EnumProperty(
        name="Zone",
        description="What touching this object does in a THPS2 level. A zone's faces are not solid and are not drawn",
        items=[("NONE", "None", "An ordinary object (an imported trigger zone keeps its own script)"),
               ("KILL", "Kill Zone", "Sends the skater back to a start point, as falling off a level does")],
        default="NONE")
    bpy.types.Object.thps2_zone_restart = PointerProperty(
        name="Restart", type=bpy.types.Object, poll=_is_restart,
        description="The Restart empty the kill zone sends the skater to (none: the Player 1 start)")


def unregister():
    del bpy.types.Object.thps2_zone_restart
    del bpy.types.Object.thps2_zone
