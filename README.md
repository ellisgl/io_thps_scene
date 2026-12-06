# io_thps_scene (Blender 5.x fork)
This fork of io_thps_scene aims to bring the addon to a modern Blender version. It targets the Blender 5.x series (tested on 5.3).

This Blender addon allows you to export a scene as a custom level for some of the classic THPS games. Also includes a variety of import tools to load existing levels/assets, as well as a fully integrated lightmap baking tool.

## Why a fork?

Denetii was updating the addon to integrate with Blender 2.8. However, development seems to have stalled, or ceased, years ago. The addon has not been updated in years. In that time, Blender has gone beyond Blender 2, all the way to Blender 4. Simply put, I was tired of waiting and took matters into my own hands. I was exhausted with using Blender 2.79b, which suffers from a multitude of issues both performance and functionality-wise. I also wanted to... be able to edit more than one object without having to use the buggy MultiEdit addon, along with having GPU-accelerated lightmap baking, which did not work with Blender 2.79b (I have an RTX 2070).

## New things

You may notice the presence of a new utility in the `assets` folder, named `dxtcompressor`. This is a utility written in C by me that basically does what the old addon did and processes bytes exported by the addon to convert into a DXT image for export to THPS. It also caches the result, compares it to the input, and will reuse it if it matches. It was necessary to develop a tool like this because the old Blender OpenGL API no longer works.

Do note however that depending on how many textures your level uses, the cache can range anywhere from megabytes to several gigabytes. These files do not have to be shared when sharing an exported level.

On Linux, `dxtcompressor` needs an X11 display (it uses GLX). If you run the Flatpak build of Blender under Wayland, the sandbox has no X11 access by default and texture export will fail. Either grant it with `flatpak override --user --socket=x11 org.blender.Blender`, or use the official Linux build from blender.org. The official build is also needed if you compile scripts on export, since that runs `roq.exe` through `wine` on the host.

## What does not work still

Visualization of surface flags is still disabled. Its drawing code has been ported from the old BGL API (Blender OpenGL, removed in Blender 5.0) to the `gpu` module, but it has not been tested yet, so it stays off behind `DRAW_COLLISION_OVERLAY` in `ui_draw.py`.

## Examples 
Denetii host a selection of custom levels built with the old addon on the Tony Hawk Archive: http://tharchive.net/misc/custom_levels.html
You can also find a larger collection of custom levels at THPSX: http://thpsx.com/community-upload-list/
