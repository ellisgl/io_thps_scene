# 5 December 2026

## THPS2 custom park (.prk) import
* New importer: File > Import > THPS2 Custom Park (.prk). It builds a park from the park editor's pieces in the theme's model library (`SKED<n>.PSX`). Each piece is placed on its cell with its layer and rotation.
** The floor and risers the game generates under the pieces are built too. So are the surroundings for the park's size (`SKED<n>_W<size>.PSX`). Both can be turned off.
** The piece tables (piece ids per theme, names, kinds) are read from your own `THawk2.exe`. Set its path, and optionally the game's data folder, in the add-on preferences under "THPS2 parks". No game data ships with the add-on.
** Library pieces are loaded once per .blend file into an excluded "THPS2 Library SKED<n>" collection. Placed pieces link their meshes.
** The park's header, gaps and trailing table are stored on the scene (`thps2_park`), ready for export. Each piece object stores its piece id, cell, layer and rotation.
** The park reader and writer (`thps2_park.py`) round-trips all 50 stock parks byte for byte. All 50 import without overlapping or out-of-grid pieces.
** Not imported yet: rails (`_T.TRG`), gaps and start points as objects. The game also hides faces between neighbouring pieces, and the importer does not.
* THPS2 `.psx` import:
** Texture libraries (`_l.psx`, `_l2.psx`) are found regardless of filename case.
** Imported materials now get their node trees, so textures show in the viewport.
** Invisible (collision-only) faces use a nearly transparent `THPS2_Invisible` material. Every face's raw flags are kept in the `thps2_face_flags` attribute.

## Blender 5.x compatibility
* The addon now loads and runs on Blender 5.x (tested on 5.3). `bl_info` now requires Blender 5.0.
* Removed all uses of the `bgl` module, which Blender 5.0 deleted.
** The surface flag overlay now sets GPU state through `gpu.state`. It is still disabled (see `DRAW_COLLISION_OVERLAY` in `ui_draw.py`) until it has been tested.
** DXT1/DXT5 textures in `.tex` files are now decoded in Python with NumPy (`dxt_decompress` in `dxt.py`) instead of being uploaded to and read back from OpenGL.
* Replaced old `bpy.ops` context-override dicts with `context.temp_override`, and `mesh.vertex_color_add` with `vertex_colors.new`.
* Removed `use_auto_smooth` from the importers. Custom normals apply without it since Blender 4.1.
* Lightmap baking: bake margin is now set through `scene.render.bake.margin`.
* The node, mesh, script and asset lists now use a named item type, since Blender 5.x made `name` read-only on bare `PropertyGroup` items. This fixes an error on file load.
* Replaced the `LIGHTPROBE_CUBEMAP` icon with `LIGHTPROBE_SPHERE`.

## Other fixes found while testing
* Un-baking with "Clear to vertex colors" works again. It was writing RGB values into RGBA vertex colors, calling `Image.pack(as_png=True)` and setting per-face UV images. None of these have worked since Blender 2.8.
* THUG1 and THPS4 scene export wrote material checksums with `struct.pack("L")`, which is 8 bytes on Linux and macOS. The files could not be loaded there. They are now always 4 bytes.
* `assets/dxtcompressor` is now marked executable in git, so texture export works on Linux from a fresh clone.
* Message boxes print to the console when Blender runs in background mode instead of crashing.

# 7 October 2025

## Lightmap group fixes
* Unbaking a lightmap group will no longer remove the objects from it.
* Lightmap group UV generation now uses a margin of `(16384 / ( img_res * ( img_res / 4 ) ) )`, which scales with image size.
* When creating lightmap group UVs, the active UV layer will stay what it was set to prior.

* Objects with `hide_render` set to true or with no materials can no longer be added to lightmap groups. This is because Blender would throw an exception when attempting to bake these.

* Lightmap groups are prioritized over standard objects when the baking process begins.
* Lightmap groups now bake what is selected, rather than one at a time.

* Baking multiple lightmap groups now works as intended. This is the only way `bpy.ops.object.bake` can bake to a single texture with multiple objects. It is destructive, and it will wipe previously-baked data if you select and bake different objects in the group. Be careful!

* Fixed a serious bug where deleting lightmap groups would not update IDs in objects in the groups that come after the deleted group.

## Baking/unbaking fixes
* Lightmap unbaking is now threaded, resulting in the unbake process being significantly faster.
** Lightmap baking cannot be threaded due to `bpy.ops.object.bake` not being thread-safe. Trust me, I tried.

## Texture export fixes
* `dxtcompressor` now caches properly. It was not working correctly prior.
* GLEW is no longer required to build or run `dxtcompressor` on Windows.

# 3 October 2025

* Fixed autosplit entirely.
* Fixed autosplit not exporting lightmap UVs correctly.
* Fixed destructive triangulation when exporting levels.
* Fixed bulk unbaking wiping materials off the last object that is baked.
* Added `dxtcompressor` utility and restored texture exporting.
* Fixed bug where hiding a rail object would throw a Python exception.
* Fixed bug where bulk lightmap baking would attempt to bake an object not set to appear in renders.
