# io_thps_scene (Blender 5.x fork)
This fork of io_thps_scene aims to bring the addon to a modern Blender version. It targets the Blender 5.x series (tested on 5.3).

This Blender addon allows you to export a scene as a custom level for some of the classic THPS games. Also includes a variety of import tools to load existing levels/assets, as well as a fully integrated lightmap baking tool.

## Why a fork?

Denetii was updating the addon to integrate with Blender 2.8. However, development seems to have stalled, or ceased, years ago. The addon has not been updated in years. In that time, Blender has gone beyond Blender 2, all the way to Blender 4. Simply put, I was tired of waiting and took matters into my own hands. I was exhausted with using Blender 2.79b, which suffers from a multitude of issues both performance and functionality-wise. I also wanted to... be able to edit more than one object without having to use the buggy MultiEdit addon, along with having GPU-accelerated lightmap baking, which did not work with Blender 2.79b (I have an RTX 2070).

## New things

You may notice the presence of a new utility in the `assets` folder, named `dxtcompressor`. This is a utility written in C by me that basically does what the old addon did and processes bytes exported by the addon to convert into a DXT image for export to THPS. It also caches the result, compares it to the input, and will reuse it if it matches. It was necessary to develop a tool like this because the old Blender OpenGL API no longer works.

Do note however that depending on how many textures your level uses, the cache can range anywhere from megabytes to several gigabytes. These files do not have to be shared when sharing an exported level.

On Linux, `dxtcompressor` needs an X11 display (it uses GLX). If you run the Flatpak build of Blender under Wayland, the sandbox has no X11 access by default and texture export will fail. Either grant it with `flatpak override --user --socket=x11 org.blender.Blender`, or use the official Linux build from blender.org. The official build is also needed if you compile scripts on export, since that runs `roq.exe` through `wine` on the host.

## THPS2 custom parks

File > Import > THPS2 Custom Park (.prk) builds a park made in THPS2's park editor. It places the pieces, generates the floor and adds the surroundings.

The park editor's piece tables are read from your own copy of the game. Before importing, open the add-on preferences and set these under "THPS2 parks":

* **THPS2 Executable:** the path to your game executable.
* **THPS2 Data Folder (optional):** the folder with `SKED1.PSX` to `SKED4.PSX` and their `_L`, `_W` and `_T` files. If you leave it empty, the importer looks in the folder that holds the `.prk` file.

To edit a park, move, turn (about Z, in quarter turns), duplicate or delete its pieces. To add pieces or start a new park, use Add > THPS2 Park. Add > THPS2 Park > Snap Pieces and Rebuild Floor puts the pieces on the grid and shows the floor the game will build.

File > Export > THPS2 Custom Park (.prk) writes the park. Export stops on anything the park editor would refuse, such as overlapping pieces or pieces outside the grid; the console lists every problem. THPSource2 keeps custom parks in its `Saves` folder.

## What does not work still

Visualization of surface flags is still disabled. Its drawing code has been ported from the old BGL API (Blender OpenGL, removed in Blender 5.0) to the `gpu` module, but it has not been tested yet, so it stays off behind `DRAW_COLLISION_OVERLAY` in `ui_draw.py`.

## Examples 
Denetii host a selection of custom levels built with the old addon on the Tony Hawk Archive: http://tharchive.net/misc/custom_levels.html
You can also find a larger collection of custom levels at THPSX: http://thpsx.com/community-upload-list/
