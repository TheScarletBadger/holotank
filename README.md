# Holotank

Holotank provides an initially empty 3D environment where a robot avatar is placed under the control of an LLM (designed with local hosting in mind). The avatar can move around, sense, interact with, and modify its environment. Its abilities include:

- Painting walls and canvases with designs produced by the LLM.
- Placing objects selected from a premade object library.
- Creating any solid object the LLM can design.
- Reading poems from a library of public domain texts.
- Writing notes authored by the LLM on signs.

**Working so far:** the room, the animated robot, moving, conjuring, changing, removing and using objects,
creating objects of its own design, painting, writing signs, looking through its own eyes, lighting, saving, the text world map, and a
model that decides what to do.

Note: Holotank is entirely vibe-coded. I take no credit for its code.

## Example

The first four cycles of one run, starting from an empty room. The bot chose everything in it, drew the paintings and designed the majority of the 3D
objects. The LLM here was Claude Opus 5.6; Creative abilities and directions vary widely by model.

| | |
|---|---|
| **Empty room**<br>![The robot in an empty grid room](docs/example/cycle-0.jpg) | **After 2 cycles**<br>![A tree with a stool beside it, in front of painted evening hills and a moon over water](docs/example/cycle-2.jpg) |
| **After 3 cycles**<br>![A path from the painted hills to the tree, and the robot sitting by a lantern on a bent post](docs/example/cycle-3.jpg) | **After 4 cycles**<br>![A painted shore with a wooden jetty and a bell, and the robot at the water's edge](docs/example/cycle-4.jpg) |

## Test: three models, one empty room

Grok 4.7, GPT-6.3 Astra and Claude Opus 5.6 were each given the same empty room, the same tools and $2 of API use. None of them was
told what to make, and each could look at its work through the robot's eyes. The animation shows the three rooms being built, sped up,
followed by a look around the finished rooms.

![Three empty grid rooms side by side, filling up step by step, then a look around each finished room](docs/test/three-builds.gif)

| | Grok 4.7 | GPT-6.3 Astra | Claude Opus 5.6 |
|---|---|---|---|
| **What it made** | A furnished room with a different painting on each wall, a painted canvas and a cypress tree of its own design | One moonlit mountain scene, with a trail that runs off the wall and across the floor | One evening around the whole room, with a river that flows out of the wall, and a boat and a sunrise of its own design |
| **Actions** | 57 | 23 | 26 |

All three chose dusk or night for their first painting. This was one run each, so it's an example and not a benchmark.

## Behavioural Loop

Holotank doesn't give the LLM any goals, and it only has a personality if you write one. Instead it enforces a behaviour loop where each cycle consists of the following stages:

1. The robot 'takes stock': it considers the current state of the environment and its recent actions. It then produces its 'thoughts' on this in the form of a summary sentence which enters the LLM's context.
2. The robot comes up with an objective to achieve this cycle.
3. The robot creates a set of 1-5 actions required for it to achieve this objective.
4. The robot enacts these actions using tool calls handled by Holotank.

If an action fails, the reason goes back to the LLM and it tries again. A plan ends early after three failed tries, after four walks in
a row that don't bring it further, or when the robot decides to end it. The panel on the right logs every thought and plan with its
actions underneath; click one to read the reasoning behind it.

## Context Preservation

The log is the robot's memory, so its thoughts, plans, actions and everything it has read stay in its context. When that gets
full, older plans are cut down to an outline: what it thought and planned while taking stock, how the plan ended, and which texts it
read with what it thought of them. The latest plans stay whole. If that isn't enough, the oldest items in memory fade away.
**Context** under the model's name shows how much of the context the last message to the model filled, with a mark where older plans
start to be cut down.

**Cycles**, below it, counts how many times the robot has been round the whole behavioural loop. It goes up when a plan is over,
whether it was carried out or given up, and goes back to 0 when the room is reset. A saved session keeps its own count.

## Running Holotank

Double-click `Start Holotank.bat`. A terminal shows the log and the room opens in your browser. Closing the terminal stops the server.

First-time setup: `pip install -r requirements.txt`, then `powershell -ExecutionPolicy Bypass -File tools/make_shortcut.ps1`
for the desktop icon. The page loads Three.js from a CDN, so it needs an internet connection.

## Choosing a model

Open the settings (gear icon), choose the connection, address and model, and press **Apply**. Then press **Start**.
The robot is paused whenever Holotank opens.

| Connection | Context length | GPU offload |
|---|---|---|
| LM Studio | Set from here, reloads the model | Set from here, reloads the model |
| Ollama | Set from here | Set from here. At 100% Ollama decides by itself |
| Other (OpenAI-compatible) | Enter what the server uses | Not available |

## Details

**Sessions** in the settings keeps the room, the log and the pictures of what the robot looked at in one file in `data/sessions`.
Loading it goes back to that moment with the robot paused, and pressing Start carries on with its plan. The settings are not part of
it, so the model and the personality stay as they are. **Reset environment** clears the room, the log and the robot's memory, and
leaves the settings and saved sessions as they are.

**Reading:** using a book or bookcase opens one of the poems in `holotank/poems.json`. The whole poem goes into the robot's
memory, and the thought it has about it appears in the bubble and the log. A bookcase gives a poem it hasn't read yet, until
it has read them all. A book always holds the same poem. If the robot is sitting and the book or bookcase is
within 2 m of its seat, the book floats over to it. Further away, it fetches the book and goes back to its seat to read. Nothing
tells the robot that it should read, only that it can.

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

**Creating:** besides the ready-made objects it can conjure, the robot can create any solid object it wants. It picks a spot and a size,
and a glowing blue grid, a cube, appears there. It is then asked what to make of it: a title, a sentence about what it is, a short plan, and
the [Three.js](https://threejs.org) code that builds it. Models are much better at that than at listing shapes and coordinates. Holotank
carries out the code, scales the result to the size that was chosen, and lets it build up inside the grid piece by piece. All the while the
robot holds up its arm, as when it conjures. If the code doesn't work, the robot is told what is wrong and on which line, and gets three
tries. If none works the empty grid stays, and `redesign_object` tries again.

When the object is there, the robot steps back once. A model that can look at pictures is shown two sides of it and lists what looks
wrong, and Holotank points out pieces that float. If there is anything on the list, the robot changes its code to put it right. With
`redesign_object` it gets its code back later to change what it likes. Click `Created "..."` in the log to see the object, what was
put right and the code.

The code runs in a sealed place in the browser page: a hidden frame that can't reach the room, the settings or the network, apart from
loading Three.js, and that is stopped after 6 seconds. Only the finished surface comes out. That means Holotank has to be open in a tab
while the robot creates something. The tab can be in the background. Models that reason first are asked not to for this step in LM Studio
and Ollama, because they tend to write the whole thing in their heads and run out of room.

Older versions called these sculptures, and made them of simple shapes that melt together. Those stay as they are, under their new name:
`sculpture_1` becomes `creation_1`. If the robot redesigns one, it makes it anew in code.

What the model is told is at the top of `holotank/mind.py`. It includes a list of everything it can make and what each thing is
for, built from `holotank/catalogue.py`. Nothing there gives it a personality or a task.

**Personality:** to give the robot one, tick **Enabled** under Personality in the settings and describe it in your own words, in up to
2,000 characters. The text is added, word for word, to everything the robot is asked from then on: its thoughts, plans and actions, and
what it paints, writes and creates. When it is switched off the text is kept but the robot isn't told about it. What the robot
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
| `create_object(at=[0, 2], size="medium")` | Make an empty grid appear, then ask the model what to create. Optional: `facing` |
| `redesign_object(object="creation_1")` | Ask the model what to change about something it created |
| `paint_surface(surface="north wall", color="cream")` | Plain paint |
| `paint_surface(surface="floor", pattern="brick", colors=["red", "cream"])` | A pattern. `colors` is optional, background first |
| `paint_mural(surface="north wall")` | Go to a surface and ask the model what to draw on it. Optional: `at`, `size`, `repeat` |
| `remove_paint(layer="window_1")`, `remove_paint(surface="north wall")` | Take off one layer, or strip back to the grid |
| `wait(seconds=5)` | Do nothing for a while |
| `paint_canvas(object="canvas_1", picture="<svg ...>...</svg>", title="Stormy sea")` | By hand only: paint a canvas yourself |
| `paint_drawing(surface="north wall", picture="<svg ...>...</svg>", at=[2, 1.5], size=[1, 1], title="Window")` | By hand only: put a vector drawing on a surface yourself |
| `write_sign(object="sign_1", text="Gone reading")` | By hand only: write on a sign yourself |
| `build_object(object="creation_1", code="...", title="Cat")` | By hand only: write the code of a creation yourself |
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

**Creations:** `"small"` is 0.4 m high and can stand on tables, `"medium"` 1 m and `"large"` 1.8 m, or give a height in metres.
`modify_object` moves, turns and resizes them. The code is the body of a JavaScript function that is given `THREE` and returns a
`THREE.Group`, with y up and the front towards +z. The units don't matter, because the whole is scaled. Up to 120,000 triangles are
drawn. Lights, textures and animation are left out.

```
build_object(object="creation_1", title="Ball on a box", code="const g = new THREE.Group(), red = new THREE.MeshStandardMaterial({ color: 'red' }); const box = new THREE.Mesh(new THREE.BoxGeometry(40, 40, 40), red), ball = new THREE.Mesh(new THREE.SphereGeometry(20), red); box.position.y = 20; ball.position.y = 58; g.add(box, ball); return g;")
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
- `holotank/parts.py`: the shapes of creations from before they were made in code
- `holotank/tools.py`: the commands
- `holotank/mind.py`: the robot's turns, memory and instructions
- `holotank/connections.py`: LM Studio, Ollama and OpenAI-compatible servers
- `holotank/settings.py`: connection, model and personality settings
- `holotank/sessions.py`: saving the room, the log and the pictures together, and loading them again
- `server.py`: web server
- `web/`: the 3D view (`room.js`, `robot.js`, `objects.js`, `paint.js`, `patterns.js`, `creation.js`, `sign.js`, `eyes.js`, `mind.js`),
  and the sealed place where creations are built (`model.js`, and `carver.js` inside it)
- `docs/example/`, `docs/test/`: the pictures in this README
- `tests/`: run with `python -m pytest`
