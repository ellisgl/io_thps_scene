import bpy
import bmesh
import gpu
from bpy.props import *
from mathutils import Vector

from . import_thps4 import THPS4ScnToScene, THPS4ColToScene
from . import_thug1 import THUG1ScnToScene
from . import_thug2 import THUG2ScnToScene, THUG2ColToScene
from . import_park import ImportTHUGPrk
from . import_thps2 import THPS2PsxToScene
from . import_thps2_park import THPS2PrkToScene
from . export_thps2_park import THPS2SceneToPrk, THPS2_MT_ParkMenu
from . export_thps2_level import THPS2SceneToLevel
from . tex import THUGImgToImages
from . qb import THUGImportLevelQB
from . skeleton import THUGImportSkeleton

from . scene_props import *
from . constants import *
from . material import *
from . constants import *
from . collision import *
from . export_thug1 import *
from . export_thug2 import *
from . export_shared import *
from . import_nodes import *
from . presets import *
from . script_template import *

# PROPERTIES
#############################################
# The viewport overlay of the selected objects: face colours by collision flag (and for
# THPS2 kill zones), autorail edges, rail end connections and light previews. It is built
# into a few GPU batches (one per colour) and rebuilt only when what it shows changes.
DRAW_OFFSET = 0.01          # Blender units a face colour is lifted off its face (no flicker)
draw_stuff_objects = set()
draw_handle = None
draw_stuff_dirty = True
draw_batches = []

# METHODS
#############################################
@bpy.app.handlers.persistent
def draw_stuff_post_update(scene, depsgraph=None):
    """Marks the overlay for rebuilding when one of the drawn objects (or any mesh or
    curve data, as edit mode changes them) is updated."""
    global draw_stuff_dirty
    if draw_stuff_dirty:
        return
    if depsgraph is None:
        depsgraph = bpy.context.evaluated_depsgraph_get()
    for update in depsgraph.updates:
        original = update.id.original
        if isinstance(original, bpy.types.Object):
            if original.name in draw_stuff_objects:
                draw_stuff_dirty = True
                return
        elif isinstance(original, (bpy.types.Mesh, bpy.types.Curve)):
            draw_stuff_dirty = True
            return


#----------------------------------------------------------------------------------
@bpy.app.handlers.persistent
def draw_stuff_pre_load_cleanup(*args):
    global draw_stuff_dirty, draw_stuff_objects, draw_batches
    draw_stuff_dirty = True
    draw_stuff_objects = set()
    draw_batches = []


#----------------------------------------------------------------------------------
def _drawn_objects(context):
    if context.mode == "OBJECT":
        return {ob.name for ob in context.selected_objects}
    return {context.object.name} if context.object else set()


def _face_colors(flags, prefs):
    """The colours a face with collision `flags` is drawn in (none, one, or with Mix Face
    Colors every one that applies)."""
    VERT_FLAG = FACE_FLAGS["mFD_VERT"]
    WALLRIDABLE_FLAG = FACE_FLAGS["mFD_WALL_RIDABLE"]
    TRIGGER_FLAG = FACE_FLAGS["mFD_TRIGGER"]
    NON_COLLIDABLE_FLAG = FACE_FLAGS["mFD_NON_COLLIDABLE"]
    if prefs.show_bad_face_colors and (flags & (VERT_FLAG | WALLRIDABLE_FLAG | NON_COLLIDABLE_FLAG)
                                       not in (VERT_FLAG, WALLRIDABLE_FLAG, NON_COLLIDABLE_FLAG, 0)):
        return [prefs.bad_face_color]
    colors = []
    for flag, color in ((VERT_FLAG, prefs.vert_face_color),
                        (WALLRIDABLE_FLAG, prefs.wallridable_face_color),
                        (TRIGGER_FLAG, prefs.trigger_face_color),
                        (NON_COLLIDABLE_FLAG, prefs.non_collidable_face_color)):
        if flags & flag:
            colors.append(color)
            if not prefs.mix_face_colors:
                break
    return colors


def overlay_geometry(context, names):
    """What the overlay draws for the objects named in `names`: a list of (kind, colour,
    coordinates), kind 'TRIS' (three points a triangle) or 'LINES' (two a line), in world
    space, one entry per kind and colour."""
    prefs = context.preferences.addons[ADDON_NAME].preferences
    groups = {}

    def add(kind, color, coords):
        groups.setdefault((kind, tuple(color)), []).extend(tuple(c) for c in coords)

    depsgraph = context.evaluated_depsgraph_get()
    for name in sorted(names):
        ob = bpy.data.objects.get(name)
        if ob is None:
            continue
        if (ob.type == "CURVE" and ob.data.splines and ob.data.splines[-1].points
                and ob.thug_path_type == "Rail" and ob.thug_rail_connects_to):
            connects_to = bpy.data.objects.get(ob.thug_rail_connects_to)
            if (connects_to and connects_to.type == "CURVE" and connects_to.data.splines
                    and connects_to.data.splines[0].points):
                add('LINES', prefs.rail_end_connection_color,
                    [ob.matrix_world @ ob.data.splines[-1].points[-1].co.to_3d(),
                     connects_to.matrix_world @ connects_to.data.splines[0].points[0].co.to_3d()])
        if ob.type == 'LIGHT':
            light = ob.data.thug_light_props
            if light.light_type == 'TUBE' and tuple(light.light_end_pos) != (0, 0, 0):
                add('LINES', (1.0, 0.75, 0.25, 1.0), [ob.location, ob.location + Vector(light.light_end_pos)])
            continue
        if ob.type == 'EMPTY':
            if ob.thug_empty_props.empty_type in ('LightVolume', 'CubemapProbe'):
                bbox = get_bbox_from_node(ob)[0]
                edges = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7))
                add('LINES', (1.0, 0.0, 0.0, 0.5), [bbox[k] for edge in edges for k in edge])
            continue
        if ob.type != "MESH":
            continue

        if ob.mode == "EDIT":
            bm = bmesh.from_edit_mesh(ob.data).copy()
        else:
            bm = bmesh.new()
            bm.from_object(ob, depsgraph)
        try:
            world = ob.matrix_world
            arl = bm.edges.layers.int.get("thug_autorail")
            if arl:
                add('LINES', prefs.autorail_edge_color,
                    [world @ v.co for e in bm.edges if e[arl] != AUTORAIL_NONE for v in e.verts])

            cfl = bm.faces.layers.int.get("collision_flags")
            zone = getattr(ob, "thps2_zone", "NONE") == "KILL"
            if not cfl and not zone:
                continue
            normals = world.to_3x3().inverted_safe().transposed()
            triangles = {}
            for tri in bm.calc_loop_triangles():
                triangles.setdefault(tri[0].face.index, []).append(tri)
            bm.faces.ensure_lookup_table()
            for face in bm.faces:
                flags = face[cfl] if cfl else 0
                if zone:
                    flags |= FACE_FLAGS["mFD_TRIGGER"]      # (a kill zone's faces are exported as trigger faces)
                colors = _face_colors(flags, prefs)
                if not colors:
                    continue
                lift = (normals @ face.normal).normalized() * DRAW_OFFSET
                coords = [world @ loop.vert.co + lift for tri in triangles.get(face.index, ()) for loop in tri]
                for color in colors:
                    add('TRIS', color, coords)
        finally:
            bm.free()
    return [(kind, color, coords) for (kind, color), coords in groups.items() if coords]


def _batches(geometry):
    from gpu_extras.batch import batch_for_shader
    batches = []
    for kind, color, coords in geometry:
        shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR' if kind == 'LINES' else 'UNIFORM_COLOR')
        batches.append((kind, shader, batch_for_shader(shader, kind, {"pos": coords}), color))
    return batches


def draw_overlay_batches(batches, viewport_size, line_width):
    """Draws `batches` over the scene, depth tested, then restores the GPU state."""
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('LESS_EQUAL')
    gpu.state.depth_mask_set(False)
    gpu.state.face_culling_set('NONE')
    try:
        for kind, shader, batch, color in batches:
            shader.bind()
            shader.uniform_float("color", color)
            if kind == 'LINES':
                shader.uniform_float("viewportSize", viewport_size)
                shader.uniform_float("lineWidth", line_width)
            batch.draw(shader)
    finally:
        gpu.state.blend_set('NONE')
        gpu.state.depth_test_set('NONE')
        gpu.state.depth_mask_set(True)


#----------------------------------------------------------------------------------
def draw_stuff():
    global draw_stuff_dirty, draw_stuff_objects, draw_batches
    ctx = bpy.context
    if not ctx.window_manager.thug_show_face_collision_colors:
        return
    objects = _drawn_objects(ctx)
    if not objects:
        return
    if objects != draw_stuff_objects:
        draw_stuff_dirty = True
    if draw_stuff_dirty:
        draw_stuff_objects = objects
        draw_stuff_dirty = False
        try:
            draw_batches = _batches(overlay_geometry(ctx, objects))
        except Exception as e:      # (a viewport overlay must not break drawing)
            print("THPS overlay:", e)
            draw_batches = []
    prefs = ctx.preferences.addons[ADDON_NAME].preferences
    region = ctx.region
    if region is None or not draw_batches:
        return
    draw_overlay_batches(draw_batches, (region.width, region.height), prefs.line_width)


#----------------------------------------------------------------------------------
def import_menu_func(self, context):
    self.layout.operator(THUG2ColToScene.bl_idname, text=THUG2ColToScene.bl_label, icon='PLUGIN')
    self.layout.operator(THUG2ScnToScene.bl_idname, text=THUG2ScnToScene.bl_label, icon='PLUGIN')
    self.layout.operator(THUG1ScnToScene.bl_idname, text=THUG1ScnToScene.bl_label, icon='PLUGIN')
    self.layout.operator(THPS4ScnToScene.bl_idname, text=THPS4ScnToScene.bl_label, icon='PLUGIN')
    self.layout.operator(THPS4ColToScene.bl_idname, text=THPS4ColToScene.bl_label, icon='PLUGIN')
    self.layout.operator(THPS2PsxToScene.bl_idname, text=THPS2PsxToScene.bl_label, icon='PLUGIN')
    self.layout.operator(THPS2PrkToScene.bl_idname, text=THPS2PrkToScene.bl_label, icon='PLUGIN')
    self.layout.operator(THUGImportLevelQB.bl_idname, text=THUGImportLevelQB.bl_label, icon='PLUGIN')
    self.layout.operator(THUGImportSkeleton.bl_idname, text=THUGImportSkeleton.bl_label, icon='PLUGIN')
    self.layout.operator(ImportTHUGPrk.bl_idname, text=ImportTHUGPrk.bl_label, icon='PLUGIN')
    self.layout.operator(THUGImgToImages.bl_idname, text=THUGImgToImages.bl_label, icon='PLUGIN')
#----------------------------------------------------------------------------------    
def export_menu_func(self, context):
    self.layout.operator(SceneToTHPSLevel.bl_idname, text=SceneToTHPSLevel.bl_label, icon='PLUGIN')
    self.layout.operator(SceneToTHPSModel.bl_idname, text=SceneToTHPSModel.bl_label, icon='PLUGIN')
    self.layout.operator(THPS2SceneToPrk.bl_idname, text=THPS2SceneToPrk.bl_label, icon='PLUGIN')
    self.layout.operator(THPS2SceneToLevel.bl_idname, text=THPS2SceneToLevel.bl_label, icon='PLUGIN')
#----------------------------------------------------------------------------------
def add_menu_func(self, context):
    self.layout.menu(THUG_MT_PresetsMenu.bl_idname, text="THUG", icon='PLUGIN')
    self.layout.menu(THPS2_MT_ParkMenu.bl_idname, text="THPS2 Park", icon='PLUGIN')
#----------------------------------------------------------------------------------
def register_menus():
    bpy.types.TOPBAR_MT_file_import.append(import_menu_func)
    bpy.types.TOPBAR_MT_file_export.append(export_menu_func)
    addPresetNodes()
    addPresetMesh()
    bpy.types.VIEW3D_MT_add.append(add_menu_func)
    script_template.init_templates()
#----------------------------------------------------------------------------------
def unregister_menus():
    bpy.types.TOPBAR_MT_file_import.remove(import_menu_func)
    bpy.types.TOPBAR_MT_file_export.remove(export_menu_func)
    bpy.types.VIEW3D_MT_add.remove(add_menu_func)
    clearPresetNodes()
    clearPresetMesh()


