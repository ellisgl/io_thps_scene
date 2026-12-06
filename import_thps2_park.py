#############################################
# THPS2 CUSTOM PARK (.PRK) IMPORT
#############################################
# Builds a THPS2 park in the scene: the park editor's pieces from the theme's model
# library (SKED<n>.PSX), placed on the park's grid, with the floor the game generates
# under them and the surroundings for the park's size (SKED<n>_W<size>.PSX).
# The format and layout rules are in thps2_park.py; export is in export_thps2_park.py.

import bmesh
import bpy
import math
import os
from bpy.props import *
from . constants import ADDON_NAME
from . import thps2_park as tp
from . import_thps2 import import_psx_th2, load_texlib_for, find_file_ci, empty_texlib

PARK_PROP = "thps2_park"            # scene: the park as it was last read or written
PIECE_PROP = "thps2_piece"          # object: theme piece id (= model index in SKED<n>.PSX)
GAPS_PROP = "thps2_gaps"            # object: the gap ends on the piece, as item, end, item, end, ...
HIDDEN_PROP = "thps2_hidden_faces" # object: the piece has its own mesh, its library mesh less the faces the game hides
GAME_SCALE = 2.25                   # game units per Blender unit (from_thps_coords)


# METHODS
#############################################
def game_to_blender(v):
    # Same mapping as from_thps_coords: game y points down
    return (v[0] / GAME_SCALE, v[2] / GAME_SCALE, -v[1] / GAME_SCALE)


def blender_to_game(v):
    return (v[0] * GAME_SCALE, -v[2] * GAME_SCALE, v[1] * GAME_SCALE)


def library_collection_name(theme):
    return "THPS2 Library {}".format(tp.library_name(theme))


def piece_mesh_name(theme, piece_id, tables):
    return "{}_{:03d}_{}".format(tp.library_name(theme), piece_id, tables.name(piece_id, theme))


def park_data(scene):
    """The scene's stored park: a dict with name, data (the .prk bytes, hex) and data_dir."""
    data = scene.get(PARK_PROP)
    return data.to_dict() if data is not None and hasattr(data, "to_dict") else data


def stored_park(scene):
    data = park_data(scene)
    if not data or "data" not in data:
        return None
    return tp.Park.from_bytes(bytes.fromhex(data["data"]))


def store_park_data(scene, park, name, data_dir):
    scene[PARK_PROP] = {
        "name": name,
        "data": park.to_bytes().hex(),
        "data_dir": data_dir,
    }


def resolve_paths(context, fallback_dir):
    """(exe path, data folder) from the add-on preferences. With no data folder set, the
    folder the scene's park was imported from, then `fallback_dir`."""
    prefs = context.preferences.addons[ADDON_NAME].preferences
    exe = bpy.path.abspath(prefs.thps2_exe_path) if prefs.thps2_exe_path else ""
    if prefs.thps2_data_dir:
        data_dir = bpy.path.abspath(prefs.thps2_data_dir)
    else:
        stored = park_data(context.scene) or {}
        data_dir = stored.get("data_dir") or fallback_dir
    return exe, data_dir


class ParkLibrary:
    """What placing a theme's pieces needs: the piece tables (from THawk2.exe), the pieces'
    shapes (from SKED<n>.PSX) and the data folder."""
    def __init__(self, context, theme, fallback_dir=""):
        exe, self.data_dir = resolve_paths(context, fallback_dir)
        if not exe or not os.path.isfile(exe):
            raise tp.ParkFormatError("Set your THawk2.exe in the add-on preferences (THPS2 parks): the park editor's piece tables are read from it.")
        self.tables = tp.PieceTables.from_exe(exe)
        self.theme = theme
        self.lib_file = find_file_ci(self.data_dir, tp.library_name(theme) + ".psx")
        if not self.lib_file:
            raise tp.ParkFormatError("Cannot find {}.PSX in {}".format(tp.library_name(theme), self.data_dir))
        self.shapes = tp.library_shapes(os.path.join(self.data_dir, self.lib_file), self.tables, theme)


_library_cache = {}


def park_library(context, theme, fallback_dir=""):
    """A ParkLibrary, kept while the executable, the data folder and the library file stay
    the same."""
    exe, data_dir = resolve_paths(context, fallback_dir)
    key = (exe, data_dir, theme)
    lib = _library_cache.get(key)
    try:
        stamp = (os.path.getmtime(exe), os.path.getmtime(os.path.join(data_dir, lib.lib_file))) if lib else None
    except OSError:
        stamp = None
    if lib is None or stamp != lib.stamp:
        lib = ParkLibrary(context, theme, fallback_dir)
        lib.stamp = (os.path.getmtime(exe), os.path.getmtime(os.path.join(lib.data_dir, lib.lib_file)))
        _library_cache[key] = lib
    return lib


def load_library(context, operator, lib, load_tex=True):
    """The theme's piece meshes, keyed by piece id. They are loaded once per .blend file and
    kept, one object per piece, in an excluded 'THPS2 Library' collection; placing a piece
    in the park links its mesh."""
    theme = lib.theme
    coll_name = library_collection_name(theme)
    coll = bpy.data.collections.get(coll_name)
    if coll:
        meshes = {ob[PIECE_PROP]: ob.data for ob in coll.objects if PIECE_PROP in ob and ob.type == 'MESH'}
        if meshes:
            return meshes

    psx_file = lib.lib_file
    texlib = load_texlib_for(psx_file, lib.data_dir, context, operator, load_tex)
    mesh_list, _objects = import_psx_th2(psx_file, lib.data_dir, context, operator, texlib, {}, create_objects=False)

    coll = bpy.data.collections.new(coll_name)
    context.scene.collection.children.link(coll)
    meshes = {}
    for piece_id, mesh in enumerate(mesh_list):
        mesh.name = piece_mesh_name(theme, piece_id, lib.tables)
        ob = bpy.data.objects.new(mesh.name, mesh)
        ob[PIECE_PROP] = piece_id
        ob["thps2_theme"] = theme
        coll.objects.link(ob)
        meshes[piece_id] = mesh
    _set_excluded(context, coll, True)
    return meshes


def load_world(context, operator, park, data_dir, load_tex, collection):
    """The surroundings of the park's size, placed as the file places them."""
    world_file = find_file_ci(data_dir, tp.world_name(park) + ".psx")
    if not world_file:
        operator.report({'WARNING'}, "Cannot find {}.PSX; the park's surroundings are not imported".format(tp.world_name(park)))
        return 0
    # The surroundings use the theme library's textures
    lib_file = find_file_ci(data_dir, tp.library_name(park.theme) + "_l.psx")
    if load_tex and lib_file:
        texlib = load_texlib_for(lib_file, data_dir, context, operator, True)
    else:
        texlib = load_texlib_for(world_file, data_dir, context, operator, load_tex) if load_tex else empty_texlib()
    mesh_list, objects = import_psx_th2(world_file, data_dir, context, operator, texlib, {}, create_objects=False)
    for i, obj in enumerate(objects):
        mesh = mesh_list[obj["model_idx"]]
        ob = bpy.data.objects.new("{}_{:02d}".format(tp.world_name(park), i), mesh)
        ob.location = obj["position"]
        collection.objects.link(ob)
    return len(objects)


def _set_excluded(context, collection, excluded):
    def find(layer_coll):
        if layer_coll.collection == collection:
            return layer_coll
        for child in layer_coll.children:
            found = find(child)
            if found:
                return found
        return None
    layer_coll = find(context.view_layer.layer_collection)
    if layer_coll:
        layer_coll.exclude = excluded


def new_piece_object(lib, meshes, placement, collection, gap_ends=()):
    """An object for a placed piece (a tp.Placement), linking the library's mesh."""
    theme = lib.theme
    ob = bpy.data.objects.new(lib.tables.name(placement.piece_id, theme), meshes[placement.piece_id])
    ob.location = game_to_blender(placement.position)
    ob.rotation_euler = (0.0, 0.0, math.radians(90.0 * placement.rotation))
    ob[PIECE_PROP] = placement.piece_id
    ob["thps2_theme"] = theme
    ob["thps2_floor"] = placement.is_floor
    set_piece_cell(ob, placement.x, placement.z, placement.layer, placement.rotation, gap_ends)
    collection.objects.link(ob)
    return ob


def set_piece_cell(ob, x, z, layer, rotation, gap_ends=()):
    ob["thps2_cell"] = (x, z, layer)
    ob["thps2_rotation"] = rotation
    flat = [v for pair in gap_ends for v in pair]
    if flat:
        ob[GAPS_PROP] = flat
    elif GAPS_PROP in ob:
        del ob[GAPS_PROP]


def piece_gap_ends(ob):
    flat = list(ob.get(GAPS_PROP, []))
    return [(flat[i], flat[i + 1]) for i in range(0, len(flat) - 1, 2)]


def hide_between_pieces(lib, meshes, objects):
    """Gives each piece in `objects` the faces the game builds for it: a piece whose wall
    faces are covered by a neighbour's (tp.hidden_faces) gets its own copy of its library
    mesh without them; the others link the library mesh again. Returns the faces hidden."""
    for ob in objects:
        if ob.get(HIDDEN_PROP):
            old = ob.data
            ob.data = meshes[ob[PIECE_PROP]]
            del ob[HIDDEN_PROP]
            if old.users == 0:
                bpy.data.meshes.remove(old)
    pieces, by_name = [], {}
    for ob in objects:
        if ob.type != 'MESH' or ob.get("thps2_floor"):
            continue
        world = ob.matrix_world
        turn = world.to_3x3()
        origin = blender_to_game((0, 0, 0))
        faces = []
        for poly in ob.data.polygons:
            points = [blender_to_game(world @ ob.data.vertices[i].co) for i in poly.vertices]
            n = blender_to_game(turn @ poly.normal)
            faces.append((poly.index, points, tuple(n[k] - origin[k] for k in range(3))))
        pieces.append((ob.name, lib.tables.kind(ob[PIECE_PROP], lib.theme), faces))
        by_name[ob.name] = ob
    hidden = {}
    for name, index in tp.hidden_faces(pieces):
        hidden.setdefault(name, set()).add(index)
    for name, indices in hidden.items():
        ob = by_name[name]
        mesh = ob.data.copy()
        mesh.name = "{} (hidden)".format(ob.data.name)
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.faces[i] for i in indices], context='FACES_ONLY')
        bm.to_mesh(mesh)
        bm.free()
        ob.data = mesh
        ob[HIDDEN_PROP] = True
    return sum(len(v) for v in hidden.values())


def park_collections(context, name, create=True):
    """The park's collection and its Pieces and Floor children."""
    park_name = "THPS2 Park {}".format(name)
    park_coll = bpy.data.collections.get(park_name)
    if park_coll is None:
        if not create:
            return None, None, None
        park_coll = bpy.data.collections.new(park_name)
        context.scene.collection.children.link(park_coll)
    children = []
    for suffix in ("Pieces", "Floor"):
        child_name = "{} {}".format(name, suffix)
        child = bpy.data.collections.get(child_name)
        if child is None:
            child = bpy.data.collections.new(child_name)
            park_coll.children.link(child)
        children.append(child)
    return park_coll, children[0], children[1]


def build_floor(lib, meshes, park, collection):
    """Replace the objects in `collection` with the floor the game builds for `park`."""
    for ob in list(collection.objects):
        bpy.data.objects.remove(ob, do_unlink=True)
    count = 0
    for p in tp.layout(park, lib.tables, lib.shapes):
        if p.is_floor:
            new_piece_object(lib, meshes, p, collection)
            count += 1
    return count


def import_park(context, operator, filepath, load_tex=True, with_floor=True, with_world=True, hide_faces=True):
    park = tp.Park.load(filepath)
    lib = park_library(context, park.theme, os.path.dirname(filepath))
    meshes = load_library(context, operator, lib, load_tex)

    name = os.path.splitext(os.path.basename(filepath))[0]
    park_coll = bpy.data.collections.new("THPS2 Park {}".format(name))
    context.scene.collection.children.link(park_coll)
    name = park_coll.name[len("THPS2 Park "):]      # unique if the park was imported before
    _coll, pieces_coll, floor_coll = park_collections(context, name)

    gaps = tp.gaps_by_piece(park)
    counts = {"pieces": 0, "floor": 0, "world": 0, "hidden": 0}
    for p in tp.layout(park, lib.tables, lib.shapes):
        if p.is_floor:
            continue
        new_piece_object(lib, meshes, p, pieces_coll, gaps.get((p.x, p.z, p.layer), []))
        counts["pieces"] += 1
    if hide_faces:
        bpy.context.view_layer.update()
        counts["hidden"] = hide_between_pieces(lib, meshes, list(pieces_coll.objects))
    if with_floor:
        counts["floor"] = build_floor(lib, meshes, park, floor_coll)
    else:
        bpy.data.collections.remove(floor_coll)

    if with_world:
        world_coll = bpy.data.collections.new("{} World".format(name))
        park_coll.children.link(world_coll)
        counts["world"] = load_world(context, operator, park, lib.data_dir, load_tex, world_coll)

    store_park_data(context.scene, park, name, lib.data_dir)
    return park, counts


# OPERATORS
#############################################
class THPS2PrkToScene(bpy.types.Operator):
    bl_idname = "io.thps2_prk_to_scene"
    bl_label = "THPS2 Custom Park (.prk)"
    bl_options = {'REGISTER', 'UNDO'}

    filter_glob: StringProperty(default="*.prk", options={"HIDDEN"})
    filename: StringProperty(name="File Name")
    directory: StringProperty(name="Directory")
    load_tex: BoolProperty(name="Load textures", default=True)
    with_floor: BoolProperty(name="Floor", default=True,
        description="Build the floor and risers the game generates under the park's pieces")
    with_world: BoolProperty(name="Surroundings", default=True,
        description="Import the surroundings the game puts around a park of this size")
    hide_faces: BoolProperty(name="Hide Faces Between Pieces", default=True,
        description="Leave out the wall faces neighbouring pieces turn to each other, as the game does")

    def execute(self, context):
        filepath = os.path.join(self.directory, self.filename)
        try:
            park, counts = import_park(context, self, filepath, self.load_tex, self.with_floor, self.with_world,
                                       self.hide_faces)
        except (tp.ParkFormatError, OSError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        width, depth = park.size
        self.report({'INFO'}, "Imported {}: {} park, {}x{}, {} pieces, {} floor pieces, {} faces hidden between pieces".format(
            self.filename, tp.THEME_NAMES[park.theme], width, depth, counts["pieces"], counts["floor"], counts["hidden"]))
        return {'FINISHED'}

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}
