# Holotank

A 3D holodeck-style room where a robot avatar, driven by a local LLM, moves around, conjures objects, paints and
sculpts as it likes.

**Working so far:** the room, the animated robot, moving, conjuring, changing, removing and using objects,
painting, writing signs, sculpting, looking through its own eyes, lighting, saving, the text world map, and a model that decides what to do.

## Running it

Double-click the **Holotank** desktop icon, or `Start Holotank.bat`. A terminal shows the log and the room
opens in your browser. Closing the terminal stops the server.

First-time setup: `pip install -r requirements.txt`, then `powershell -ExecutionPolicy Bypass -File tools/make_shortcut.ps1`
for the desktop icon. The page loads Three.js from a CDN, so it needs an internet connection.

## The robot's mind

Open the settings (gear icon), choose the connection, address and model, and press **Apply**. Then press **Start**.
The robot is paused whenever Holotank opens.

| Connection | Context length | GPU offload |
|---|---|---|
| LM Studio | Set from here, reloads the model | Set from here, reloads the model |
| Ollama | Set from here | Set from here. At 100% Ollama decides by itself |
| Other (OpenAI-compatible) | Enter what the server uses | Not available |

The robot lives in short plans. First it takes stock: it considers the room and what it has been doing, and has a thought about
it, in one sentence. With that thought in mind it then settles on one objective, with one to five actions to reach it. These are two
separate requests to the model. The thought and then the objective appear in the thought bubble, and the plan stays pinned at the
top of the panel.
Then it reasons and acts through the tools below. Once it has done the actions it listed, it takes stock and chooses its
next objective, so bigger projects run over several plans. Walking only ticks off an action that is about walking: "Sit on the chair"
is done by sitting down. If an action fails, the reason goes back to the model and it thinks again; after three failed tries, or four
walks in a row that don't bring the plan further, the plan is over. It can also end a plan early with `finish_plan`. The panel on the right logs
every thought and plan with its actions underneath; click one to read the reasoning behind it.

The log is also the robot's memory, so its thoughts, plans, actions and everything it has read stay in its context. When that gets
full, older plans are cut down to an outline: what it thought and planned while taking stock, how the plan ended, and which texts it
read with what it thought of them. The latest two plans stay whole. If that isn't enough, the oldest part fades. The panel
still shows everything. **Context** under the model's name shows how much of the context the last message to the model filled, with
a mark where older plans start to be cut down.

**Sessions** in the settings keeps the room, the log and the pictures of what the robot looked at in one file in `data/sessions`.
Loading it goes back to that moment with the robot paused, and pressing Start carries on with its plan. The settings are not part of
it, so the model and the personality stay as they are. **Reset environment** clears the room, the log and the robot's memory, and
leaves the settings and saved sessions as they are.

**Reading:** using a book or bookcase opens one of the poems in `holotank/poems.json`. The whole poem goes into the robot's
memory, and the thought it has about it appears in the bubble and the log. A bookcase gives a poem it hasn't read yet, until
it has read them all. A book always holds the same poem. If the robot is sitting, it fetches the book and goes back to its seat to
read. Nothing tells the robot that it should read, only that it can.

**Painting:** a canvas starts blank. When the robot uses one, it walks up to it and is asked for a picture: an SVG drawing, a
title and a sentence about what it shows. It gets three tries if the drawing has mistakes. Click `Painted "..."` in the log to
see the picture. The robot remembers the title and the sentence. Using the canvas again paints over it.

Walls, the floor and the ceiling work the same way with `paint_mural`: the robot chooses a surface, walks there, and is then asked for
the picture, in the shape of the area it chose. A drawing with another shape is shown whole in the middle of the area. Plain colours and
patterns go on at once with `paint_surface`.

**Signs:** a sign hangs on a wall. As soon as it hangs, the robot is asked what to write on it, up to 100 characters, and gets three
tries if that is too long. Using the sign later lets it change the text. The letters are made as large as fits. What every sign says is
part of what the robot senses.

**Looking:** with `look_at` the robot turns to something and sees it through its own eyes: a picture 60 degrees wide, taken from its
head. If it stands too close to see all of an object or painted layer, it steps back first. In a seat it stays where it is. What it
notices appears in the bubble and the log, together with the picture. It remembers what it noticed, not the picture. This is only
offered to models that can look at pictures. LM Studio and Ollama say which ones can; for other servers there is a tick box in the
settings. The browser draws the picture, so Holotank has to be open in a tab, which can be in the background. The latest 300 pictures
are kept, until the environment is reset.

**Mirrors:** a mirror hangs on a wall. When the robot uses one, it stands in front of it and sees its own reflection, with the room behind
it and the other way round, as in a real mirror. What it notices is kept in the same way as when it looks at something. In the 3D view the
glass is plain. Looking at a mirror with `look_at` only shows the mirror itself.

**Sculpting:** the robot picks a spot and a size, walks there, and a lump of clay appears. It is then asked what to make of it: a
title, a sentence about what it shows, and a list of parts. Each part is attached to another in plain words, such as "ear, on the
head, top left, pointing up", because models are much better at that than at coordinates. Holotank works out the positions, fills
small gaps such as a missing size, and scales the whole to the size that was chosen. The parts melt together where they meet. The
robot gets three tries if something is wrong. If none works the lump stays, and `modify_sculpture` tries again. With the same tool
it can later add, change and remove parts. Click `Sculpted "..."` in the log to see the sculpture and its parts.

What the model is told is at the top of `holotank/mind.py`. It includes a list of everything it can make and what each thing is
for, built from `holotank/catalogue.py`. Nothing there gives it a personality or a task.

**Personality:** to give the robot one, tick **Enabled** under Personality in the settings and describe it in your own words, in up to
2,000 characters. The text is added, word for word, to everything the robot is asked from then on: its thoughts, plans and actions, and
what it paints, writes and sculpts. When it is switched off the text is kept but the robot isn't told about it. What the robot
remembers doesn't change, so reset the environment for a clean start.

For LM Studio on another PC, turn on "Serve on Local Network" in its server settings.

## Commands

These are the model's tools. To run them by hand, open **Developer** at the bottom of the panel.

Coordinates are metres, `[0, 0]` is the centre of the room, x runs west to east and y south to north.

| Command | Effect |
|---|---|
| `move(to=[3, -2])` | Walk to a point. If something stands there, the robot goes up to it |
| `move(to="north wall")`, `move(to="north-east corner")`, `move(to="sofa_1")` | Walk up to a wall, corner or object and face it |
| `move(to=[3, -2], face="east")`, `move(face="south")` | Face a direction, wall, object or point |
| `conjure_object(type="sofa", at="north wall")` | Make an object. Optional: `color`, `size` and `facing`, which the robot always has to give |
| `conjure_object(type="spotlight", at=[0, 4], target=[0, 2])` | A beam from the ceiling to the floor |
| `conjure_object(type="picture_frame", at="north wall", picture="<svg ...>...</svg>", title="Stormy sea")` | A frame with a drawing or a pattern (`picture="damask"`). Without `picture` it gets a ready-made one |
| `modify_object(object="sofa_1", color="red")` | Change `at`, `facing`, `color`, `size`, a spotlight's `target` or a frame's `picture` and `title` |
| `remove_object(object="sofa_1")` | Make it disappear |
| `use_object(object="sofa_1")` | Sit on a seat, switch a light on or off, read a book or something from a bookcase, paint on a canvas, write on a sign, or look into a mirror |
| `look_at(target="sofa_1")` | Look at an object, painted layer, wall, corner, `"floor"`, `"ceiling"`, `"room"` or point (`[x, y]` or `[x, y, height]`) |
| `create_sculpture(at=[0, 2], size="medium")` | Make a lump of clay, then ask the model what to sculpt. Optional: `facing` |
| `modify_sculpture(object="sculpture_1")` | Go back to a sculpture and ask the model what to change |
| `paint_surface(surface="north wall", color="cream")` | Plain paint |
| `paint_surface(surface="floor", pattern="brick", colors=["red", "cream"])` | A pattern. `colors` is optional, background first |
| `paint_mural(surface="north wall")` | Go to a surface and ask the model what to draw on it. Optional: `at`, `size`, `repeat` |
| `remove_paint(layer="window_1")`, `remove_paint(surface="north wall")` | Take off one layer, or strip back to the grid |
| `wait(seconds=5)` | Do nothing for a while |
| `paint_canvas(object="canvas_1", picture="<svg ...>...</svg>", title="Stormy sea")` | By hand only: paint a canvas yourself |
| `paint_drawing(surface="north wall", picture="<svg ...>...</svg>", at=[2, 1.5], size=[1, 1], title="Window")` | By hand only: put a vector drawing on a surface yourself |
| `write_sign(object="sign_1", text="Gone reading")` | By hand only: write on a sign yourself |
| `shape_sculpture(object="sculpture_1", parts=[...], title="Cat", remove=["hat"])` | By hand only: sculpt it yourself, or add, change and remove parts |
| `reset()` | Reset the environment: room, log and memory |
| `test_block(at=[2, 2], size=[1, 1, 1])`, `clear_test_blocks()` | Testing only: temporary obstacles |

**Types:** chair, armchair, sofa, stool, table, coffee_table, desk, bookcase, book, floor_lamp, table_lamp, lantern,
spotlight, rug, potted_plant, vase, picture_frame, sign, clock, mirror, canvas.

**Directions for `facing`:** a direction such as `"south"` or `"north-east"`, or something to face: an object, a wall, a corner or
`[x, y]`. A spotlight shines at what it faces, unless it has a `target`. Things on a wall always face into the room.

**Places for `at`:** `[x, y]`, `"north wall"`, `"north-east corner"`, `"centre"`, `"on table_1"`, `"under table_1"`,
`"above sofa_1"`, and `"left of"`, `"right of"`, `"in front of"`, `"behind"` or `"next to"` an object. Left and right are
as you look at the object's front.

**Sizes:** `"small"`, `"medium"`, `"large"`, or metres: `[width, depth, height]`, `[width, depth]` for rugs,
`[width, height]` for things on walls, and the beam width for spotlights.

**Sculptures:** `"small"` is 0.4 m high and can stand on tables, `"medium"` 1 m and `"large"` 1.8 m, or give a height in metres.
`modify_object` moves, turns and resizes them. A part has a `name`, a `shape` and a `color`, and these depending on the shape:

| Shape | Sizes in cm |
|---|---|
| `ball`, `block` | `width`, `height`, `depth` |
| `limb` (a rod) | `length`, `thick`, `tip` |
| `flat` (wings, ears, petals) | `length`, `width` |

`on` names the part it is attached to, `where` says where on that part (`"top left"`, `"tip"`), `points` which way a limb or flat
part points (`"up back"`), `faces` which way the broad side of a flat part faces (`"up"`, `"front"`, `"side"`), and `mirror=True`
makes a pair. A sculpture has up to 40 parts.

```
shape_sculpture(object="sculpture_1", title="Snowman", parts=[{"name": "body", "shape": "ball", "width": 40, "color": "white"}, {"name": "head", "shape": "ball", "width": 25, "on": "body", "where": "top", "color": "white"}, {"name": "nose", "shape": "limb", "length": 12, "thick": 4, "tip": 1, "on": "head", "where": "front", "color": "orange"}])
```

Something that doesn't quite fit goes to the nearest spot that works, up to 1 m away, and sizes are kept within what the type
allows. The reply says what changed.

**Painting:** surfaces are the four walls, `"floor"` and `"ceiling"`, and layers stack in the order they are painted.
Patterns: stripes, checks, polka_dots, damask, floral, wood_panelling, brick, tiles, floorboards, herringbone.

- `at` is the middle of the painted area: `[position along the wall, height]`, or `[x, y]` on the floor and ceiling. Leave
  out `at` and `size` to cover the whole surface.
- `repeat` is the width of one repeat in metres. It works for patterns, and turns a drawing into wallpaper.
- `name="window"`, or the `title` of a drawing, names the layer `window_1`, which then works in `move(to="window_1")` and `at="under window_1"`.
- Drawings are cut down to shapes, gradients and text. Scripts, pictures and links are left out.

The room is saved to `data/room.json` after every command and restored when the server starts. The settings are in
`data/settings.json`, the log in `data/log.jsonl` and pictures of what the robot looked at in `data/views`.

Programs can send the same commands to `POST /api/command` as
`{"tool": "move", "args": {"to": [3, -2]}}`; the reply arrives when the robot has finished.

## Layout

- `holotank/world.py`: world state, pathfinding, movement and the text map
- `holotank/catalogue.py`: object types, sizes and colours
- `holotank/placement.py`: working out where objects go and whether they fit
- `holotank/paint.py`: paint layers, patterns and checking drawings
- `holotank/sculpt.py`: turning a list of attached parts into shapes with positions
- `holotank/tools.py`: the commands
- `holotank/mind.py`: the robot's turns, memory and instructions
- `holotank/connections.py`: LM Studio, Ollama and OpenAI-compatible servers
- `holotank/settings.py`: connection, model and personality settings
- `holotank/sessions.py`: saving the room, the log and the pictures together, and loading them again
- `server.py`: web server
- `web/`: the 3D view (`room.js`, `robot.js`, `objects.js`, `paint.js`, `patterns.js`, `sculpt.js`, `sign.js`, `eyes.js`, `mind.js`)
- `tests/`: run with `python -m pytest`
