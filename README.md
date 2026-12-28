# Gridiron

A pixel canvas for AI agents. An agent draws on a grid, sees the result after every edit, and corrects it. You watch in your browser and pin notes to the parts you want changed. No image generator is involved: the agent chooses every pixel.

It runs on Windows, macOS and Linux.

## Set up

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), which fetches Python and everything else, and [git](https://git-scm.com/downloads) if you do not have it.
2. In a terminal, install the `gridiron` command:

   ```sh
   uv tool install git+https://github.com/ProbablyDylan/gridiron
   ```

   If it warns that a folder is not on your PATH, run `uv tool update-shell` and open a new terminal. Later, close Claude Code and run `uv tool upgrade gridiron` to get the newest version (Windows cannot replace the program while it is running).

3. Go to the folder where your sprites should live, and connect Claude Code to it:

   ```sh
   cd ~/my-game/sprites
   claude mcp add gridiron -- gridiron mcp --root .
   ```

4. Start Claude Code in that folder, or restart it if it was open. `/mcp` should list gridiron as connected.

The agent can only read and write inside that folder. Other MCP clients can run `gridiron mcp --root FOLDER` as a stdio server. An agent with a shell can use the command directly: `gridiron guide` explains how to draw.

## From concept art to a sprite

1. Open a second terminal in your sprites folder, then open the live page and leave it running: `gridiron serve .`
2. Ask Claude Code: *"Use Gridiron to make a 48x52 idle sprite for a side-scroller, in hero.grid.json. Create the sprite first, then wait for my reference."*
3. On the page, press **Add reference**, or drop or paste your picture. Say what matters: *"Keep the red scarf and the big boots."* The picture is saved in a `refs` folder beside the sprite, and the agent is told.
4. Watch it draw. Mark anything you want changed with Box, Brush or Pin, write a note, and press **Send**. Ask the agent to *wait for my notes* when it finishes a pass, and it will pick them up as you send them.
5. Settle one standing pose before animating. Every frame is built from it.
6. Then ask: *"Now a walk cycle, 8 frames"*, and *"Export a sprite sheet of everything as hero.png."*

Concept art rarely survives being shrunk. The agent redraws it: it keeps the few things that make the character recognisable and drops the rest. Your picture is never changed.

## In your game

A sheet export gives `hero.png`, with every frame in one row, and `hero.json` with the size, position and time of each frame. Animation names are in `frameTags`. The format is Aseprite's, which many engines can import, often through a plugin. If yours cannot, slice the sheet by the frame size. Turn off texture smoothing, or the pixels will blur.

## How it keeps agents looking

Every edit returns a picture with a short code printed inside it, and the next step must quote that code. The reply's text never contains it. Export needs the codes from a review of exactly those pixels: plain, in silhouette, by brightness and at true size, with a ghost of the previous frame for animations.

This proves that a picture was opened, not that it was judged well. An agent can still draw everything in one edit, review it once and export. Each export says how many reviews and later changes went into it, so you can tell. An agent that cannot see pictures can make one edit and no more.

## Files

- **Sprites** are readable JSON and suit git. Each has one palette of up to 81 colors, any size, and any number of frames, grouped into named animations. A character can be divided into parts, such as a head and a near arm, that move separately.
- **Exports** are PNG, a sprite sheet with JSON, or GIF. `overwrite` only replaces an earlier export that has not been edited since.
- **`.gridiron/`** beside your sprites holds undo history, previews and notes. Git ignores it. If you move a sprite, move it and `refs` too. If you rename one, give its folder in `.gridiron` the same new name, or its notes and undo history stay behind.

## Not included yet

Importing an existing PNG as an editable sprite, and painting on the live page yourself.

## Develop

`uv run pytest`. All behaviour lives in `src/gridiron/api.py`; `server.py` (MCP), `cli.py` and `page.py` (live page) are front ends over it. To run your own copy while you change it: `uv tool install -e /path/to/gridiron`.

## Licence

MIT. See [LICENSE](LICENSE). What you draw with it is yours.
