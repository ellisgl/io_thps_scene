# io_thps_scene (Blender 5.x fork)
This fork of io_thps_scene aims to bring the addon to a modern Blender version. It targets the Blender 5.x series (tested on 5.3), and adds THPS2 custom parks and custom levels. It builds on MissingNoGuy55's fork, which brought the addon from Blender 2.79b to Blender 4.

This Blender addon allows you to export a scene as a custom level for some of the classic THPS games. Also includes a variety of import tools to load existing levels/assets, as well as a fully integrated lightmap baking tool.

## Why a fork?

Denetii was updating the addon to integrate with Blender 2.8, but development stalled years ago. In the meantime, Blender moved on to Blender 4. MissingNoGuy55 forked the addon to get away from Blender 2.79b and its performance and functionality problems. Their fork lets you edit more than one object at a time without the buggy MultiEdit addon, and it has GPU-accelerated lightmap baking, which did not work in Blender 2.79b.

## New things

The `assets` folder has a utility named `dxtcompressor`, which MissingNoGuy55 wrote in C. It does what the old addon did and processes bytes exported by the addon to convert into a DXT image for export to THPS. It also caches the result, compares it to the input, and will reuse it if it matches. It was necessary to develop a tool like this because the old Blender OpenGL API no longer works.

Do note however that depending on how many textures your level uses, the cache can range anywhere from megabytes to several gigabytes. These files do not have to be shared when sharing an exported level.

On Linux, `dxtcompressor` needs an X11 display (it uses GLX). If you run the Flatpak build of Blender under Wayland, the sandbox has no X11 access by default and texture export will fail. Either grant it with `flatpak override --user --socket=x11 org.blender.Blender`, or use the official Linux build from blender.org. The official build is also needed if you compile scripts on export, since that runs `roq.exe` through `wine` on the host.

## THPS2 custom parks

File > Import > THPS2 Custom Park (.prk) builds a park made in THPS2's park editor. It places the pieces, generates the floor and adds the surroundings.

The park editor's piece tables are read from your own copy of the game. Before importing, open the add-on preferences and set these under "THPS2 parks":

* **THPS2 Executable:** the path to your game executable.
* **THPS2 Data Folder (optional):** the folder with `SKED1.PSX` to `SKED4.PSX` and their `_L`, `_W` and `_T` files. If you leave it empty, the importer looks in the folder that holds the `.prk` file.

Like the game, the import leaves out the wall faces that neighbouring pieces turn to each other, so the park looks as it does in the game. A piece with faces left out gets its own copy of its library mesh. Turn off **Hide Faces Between Pieces** to keep every face.

To edit a park, move, turn (about Z, in quarter turns), duplicate or delete its pieces. To add pieces or start a new park, use Add > THPS2 Park. Add > THPS2 Park > Snap Pieces and Rebuild Floor puts the pieces on the grid, shows the floor the game will build, and hides the faces between the pieces again.

File > Export > THPS2 Custom Park (.prk) writes the park. Export stops on anything the park editor would refuse, such as overlapping pieces or pieces outside the grid; the console lists every problem. THPSource2 keeps custom parks in its `Saves` folder.

## THPS2 custom levels (THPSource2)
File > Export > THPS2 Level (THPSource2 Mod) writes the scene as a level that takes the place of one of the game's levels. The result is a THPSource2 mod: a folder in THPSource2's `Mods` folder holding `mod.ini` and a `Data` folder. Pick the replaced level in the game to play yours. To get the original level back, turn the mod off or delete its folder.

The export uses the same THPS2 Executable preference as the parks, to list the game's levels. Its options are:

* **Mods Folder:** THPSource2's `Mods` folder. It defaults to the one next to the game data, if your executable is in THPSource2's `Data/Game` folder.
* **Mod Name:** the mod's folder name, which THPSource2 also shows.
* **Replaces:** the game level your level takes the place of.
* **File Name:** your level's file names, up to 6 letters or digits. The level is written as `<name>.PSX` and its textures as `<name>_L.PSX`. The trigger file is written as the replaced level's `_T.TRG`.

What the export reads from the scene:

* **Geometry:** every visible mesh. Modifiers are applied and faces with more than 4 corners are split into triangles. Each object becomes one model if it is small enough (up to 255 vertices); larger objects are cut into pieces.
* **Textures:** the image of each face's material, taken from the THUG texture slot or else the first Image Texture node. Images larger than 256 x 256 are scaled down, and every image is cut to 16 or 256 colours. Transparent pixels stay transparent.
* **Texture coordinates:** the active UV map. A face can repeat its texture, but only within 256 texels; a face that repeats it further has its UVs clamped, and you get a warning.
* **Vertex colours:** the `color` attribute (which the THPS2 importer makes) or the active colour attribute. 1.0 is the texture's own brightness.
* **Surfaces:** the face's collision flags. Wallride, vert, not skatable and non-collidable carry over. Invisible faces, and faces with the `THPS2_Invisible` material, are solid but not drawn. Faces imported from a THPS2 level keep all of their game surface flags, including trigger zones and terrain bits.
* **Start points:** Restart empties. The empty's −Y axis is the way the skater faces. The first Player 1 restart is where one-player games start, and the first Player 2 or Multiplayer restart is where the second player starts. Horse restarts are named with the `Ho_` prefix the game uses for them. You need at least one restart.
* **Rails:** curves set to Rail, and mesh edges marked as autorails. Closed curves and closed loops of edges make closed rails.
* **Kill zones:** meshes whose Zone, under Object Properties > THPS2 Trigger Zone, is set to Kill Zone. When the skater touches one, the game sends them back to the zone's Restart, or to the Player 1 start if none is picked. A zone's faces are not solid and are not drawn, and they work from both sides. Use them below a level's edges, where the skater would otherwise fall forever.

By default the replaced level's objects file (`_O.PSX`) is not loaded, because its objects are placed for that level. Turn on **Keep the Level's Objects** to load it, together with the replaced level's own texture library, which its objects need. The trigger file holds only your start points, rails and trigger zones. None of the replaced level's other nodes are written, such as its goal items, scripts and sounds.

### Editing a stock level

File > Import > THPS 1st-gen Scene (.psx) with **Start points and rails** turned on also reads the level's `_T.TRG`. It adds the level's start points as Restart empties and its rails as Rail curves. Export the scene over the same level, with **Keep the Level's Objects** on, to play it with your changes.

The import keeps what the export needs to rebuild the level as it was: each object's exact position, each face's surface flags and game normal, each model's name, the start points' scripts, and the whole trigger file. Exported over the same level, the trigger file is written back with every node the scene does not show (objects, goals, gaps, cameras, trigger zones) left where it was, so their links still hold. Only the start points, the rails you changed and anything new are rebuilt. A deleted start point or rail leaves a bare point node in its place. A start point the level's own scripts use is kept, with a warning. In scripted runs, all 13 levels, imported and exported unchanged, behave exactly as the originals.

Exported over a different level, an imported scene is written like a new one: only its start points, rails and kill zones, because the other nodes belong to the level they came from.

### Gaps

A level built from a new scene can't have gaps of its own yet. An imported stock level keeps its gaps, but only when it's exported over the level it came from.

In THPS2, a gap is two trigger zones. Touching the first opens the gap, with a gap id and the second zone's model name checksum. Touching the second zone completes it. The game then looks the id up in a gap table to find the gap's name and score. These tables are compiled into `THawk2.exe`, and the game picks one when a level starts:

| Gap table | Used by | Gaps |
|---|---|---|
| Early levels | Levels 1 to 10 | 415 |
| Late levels | Downhill Jam, Skate Park and Warehouse | 132 |
| Custom parks | Custom parks; filled in from the park when it loads | 16 |

THPSource2 mods can only replace data files, so a mod can't add gaps or rename them. A custom level could only reuse a gap from the replaced level's table, with that gap's stock name and score.

Custom gaps would need THPSource2 to read a gap file from the mod and add it to the table when the level starts, as it already does for custom parks. That runs into career saves:

* Each level has a range of gap ids in the executable. Only gaps in that range count toward its gap checklist.
* The save marks found gaps by their position among the level's gaps.
* Custom gaps inside a level's range would mix up that level's saved gaps. Custom gaps with ids outside every range would score and show their names, but wouldn't count toward the career.

## Examples 
Denetii host a selection of custom levels built with the old addon on the Tony Hawk Archive: https://web.archive.org/web/20220918061304/http://tharchive.net/misc/custom_levels.html
You can also find a larger collection of custom levels at THPSX: http://thpsx.com/community-upload-list/
