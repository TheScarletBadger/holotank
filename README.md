# Holotank

A 3D holodeck-style room where a robot avatar, eventually driven by a local LLM, can move around,
conjure objects, paint surfaces and sculpt.

**Working so far:** the room, the animated robot, moving, conjuring, changing, removing and using objects,
lighting, saving, and the text world map. The model is not connected yet; commands are typed by hand.

## Running it

Double-click the **Holotank** desktop icon, or `Start Holotank.bat`. A terminal shows the log and the room
opens in your browser. Closing the terminal stops the server.

First-time setup: `pip install -r requirements.txt`, then `powershell -ExecutionPolicy Bypass -File tools/make_shortcut.ps1`
for the desktop icon. The page loads Three.js from a CDN, so it needs an internet connection.

## Commands

Coordinates are metres, `[0, 0]` is the centre of the room, x runs west to east and y south to north.

| Command | Effect |
|---|---|
| `move(to=[3, -2])` | Walk to a point |
| `move(to="north wall")`, `move(to="sofa_1")` | Walk up to a wall or object and face it |
| `move(to=[3, -2], face="east")`, `move(face="south")` | Face a direction, wall, object or point |
| `conjure_object(type="sofa", at="north wall")` | Make an object. Optional: `facing`, `color`, `size` |
| `conjure_object(type="spotlight", at=[0, 4], target=[0, 2])` | A beam from the ceiling to the floor |
| `modify_object(object="sofa_1", color="red")` | Change `at`, `facing`, `color`, `size` or a spotlight's `target` |
| `remove_object(object="sofa_1")` | Make it disappear |
| `use_object(object="sofa_1")` | Sit on a seat, or switch a light on or off |
| `reset()` | Empty the room |
| `test_block(at=[2, 2], size=[1, 1, 1])`, `clear_test_blocks()` | Testing only: temporary obstacles |

**Types:** chair, armchair, sofa, stool, table, coffee_table, desk, shelf, floor_lamp, table_lamp, lantern, spotlight,
rug, potted_plant, vase, picture_frame, clock.

**Places for `at`:** `[x, y]`, `"north wall"`, `"north-east corner"`, `"centre"`, `"on table_1"`, `"under table_1"`,
`"above sofa_1"`, and `"left of"`, `"right of"`, `"in front of"`, `"behind"` or `"next to"` an object. Left and right are
as you look at the object's front.

**Sizes:** `"small"`, `"medium"`, `"large"`, or metres: `[width, depth, height]`, `[width, depth]` for rugs,
`[width, height]` for things on walls, and the beam width for spotlights.

The room is saved to `data/room.json` after every command and restored when the server starts.

Programs can send the same commands to `POST /api/command` as
`{"tool": "move", "args": {"to": [3, -2]}}`; the reply arrives when the robot has finished.

## Layout

- `holotank/world.py`: world state, pathfinding, movement and the text map
- `holotank/catalogue.py`: object types, sizes and colours
- `holotank/placement.py`: working out where objects go and whether they fit
- `holotank/tools.py`: the commands
- `server.py`: web server
- `web/`: the 3D view (`room.js`, `robot.js`, `objects.js`)
- `tests/`: run with `python -m pytest`
