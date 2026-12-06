# 6 December 2026

## Surface flag overlay, park faces, restart menu
* The surface flag overlay works again. It is drawn with the `gpu` module's built-in shaders in place of the old BGL code, and shows when the face collision colours toggle is on. Face colours, kill zones (drawn as trigger faces), autorail edges, rail connections and light volumes are drawn. The overlay is rebuilt only when a drawn object or its data changes, not on every redraw. `bglx.py` is gone.
* THPS2 park import: like the game, the import now leaves out the wall faces that neighbouring pieces turn to each other (THPSource2's `out_remove_hidden`). Faces count as hidden when a facing, coplanar face of a neighbour covers them, leaving less than 301 square units, or at most 1/32 of the face. Pieces of kind 1 and floor pieces are left alone, as in the game. A piece with hidden faces gets its own mesh; the option **Hide Faces Between Pieces** turns it off. Snap Pieces and Rebuild Floor hides them again after moving pieces. In the 50 stock parks, about half of the piece faces are hidden (1244 of 2468 in PARK0), and every park still exports byte for byte.
* Imported THPS2 levels and parks render properly in EEVEE again. Two Blender 5 changes had made them dark, grainy and half see-through:
** The `color` attribute is now the mesh's default colour attribute. The materials' Vertex Color node reads the default one, and without it, it read black.
** Opaque materials (shared with the other games) now set their Transparent/Diffuse mix fully to diffuse. Its default of 0.5 used to be ignored for opaque materials, and since Blender 4.2 it isn't.
* THPS2 level export: the warning that the restart menu was cut to 19 names now shows only when a restart uses the menu the export makes. A level whose restarts all keep their own menus no longer gets it. Skate Heaven still does, because one of its restarts (`Re_2P`) has a malformed menu and falls back to the made one.

# 5 December 2026

## THPS2 stock levels: the whole trigger file kept
* Exported over the level it was imported from, a scene now keeps the level's whole trigger file. Every node the scene does not show (objects, goals, gaps, cameras, trigger zones, the two-player start-up) stays at its index, so the links between them still hold. Start points go back to their own indices with their own links (SkateStreet's start point switches parts of the level on through them). Rails the scene has not changed keep their nodes; changed ones are written anew at the end. A deleted start point or rail leaves a bare point node (type 3) in its place.
* Every imported model gets its name back in that case, as the level's object and trick nodes find their models by name.
* Imported objects keep their exact positions (1/4096) and their object flags and unknown words. Blender's float locations drifted by a few 1/4096 units far from the origin, which changed the skater's runs in SkateStreet and Downhill Jam. An object moved by more than 1/64 unit uses its new place.
* Restarts keep their own restart menus (horse restarts list the horse ones) while every name in them is still exported.
* Checked in THPSource2: all 13 levels, imported and exported unchanged, match the originals frame for frame. An edited Warehouse (a moved start point, a deleted rail, a changed rail, a moved object, a new kill zone) loads and plays.
* `thps2_trg.py`: raw nodes are written at their old alignment; `PointNode`; `any_node_links` reads any node's links where the game does.

## THPS2 trigger zones
* New: kill zones for THPS2 levels. Set a mesh's Zone to Kill Zone under Object Properties > THPS2 Trigger Zone, and pick the Restart it sends the skater to (none: the Player 1 start). The export makes its faces trigger faces, not solid and not drawn, and adds a back face to each, because the game only finds a trigger face from its front.
* Imported levels keep their trigger zones. The PSX import stores each model's name checksum on its object (`thps2_model`), and the `_T.TRG` import stores each zone's script and links on the object (`thps2_trigger`). The export gives those models their checksums back and writes the zones' command points, linked to the re-exported start points. This covers the game's kill zones and gaps; gaps only work over the level they came from, because their definitions are in the game.
* A trigger zone too big for one model is cut into pieces that share its name, so every piece fires.
* `thps2_trg.py`: `TriggerNode` writes command points (node type 6). It rebuilds 3226 of the game's 3234 byte for byte; the other 8 hold scripts that run past their node, which the import skips.
* Checked in THPSource2: a skater crossing a kill zone in a new scene is sent to the zone's restart, or to the Player 1 start. Chopper Drop, imported and exported, now matches the original frame for frame, its kill zone included. The other levels are unchanged.

## THPS2 level round trip (edit a stock level)
* THPS2 `.psx` import: a new option, **Start points and rails**, also reads the level's `_T.TRG`. Start points become Restart empties, facing the way the skater faces, and rails become Rail curves, one per kind of rail. The level's start-up script and each start point's script are stored on the scene and the empties.
* Imported THPS2 faces keep their quads, their game surface flags (`thps2_surface`) and their game normals (`thps2_normal`). Collision flags now come from the surface flags; the non-collidable flag (bit 0) and the trigger zone flag (bit 1) are now known.
* THPS2 level export:
** Imported start points and start-up scripts are written back with the new level's names, in their original order. Start points that share a name keep it, because the game takes the first one.
** Each object is one model when it fits (up to 255 vertices), as in the game's own levels. Stored normals are kept when they still match the face, and model positions keep their fractions.
** Non-collidable and trigger faces are no longer exported as solid.
** Images are scaled only when larger than 256; other sizes are kept.
** **Keep the Level's Objects** now also loads the replaced level's texture library. Without it, the game crashed on levels whose objects are made by scripts.
** Rails are written in the layout of the replaced level: Downhill Jam, Skate Park and Warehouse use long rail nodes, the other levels short ones. Earlier exports over the first 10 levels wrote rails the game misread.
** The restart menu was written wrongly for names of even length, which broke the script that followed it (for example the fog). Mods exported before this fix should be exported again.
* Checked in THPSource2 with scripted runs on all 13 levels, each imported and exported unchanged: 8 match the original frame for frame, and Warehouse stays within one unit. Philadelphia, Chopper Drop and SkateStreet differ where the original uses trigger nodes that are not exported. Downhill Jam's skater starts about one unit away and stays within 90 units of the original.
* `thps2_trg.py` decodes all command scripts of the game's trigger files.

## THPS2 custom levels for THPSource2
* New exporter: File > Export > THPS2 Level (THPSource2 Mod). It writes the scene as a level that replaces one of the game's 13 levels. The output is a THPSource2 mod (`Mods/<mod>/mod.ini` and `Data/`) holding the level's geometry (`<name>.PSX`), its textures (`<name>_L.PSX`) and the replaced level's trigger file (`<level>_T.TRG`). The level list is read from your `THawk2.exe`.
** Meshes are cut into small models, each with at most 64 vertices, as the game's own levels are. The block map the game uses to find nearby models is generated too.
** Faces keep their textures, UVs, vertex colours (smooth or flat) and surfaces (wallride, vert, not skatable, invisible).
** Images are scaled to a power of two (at most 256) and cut to 16- or 256-colour palettes. A 256 x 256 image takes a fraction of a second.
** Restart empties become start points. The empty's −Y axis is the way the skater faces. Rail curves and autorail edges become rails, closed loops included.
* Checked in THPSource2, headless, on a level exported from Blender:
** The level loads, its geometry and textures are drawn, and the skater stands on the floor. Texture repeats, wallride walls and smooth vertex colours (textured and plain) work.
** The skater starts at the Player 1 restart, facing its −Y axis.
** In a scripted run, the skater grinds an exported rail from end to end.
* New pure-Python format modules:
** `thps2_psx.py` reads and writes PSX v4 files. All 282 PSX files of the game are written back byte for byte.
** `thps2_trg.py` reads and writes TRG files. All 32 are written back byte for byte, and its node builders reproduce the Warehouse's own autoexec, restart and rail nodes exactly.
** `thps2_level.py` builds levels and texture libraries.
* Not supported yet:
** Gaps, goal items and other trigger scripts are not written.
** Faces can't use the terrain sound bits.

## THPS2 custom park (.prk) export and editing
* New exporter: File > Export > THPS2 Custom Park (.prk). It writes the park's pieces from their objects.
** Each piece's location and Z rotation give its cell, layer and quarter turn, snapped to the grid. You can move, turn, duplicate and delete pieces like any other object.
** An imported park that you have not changed exports byte for byte as it was read. All 50 stock parks were checked this way.
** Gaps follow their pieces: a moved piece takes its gap ends with it. A deleted piece frees its gaps, as the park editor does.
** Pieces the park editor would refuse stop the export, and the console lists them. This covers pieces outside the grid, overlapping pieces, two pieces in one slot, stacks taller than 5 layers and more than 6 Horse start points.
** Pieces that don't rest on level ground produce a warning. So do gaps whose pieces were turned or moved apart.
** The export can change the park's size.
** After a successful export, the scene matches the file: pieces sit exactly on their cells.
* Add > THPS2 Park menu:
** New THPS2 Park: an empty park of a chosen theme and size.
** Add THPS2 Park Piece: a searchable list of the theme's park editor pieces. The piece is placed on the cell under the 3D cursor.
** Snap Pieces and Rebuild Floor: puts every piece on its cell, runs the export checks and rebuilds the generated floor.
* The scene now keeps the whole park file it was read from, and each piece keeps the gap ends on it. Parks imported with the 5 December import (before export existed) are exported as new parks, so their gaps are lost. Re-import them to keep the gaps.
* Not checked: the park editor's memory budgets, which depend on the game's free memory at run time. A park much denser than the editor allows may not load.

## THPS2 custom park (.prk) import
* New importer: File > Import > THPS2 Custom Park (.prk). It builds a park from the park editor's pieces in the theme's model library (`SKED<n>.PSX`). Each piece is placed on its cell with its layer and rotation.
** The floor and risers the game generates under the pieces are built too. So are the surroundings for the park's size (`SKED<n>_W<size>.PSX`). Both can be turned off.
** The piece tables (piece ids per theme, names, kinds) are read from your own `THawk2.exe`. Set its path, and optionally the game's data folder, in the add-on preferences under "THPS2 parks". No game data ships with the add-on.
** Library pieces are loaded once per .blend file into an excluded "THPS2 Library SKED<n>" collection. Placed pieces link their meshes.
** The park's header, gaps and trailing table are stored on the scene (`thps2_park`), ready for export. Each piece object stores its piece id, cell, layer and rotation.
** The park reader and writer (`thps2_park.py`) round-trips all 50 stock parks byte for byte. All 50 import without overlapping or out-of-grid pieces.
** Not imported yet: rails (`_T.TRG`), gaps and start points as objects.
* THPS2 `.psx` import:
** Texture libraries (`_l.psx`, `_l2.psx`) are found regardless of filename case.
** Imported materials now get their node trees, so textures show in the viewport.
** Invisible (collision-only) faces use a nearly transparent `THPS2_Invisible` material. Every face's raw flags are kept in the `thps2_face_flags` attribute.

## Blender 5.x compatibility
* The addon now loads and runs on Blender 5.x (tested on 5.3). `bl_info` now requires Blender 5.0.
* Removed all uses of the `bgl` module, which Blender 5.0 deleted.
** The surface flag overlay now sets GPU state through `gpu.state`.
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
