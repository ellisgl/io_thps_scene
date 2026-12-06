#############################################
# THPS2 LEVEL EXPORT (THPSource2 MOD)
#############################################
# Writes the scene as a THPS2 level that replaces one of the game's level slots, as a
# THPSource2 mod: Mods/<mod>/mod.ini and, in Mods/<mod>/Data, the slot's trigger file
# (<slot>_T.TRG), the level's geometry (<BASE>.PSX) and its textures (<BASE>_L.PSX).
# Meshes become the level's faces, their images its textures, Restart empties its start
# points, and rail curves and autorail edges its rails. The formats are written by
# thps2_level.py, thps2_psx.py and thps2_trg.py.

import bpy
import bmesh
import math
import os
import re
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


def _power_of_two(n):
    p = 1
    while p * 2 <= min(n, lv.MAX_TEXTURE_SIZE):
        p *= 2
    return p


def image_pixels(image, warnings):
    """(width, height, rows from the top as (r, g, b, a) bytes) for `image`, scaled down to
    a power of two up to 256 on a side if it is not one already."""
    width, height = image.size
    if width == 0 or height == 0:
        raise ValueError("Image {} has no pixels (is its file missing?)".format(image.name))
    new_w, new_h = _power_of_two(width), _power_of_two(height)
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


def _surface(collision):
    if collision & FACE_FLAGS["mFD_WALL_RIDABLE"]:
        return lv.SURFACE_WALLRIDE
    if collision & FACE_FLAGS["mFD_VERT"]:
        return lv.SURFACE_VERT
    if collision & FACE_FLAGS["mFD_NOT_SKATABLE"]:
        return lv.SURFACE_NOT_SKATEABLE
    return 0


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


def mesh_faces(context, ob, builder, textures, counts, warnings):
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
        materials = [slot.material for slot in ob.material_slots]
        for f in bm.faces:
            mat = materials[f.material_index] if f.material_index < len(materials) else None
            collision = f[collision_layer] if collision_layer else 0
            invisible = bool(
                (mat is not None and mat.name.startswith("THPS2_Invisible"))
                or (flags_layer and f[flags_layer] & lv.FLAGS_INVISIBLE)
                or collision & FACE_FLAGS["mFD_INVISIBLE"])
            if collision & FACE_FLAGS["mFD_NON_COLLIDABLE"]:
                counts["non_collidable"] += 1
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
            builder.add(lv.LevelFace(points, uvs=texels, texture=texture, colors=colors,
                                     surface=_surface(collision), invisible=invisible, group=ob.name))
            counts["faces"] += 1
        bm.free()
    finally:
        evaluated.to_mesh_clear()


#----------------------------------------------------------------------------------
#- Nodes: start points and rails
#----------------------------------------------------------------------------------
def restart_objects(objects):
    return [ob for ob in objects if ob.type == 'EMPTY'
            and getattr(getattr(ob, "thug_empty_props", None), "empty_type", "") == 'Restart']


def restart_yaw(ob):
    """The game's yaw (4096 a turn) for an empty: its -Y axis is the way the skater faces,
    as THUG restarts are placed. The game's angle 0 faces game -Z (Blender -Y) and 1024
    faces game -X (Blender -X), so the angle turns the other way to Blender's."""
    angle = ob.matrix_world.to_euler('XYZ').z
    return int(round(-angle * 4096 / (2 * math.pi))) % 4096


def restart_nodes(restarts, level, warnings):
    """(nodes, one-player start name, two-player start name)."""
    names, nodes = set(), []
    def unique(name):
        base, n = name, 2
        while name.lower() in names:
            suffix = "_{}".format(n)
            name = base[:MAX_NODE_NAME - len(suffix)] + suffix
            n += 1
        names.add(name.lower())
        return name
    p1 = p2 = None
    ordered = sorted(restarts, key=lambda ob: (not ob.thug_restart_props.primary_restart, ob.name))
    for ob in ordered:
        props = ob.thug_restart_props
        name = props.restart_name or ob.name
        if props.restart_type == "Horse" and not name.lower().startswith("ho_"):
            name = "Ho_" + name
        name = unique(_ascii_name(name))
        position = blender_to_game(ob.matrix_world.translation)
        nodes.append(tg.RestartNode(name, position, (0, restart_yaw(ob), 0), level=level, names=[name]))
        if p1 is None and props.restart_type == "Player1":
            p1 = name
        if p2 is None and props.restart_type in TWO_PLAYER_TYPES:
            p2 = name
    if nodes and p1 is None:
        p1 = nodes[0].name
        warnings.append("No Player 1 restart: the game starts at {}".format(p1))
    if nodes and p2 is None:
        p2 = p1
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
            rails.append((chain, spline.use_cyclic_u))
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
            rails.append((chain, closed))
    return rails


def rail_nodes(rails, first_index):
    nodes = []
    for chain, closed in rails:
        start = first_index + len(nodes)
        for i, position in enumerate(chain):
            if i + 1 < len(chain):
                links = [start + i + 1]
            else:
                links = [start] if closed else []
            nodes.append(tg.RailNode(position, links))
    return nodes


#----------------------------------------------------------------------------------
#- The export
#----------------------------------------------------------------------------------
def build_level(context, objects, base, slot, keep_objects=False):
    """(level Psx, texture library Psx, Trg, warnings, summary) for `objects`."""
    warnings = []
    counts = {"faces": 0, "non_collidable": 0, "clamped": 0}
    builder = lv.LevelBuilder()
    textures = TextureCache()
    rails = []
    for ob in objects:
        if ob.type == 'MESH':
            mesh_faces(context, ob, builder, textures, counts, warnings)
            rails += mesh_autorails(ob)
        elif ob.type == 'CURVE' and getattr(ob, "thug_path_type", "") == "Rail":
            rails += curve_rails(ob)
    if not builder.faces:
        raise ValueError("Nothing to export: no visible mesh faces")
    if counts["non_collidable"]:
        warnings.append("{} non-collidable faces were exported as solid (THPS2's flag for them is not known)".format(counts["non_collidable"]))
    if counts["clamped"]:
        warnings.append("{} faces repeat their texture more than a byte of texture coordinates holds; their UVs were clamped".format(counts["clamped"]))

    restarts = restart_objects(objects)
    if not restarts:
        raise ValueError("Add a Restart empty (Add > Empty, then set its THUG node type to Restart) where the skater starts")
    level = lv.LevelBuilder.build(builder)
    library = textures.library.build()

    nodes, p1, p2 = restart_nodes(restarts, base, warnings)
    trg = tg.Trg()
    objects_file = slot.base + "_O" if keep_objects else None
    trg.nodes = [tg.AutoexecNode(p1, p2, base + "_L", objects_file)] + nodes
    trg.nodes += rail_nodes(rails, len(trg.nodes))
    trg.nodes.append(tg.TerminatorNode())
    summary = "{} faces in {} models, {} textures, {} start points, {} rails".format(
        counts["faces"], len(level.models), len(library.textures), len(nodes), len(rails))
    return level, library, trg, warnings, summary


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
        description="Also load the replaced level's objects file (_O.PSX). They are placed for that level, not this one")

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
