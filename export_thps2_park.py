#############################################
# THPS2 CUSTOM PARK (.PRK) EXPORT AND EDITING
#############################################
# Writes the scene's park pieces back to a .prk file, and the tools to edit a park in
# Blender: add a piece, snap the pieces to the grid and rebuild the floor under them.
# A piece's cell, layer and turn come from its object's location and rotation, so pieces
# can be moved, turned, duplicated and deleted like any object.

import bpy
import math
import os
from bpy.props import *
from bpy_extras.io_utils import ExportHelper
from . import thps2_park as tp
from . import_thps2_park import (PIECE_PROP, hide_between_pieces, park_library, load_library, park_data,
    stored_park, store_park_data, park_collections, new_piece_object, set_piece_cell,
    piece_gap_ends, build_floor, game_to_blender, blender_to_game)

SNAP_WARNING = 20           # game units: a piece further than this from its cell is reported
SIZE_ITEMS = [(str(v), "{} x {}".format(*size), "") for v, size in sorted(tp.PARK_SIZES.items())]
PARK_SIZE_ITEMS = [("PARK", "Park's own", "The size of the scene's park (16 x 16 for a scene without one)")] + SIZE_ITEMS
THEME_ITEMS = [(str(i), name, "") for i, name in enumerate(tp.THEME_NAMES)]


# METHODS
#############################################
def park_name(scene):
    data = park_data(scene) or {}
    return data.get("name", "")


def piece_objects(context, only_selected=False):
    """The objects of the scene's park pieces: those in the park's Pieces collection, or with
    no imported park, every visible piece. Floor pieces and the library are left out."""
    name = park_name(context.scene)
    coll = bpy.data.collections.get("{} Pieces".format(name)) if name else None
    candidates = coll.all_objects if coll else context.view_layer.objects
    return [ob for ob in candidates
            if PIECE_PROP in ob and not ob.get("thps2_floor") and "thps2_theme" in ob
            and ob.name in context.view_layer.objects
            and (not only_selected or ob.select_get())]


def chosen_version(context, park_size):
    if park_size != "PARK":
        return int(park_size)
    base = stored_park(context.scene)
    return base.version if base is not None else 0


def park_theme(context, objects):
    base = stored_park(context.scene)
    if base is not None:
        return base.theme
    themes = {ob["thps2_theme"] for ob in objects}
    if len(themes) > 1:
        raise tp.ParkFormatError("The pieces come from more than one theme")
    if not themes:
        raise tp.ParkFormatError("There are no park pieces in the scene")
    return themes.pop()


def object_to_piece(ob, lib, size, warnings):
    """A ParkPiece from an object's transform, snapped to its cell."""
    loc, rot, scale = ob.matrix_world.decompose()
    euler = rot.to_euler('XYZ')
    turns = math.degrees(euler.z) / 90.0
    rotation = round(turns) % 4
    if abs(turns - round(turns)) * 90.0 > 1.0 or abs(euler.x) > 0.01 or abs(euler.y) > 0.01:
        warnings.append("{}: turned to the nearest quarter turn about Z".format(ob.name))
    if any(abs(s - 1.0) > 0.001 for s in scale):
        warnings.append("{}: its scale is not written (pieces keep their size in the game)".format(ob.name))
    piece_id = ob[PIECE_PROP]
    shape = lib.shapes.get(piece_id)
    if shape is None:
        return None, None
    x, z, layer, off = tp.cell_from_position(blender_to_game(loc), rotation, shape, size)
    if off > SNAP_WARNING:
        warnings.append("{}: was {:.0f} game units off its cell ({}, {}), layer {}; snapped".format(ob.name, off, x, z, layer))
    original = None
    if "thps2_cell" in ob and "thps2_rotation" in ob:
        original = tuple(ob["thps2_cell"]) + (ob["thps2_rotation"],)
    piece = tp.ParkPiece(piece_id, x, z, layer, rotation, ob.name, piece_gap_ends(ob), original)
    return piece, shape


def park_from_scene(context, lib, version, objects):
    """(park, pieces with their objects, errors, warnings) for the scene's pieces."""
    warnings = []
    base = stored_park(context.scene)
    if base is None or base.theme != lib.theme:
        base = tp.Park.new(version, lib.theme)
    elif base.version != version:
        # Another size: keep the gaps and the trailing table, start a new grid
        base.version = version
        base.cells = []
        base.padding = b""
    size = base.size
    pieces = []
    errors = []
    for ob in objects:
        if ob["thps2_theme"] != lib.theme:
            errors.append("{} is a {} piece, the park is {}".format(
                ob.name, tp.THEME_NAMES[ob["thps2_theme"]], tp.THEME_NAMES[lib.theme]))
            continue
        piece, shape = object_to_piece(ob, lib, size, warnings)
        if piece is None:
            errors.append("{}: piece {} is not in {}".format(ob.name, ob[PIECE_PROP], tp.library_name(lib.theme)))
            continue
        pieces.append((piece, ob))
    park, build_errors, build_warnings = tp.build_park(base, [p for p, _ob in pieces], lib.tables, lib.shapes)
    return park, pieces, errors + build_errors, warnings + build_warnings


def report_problems(operator, errors, warnings, limit=6):
    for message in errors:
        print("THPS2 park error:", message)
    for message in warnings:
        print("THPS2 park warning:", message)
    if errors:
        more = " (and {} more, see the console)".format(len(errors) - limit) if len(errors) > limit else ""
        operator.report({'ERROR'}, "\n".join(errors[:limit]) + more)
    elif warnings:
        more = " (and {} more, see the console)".format(len(warnings) - limit) if len(warnings) > limit else ""
        operator.report({'WARNING'}, "\n".join(warnings[:limit]) + more)


def snap_objects(lib, park, pieces):
    """Move every piece object onto its cell and store the cell it is on."""
    gaps = tp.gaps_by_piece(park)
    for piece, ob in pieces:
        position = tp.position_of(piece.x, piece.z, piece.layer, piece.rotation, lib.shapes[piece.piece_id], park.size)
        ob.location = game_to_blender(position)
        ob.rotation_euler = (0.0, 0.0, math.radians(90.0 * piece.rotation))
        set_piece_cell(ob, piece.x, piece.z, piece.layer, piece.rotation, gaps.get((piece.x, piece.z, piece.layer), []))


def export_park(context, operator, filepath, version):
    objects = piece_objects(context)
    theme = park_theme(context, objects)
    lib = park_library(context, theme, os.path.dirname(filepath))
    park, pieces, errors, warnings = park_from_scene(context, lib, version, objects)
    report_problems(operator, errors, warnings)
    if errors:
        return None, 0
    park.save(filepath)
    # The scene now matches the file: later exports start from it
    snap_objects(lib, park, pieces)
    name = park_name(context.scene) or os.path.splitext(os.path.basename(filepath))[0]
    store_park_data(context.scene, park, name, lib.data_dir)
    return park, len(pieces)


# OPERATORS
#############################################
class THPS2SceneToPrk(bpy.types.Operator, ExportHelper):
    """Write the scene's park pieces as a THPS2 custom park"""
    bl_idname = "export.thps2_scene_to_prk"
    bl_label = "THPS2 Custom Park (.prk)"
    bl_options = {'REGISTER'}

    filename_ext = ".prk"
    filter_glob: StringProperty(default="*.prk", options={"HIDDEN"})
    park_size: EnumProperty(name="Park size", items=PARK_SIZE_ITEMS, default="PARK",
        description="The park's grid")

    def invoke(self, context, event):
        data = park_data(context.scene)
        if data and not self.filepath:
            self.filepath = data.get("name", "park") + ".prk"
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        try:
            park, count = export_park(context, self, self.filepath, chosen_version(context, self.park_size))
        except (tp.ParkFormatError, OSError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        if park is None:
            return {'CANCELLED'}
        width, depth = park.size
        gaps = sum(1 for item in park.items if tp.item_is_used(item))
        self.report({'INFO'}, "Wrote {}: {} park, {}x{}, {} pieces, {} gaps".format(
            os.path.basename(self.filepath), tp.THEME_NAMES[park.theme], width, depth, count, gaps))
        return {'FINISHED'}


class THPS2ParkUpdate(bpy.types.Operator):
    """Snap the park's pieces to the grid, check them as the park editor would, rebuild the
    floor under them and hide the faces between them"""
    bl_idname = "object.thps2_park_update"
    bl_label = "Snap Pieces and Rebuild Floor"
    bl_options = {'REGISTER', 'UNDO'}

    park_size: EnumProperty(name="Park size", items=PARK_SIZE_ITEMS, default="PARK",
        description="The park's grid")

    def execute(self, context):
        try:
            objects = piece_objects(context)
            theme = park_theme(context, objects)
            lib = park_library(context, theme)
            version = chosen_version(context, self.park_size)
            park, pieces, errors, warnings = park_from_scene(context, lib, version, objects)
        except (tp.ParkFormatError, OSError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        report_problems(self, errors, warnings)
        if errors:
            return {'CANCELLED'}
        snap_objects(lib, park, pieces)
        meshes = load_library(context, self, lib)
        context.view_layer.update()
        hidden = hide_between_pieces(lib, meshes, objects)
        name = park_name(context.scene) or "Park"
        _coll, _pieces_coll, floor_coll = park_collections(context, name)
        count = build_floor(lib, meshes, park, floor_coll)
        if not warnings:
            self.report({'INFO'}, "{} pieces on the grid, {} floor pieces, {} faces hidden between pieces".format(
                len(pieces), count, hidden))
        return {'FINISHED'}


def _piece_items(self, context):
    """The theme's park editor pieces, for the search list."""
    global _piece_items_cache
    try:
        objects = piece_objects(context)
        theme = park_theme(context, objects)
        lib = park_library(context, theme)
    except (tp.ParkFormatError, OSError):
        _piece_items_cache = [("NONE", "No park: import one first", "")]
        return _piece_items_cache
    items = []
    seen = set()
    for theme0_id in lib.tables.listed:
        if theme0_id == 0xff or theme0_id in seen:
            continue
        seen.add(theme0_id)
        rec = lib.tables.find(theme0_id, 0)
        if rec is None or rec.ids[theme] not in lib.shapes:
            continue
        items.append((str(rec.ids[theme]), "{} ({})".format(rec.name, rec.ids[theme]), ""))
    _piece_items_cache = sorted(items, key=lambda item: item[1].lower())
    return _piece_items_cache
_piece_items_cache = []


class THPS2ParkAddPiece(bpy.types.Operator):
    """Add a park editor piece at the 3D cursor, snapped to the park's grid"""
    bl_idname = "object.thps2_park_add_piece"
    bl_label = "Add THPS2 Park Piece"
    bl_options = {'REGISTER', 'UNDO'}
    bl_property = "piece"

    piece: EnumProperty(name="Piece", items=_piece_items)
    rotation: IntProperty(name="Turns", min=0, max=3, default=0, description="Quarter turns about Z")

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if self.piece == "NONE":
            self.report({'ERROR'}, "Import a THPS2 park first: new pieces join it")
            return {'CANCELLED'}
        try:
            objects = piece_objects(context)
            theme = park_theme(context, objects)
            lib = park_library(context, theme)
        except (tp.ParkFormatError, OSError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        meshes = load_library(context, self, lib)
        base = stored_park(context.scene)
        size = base.size if base is not None else tp.PARK_SIZES[0]
        piece_id = int(self.piece)
        shape = lib.shapes[piece_id]
        x, z, layer = tp.cell_at(blender_to_game(context.scene.cursor.location), size)
        width, depth = size
        w, d = shape.footprint(self.rotation)
        x = min(max(x, 0), width - w)
        z = min(max(z, 0), depth - d)
        layer = min(max(layer, 0), tp.NUM_LAYERS - 1)
        placement = tp.Placement(piece_id, x, z, layer, self.rotation, False,
                                 tp.position_of(x, z, layer, self.rotation, shape, size))
        name = park_name(context.scene) or "Park"
        _coll, pieces_coll, _floor = park_collections(context, name)
        ob = new_piece_object(lib, meshes, placement, pieces_coll)
        del ob["thps2_cell"]            # a new piece: nothing to compare its gaps against
        for other in context.selected_objects:
            other.select_set(False)
        ob.select_set(True)
        context.view_layer.objects.active = ob
        return {'FINISHED'}


class THPS2ParkNew(bpy.types.Operator):
    """Start an empty THPS2 park in the scene: pieces added with Add THPS2 Park Piece join it"""
    bl_idname = "object.thps2_park_new"
    bl_label = "New THPS2 Park"
    bl_options = {'REGISTER', 'UNDO'}

    name: StringProperty(name="Name", default="Park")
    theme: EnumProperty(name="Theme", items=THEME_ITEMS, default="0")
    park_size: EnumProperty(name="Park size", items=SIZE_ITEMS, default="0")
    with_floor: BoolProperty(name="Floor", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        theme = int(self.theme)
        try:
            lib = park_library(context, theme)
        except (tp.ParkFormatError, OSError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        meshes = load_library(context, self, lib)
        park = tp.Park.new(int(self.park_size), theme)
        park_coll = bpy.data.collections.new("THPS2 Park {}".format(self.name))
        context.scene.collection.children.link(park_coll)
        name = park_coll.name[len("THPS2 Park "):]
        _coll, _pieces, floor_coll = park_collections(context, name)
        if self.with_floor:
            build_floor(lib, meshes, park, floor_coll)
        store_park_data(context.scene, park, name, lib.data_dir)
        return {'FINISHED'}


class THPS2_MT_ParkMenu(bpy.types.Menu):
    bl_idname = "THPS2_MT_ParkMenu"
    bl_label = "THPS2 Park"

    def draw(self, context):
        layout = self.layout
        layout.operator(THPS2ParkNew.bl_idname, icon='ADD')
        layout.operator(THPS2ParkAddPiece.bl_idname, icon='MESH_CUBE')
        layout.operator(THPS2ParkUpdate.bl_idname, icon='SNAP_GRID')
