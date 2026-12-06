#############################################
# THPS2 CUSTOM PARK (.PRK) IMPORT
#############################################
# Builds a THPS2 park in the scene: the park editor's pieces from the theme's model
# library (SKED<n>.PSX), placed on the park's grid, with the floor the game generates
# under them and the surroundings for the park's size (SKED<n>_W<size>.PSX).
# The format and layout rules are in thps2_park.py.

import bpy
import math
import os
from bpy.props import *
from . constants import ADDON_NAME
from . import thps2_park as tp
from . import_thps2 import import_psx_th2, load_texlib_for, find_file_ci, empty_texlib

PARK_PROP = "thps2_park"            # scene: the park's header, gaps and trailing table
PIECE_PROP = "thps2_piece"          # object: theme piece id (= model index in SKED<n>.PSX)


# METHODS
#############################################
def game_to_blender(v):
    # Same mapping as from_thps_coords: game y points down
    return (v[0] / 2.25, v[2] / 2.25, -v[1] / 2.25)


def library_collection_name(theme):
    return "THPS2 Library {}".format(tp.library_name(theme))


def piece_mesh_name(theme, piece_id, tables):
    return "{}_{:03d}_{}".format(tp.library_name(theme), piece_id, tables.name(piece_id, theme))


def resolve_paths(context, park_directory):
    """(exe path, data folder) from the add-on preferences."""
    prefs = context.preferences.addons[ADDON_NAME].preferences
    exe = bpy.path.abspath(prefs.thps2_exe_path) if prefs.thps2_exe_path else ""
    data_dir = bpy.path.abspath(prefs.thps2_data_dir) if prefs.thps2_data_dir else park_directory
    return exe, data_dir


def load_library(context, operator, tables, theme, data_dir, load_tex):
    """The theme's piece meshes, keyed by piece id. They are loaded once per .blend file and
    kept, one object per piece, in an excluded 'THPS2 Library' collection; placing a piece
    in the park links its mesh."""
    lib_name = tp.library_name(theme)
    coll_name = library_collection_name(theme)
    coll = bpy.data.collections.get(coll_name)
    if coll:
        meshes = {ob[PIECE_PROP]: ob.data for ob in coll.objects if PIECE_PROP in ob and ob.type == 'MESH'}
        if meshes:
            return meshes

    psx_file = find_file_ci(data_dir, lib_name + ".psx")
    if not psx_file:
        raise tp.ParkFormatError("Cannot find {}.PSX in {}".format(lib_name, data_dir))
    texlib = load_texlib_for(psx_file, data_dir, context, operator, load_tex)
    mesh_list, _objects = import_psx_th2(psx_file, data_dir, context, operator, texlib, {}, create_objects=False)

    coll = bpy.data.collections.new(coll_name)
    context.scene.collection.children.link(coll)
    meshes = {}
    for piece_id, mesh in enumerate(mesh_list):
        mesh.name = piece_mesh_name(theme, piece_id, tables)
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


def store_park_data(scene, park, name):
    scene[PARK_PROP] = {
        "name": name,
        "magic": park.magic,
        "version": park.version,
        "theme": park.theme,
        "items": [item.hex() for item in park.items],
        "trailing": park.trailing.hex(),
    }


def import_park(context, operator, filepath, load_tex=True, with_floor=True, with_world=True):
    exe, data_dir = resolve_paths(context, os.path.dirname(filepath))
    if not exe or not os.path.isfile(exe):
        raise tp.ParkFormatError("Set your THawk2.exe in the add-on preferences (THPS2 parks): the park editor's piece tables are read from it.")
    tables = tp.PieceTables.from_exe(exe)
    park = tp.Park.load(filepath)
    theme = park.theme

    meshes = load_library(context, operator, tables, theme, data_dir, load_tex)
    lib_file = find_file_ci(data_dir, tp.library_name(theme) + ".psx")
    shapes = tp.library_shapes(os.path.join(data_dir, lib_file), tables, theme)

    name = os.path.splitext(os.path.basename(filepath))[0]
    park_coll = bpy.data.collections.new("THPS2 Park {}".format(name))
    context.scene.collection.children.link(park_coll)
    pieces_coll = bpy.data.collections.new("{} Pieces".format(name))
    floor_coll = bpy.data.collections.new("{} Floor".format(name))
    park_coll.children.link(pieces_coll)
    if with_floor:
        park_coll.children.link(floor_coll)

    counts = {"pieces": 0, "floor": 0, "world": 0}
    for p in tp.layout(park, tables, shapes):
        if p.is_floor and not with_floor:
            continue
        ob = bpy.data.objects.new(tables.name(p.piece_id, theme), meshes[p.piece_id])
        ob.location = game_to_blender(p.position)
        ob.rotation_euler = (0.0, 0.0, math.radians(90.0 * p.rotation))
        ob[PIECE_PROP] = p.piece_id
        ob["thps2_theme"] = theme
        ob["thps2_cell"] = (p.x, p.z, p.layer)
        ob["thps2_rotation"] = p.rotation
        ob["thps2_floor"] = p.is_floor
        (floor_coll if p.is_floor else pieces_coll).objects.link(ob)
        counts["floor" if p.is_floor else "pieces"] += 1

    if with_world:
        world_coll = bpy.data.collections.new("{} World".format(name))
        park_coll.children.link(world_coll)
        counts["world"] = load_world(context, operator, park, data_dir, load_tex, world_coll)

    store_park_data(context.scene, park, name)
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

    def execute(self, context):
        filepath = os.path.join(self.directory, self.filename)
        try:
            park, counts = import_park(context, self, filepath, self.load_tex, self.with_floor, self.with_world)
        except (tp.ParkFormatError, OSError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        width, depth = park.size
        self.report({'INFO'}, "Imported {}: {} park, {}x{}, {} pieces, {} floor pieces".format(
            self.filename, tp.THEME_NAMES[park.theme], width, depth, counts["pieces"], counts["floor"]))
        return {'FINISHED'}

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}
