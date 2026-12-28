GUIDE = """Gridiron is a pixel canvas. Sprites are files, e.g. knight.grid.json. x goes right, y down, from 0. Colors are single-character palette keys; '.' is transparent.

Never draw blind. Send one edit, open the picture it returns, say what is weak, fix that, look again. Each picture has a code printed in it, which the next step must give as seen. Expect many small passes.
1. Silhouette first, in one color. Make it read in the small plain view. Then colors, then shading, then details, as separate edits.
2. Few colors: 3-4 shades per material, shadows cooler and highlights warmer.
3. One light direction. Shade in solid clusters, not scattered pixels.
4. Trust the text rows over the picture for exact positions.
5. Outlines follow the style asked for: bold and dark, or softened with tint_outline.
6. Animation: use parts (far_arm, body, head, near_arm). Finish one frame, copy it, shift parts with pose, redraw limbs that bend. In a walk the planted foot stays on the ground line. Name each animation; compare poses with onion.
7. Tiles: check with view mode tile.
If the user has concept art, link it with reference before drawing.
Export needs the code from view mode review of the final pixels. Act on what each review shows, as often as it takes.
Notes the user pins appear in replies. Fix what is marked, check whether it applies to other frames or views too, then resolve the note."""

OPS = """Operations, applied in order; if any is invalid nothing is drawn:
{"op":"rows","x":0,"y":0,"rows":["..aa..",".abba."]} types a block of palette keys. '.' makes a pixel transparent, '_' leaves it as it is. All rows must be the same length; spaces are ignored. Usually the best way to draw.
{"op":"pixels","color":"a","at":[[3,4],[5,4]]}
{"op":"line","color":"a","from":[0,0],"to":[7,3]}
{"op":"rect","color":"a","x":0,"y":0,"w":4,"h":4,"fill":true}
{"op":"fill","color":"a","at":[3,3]} floods the connected area of one color.
With mirror (not for move or tint_outline), give only one half of the drawing; the other half is the flipped copy.
{"op":"move","by":[0,2]} shifts everything on the frame, here 2 down. Add x, y, w, h to move only that area, such as an arm. "copy":true leaves the original in place. Moved pixels cover what they land on; transparent ones do not.
{"op":"tint_outline","from":"o","to":{"q":"sS","D":"Rrd"}} is optional, for soft outlines: each o pixel that borders only s or S becomes q, and so on. It stays o where different materials meet.
{"op":"clear"} empties a part (or the area x, y, w, h), to redraw it.
An operation can name its own "part":"near_leg" and "frame":2, so one edit can draw a whole pose or a whole cycle.
Use color "." to erase. Drawing off the canvas is an error unless the operation has "clip":true."""
