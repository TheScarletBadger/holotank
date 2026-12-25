"""What can be conjured, and in which colours. All sizes are metres, scaled to suit the 1.4 m robot."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Spec:
    w: float                  # left to right, seen from the front
    d: float                  # front to back
    h: float
    color: str
    front: bool = True        # does it matter which way it faces?
    seat: float = 0.0         # height of the seat, if the robot can sit on it
    side_entry: bool = False  # can the robot sit down from the side (no armrests)?
    slots: tuple = (0.0,)     # sideways places to sit, as a fraction of the width
    surface: bool = False     # can small things stand on it?
    small: bool = False       # can it stand on a surface?
    wall: bool = False        # hangs on a wall
    hang: float = 1.65        # how high its centre is, if it does
    flat: bool = False        # lies on the floor and is walked over
    light: bool = False       # can be switched on and off
    reads: bool = False       # holds something to read
    paints: bool = False      # can be painted on
    writes: bool = False      # can be written on
    mirrors: bool = False     # shows the robot itself

    @property
    def use(self):
        """What use_object does with it, if anything."""
        return ("sit" if self.seat else "switch on or off" if self.light else "read" if self.reads else "paint a picture" if self.paints
                else "write on" if self.writes else "see yourself in" if self.mirrors else None)


SPECS = {
    "chair": Spec(0.46, 0.5, 0.86, "orange", seat=0.38, side_entry=True),
    "armchair": Spec(1.0, 0.85, 0.8, "mustard", seat=0.36),
    "sofa": Spec(1.9, 0.85, 0.78, "teal", seat=0.36, slots=(0.0, -0.27, 0.27)),
    "stool": Spec(0.38, 0.38, 0.46, "red", seat=0.46, side_entry=True),
    "table": Spec(1.4, 0.85, 0.68, "walnut", surface=True),
    "coffee_table": Spec(1.0, 0.55, 0.36, "walnut", surface=True),
    "desk": Spec(1.3, 0.65, 0.68, "walnut", surface=True),
    "bookcase": Spec(1.0, 0.34, 1.2, "walnut", reads=True),
    "book": Spec(0.2, 0.26, 0.05, "burgundy", small=True, reads=True),
    "floor_lamp": Spec(0.42, 0.42, 1.5, "warm white", light=True),
    "table_lamp": Spec(0.28, 0.28, 0.42, "warm white", small=True, light=True),
    "lantern": Spec(0.2, 0.2, 0.34, "amber", small=True, light=True),
    "spotlight": Spec(1.6, 1.6, 0.0, "white", light=True),
    "rug": Spec(2.4, 1.6, 0.012, "coral", flat=True),
    "potted_plant": Spec(0.42, 0.42, 0.75, "terracotta", small=True),
    "vase": Spec(0.18, 0.18, 0.36, "sky blue", small=True),
    "picture_frame": Spec(0.8, 0.04, 0.6, "walnut", wall=True),
    "sign": Spec(2.0, 0.04, 0.8, "cream", wall=True, writes=True),
    "clock": Spec(0.4, 0.05, 0.4, "teal", wall=True),
    "mirror": Spec(0.8, 0.04, 1.2, "gold", wall=True, hang=1.4, mirrors=True),      # level with its face, and just clear of a sofa
    "canvas": Spec(0.9, 0.7, 1.5, "oak", paints=True),      # with the easel it stands on
}
BLOCK = Spec(1.0, 1.0, 1.0, "slate", front=False)  # the temporary test obstacle
CREATION = Spec(1.0, 1.0, 1.0, "blue")      # of the robot's own design, made with create_object. Its shape decides its size
MADE = {"block": BLOCK, "creation": CREATION}    # can be in the room, but not conjured

ALIASES = {
    "couch": "sofa", "settee": "sofa", "bench": "sofa", "plant": "potted_plant", "pot_plant": "potted_plant",
    "lamp": "floor_lamp", "standing_lamp": "floor_lamp", "desk_lamp": "table_lamp", "spot_light": "spotlight",
    "shelf": "bookcase", "bookshelf": "bookcase", "shelves": "bookcase", "poem": "book", "carpet": "rug", "picture": "picture_frame",
    "painting": "picture_frame", "easel": "canvas", "signboard": "sign", "notice": "sign", "wall_sign": "sign", "statue": "creation", "sculpture": "creation", "wall_clock": "clock", "wall_mirror": "mirror", "looking_glass": "mirror", "dining_table": "table", "dining_chair": "chair",
}

COLORS = {
    "white": "#f4f1ea", "warm white": "#ffd9a0", "cream": "#f3e6c8", "grey": "#8b929c", "slate": "#4a5a6e",
    "black": "#23262b", "red": "#d9412f", "coral": "#ff6b57", "orange": "#f08030", "amber": "#ffb02e",
    "yellow": "#f7cf3d", "mustard": "#d9a21b", "lime": "#9fd13c", "green": "#3f9d54", "mint": "#8fe0bd",
    "teal": "#1f938c", "turquoise": "#35c7c0", "sky blue": "#79bdf0", "blue": "#2f6fe0", "navy": "#22386b",
    "purple": "#8450c8", "pink": "#f58fb6", "magenta": "#dc3f94", "terracotta": "#c4623e", "brown": "#7a4e2e",
    "walnut": "#6d4426", "oak": "#c0905a", "gold": "#d8ab44", "sage": "#9caf88", "beige": "#d9c7a3",
    "lavender": "#b9a4dc", "burgundy": "#7a2335", "charcoal": "#3b4048",
}

# Pictures a frame gets when none is chosen. web/objects.js draws them.
READY_MADE = {"sunburst": "a sunburst over hills", "shapes": "abstract shapes"}

SIZE_WORDS = {"small": 0.8, "medium": 1.0, "large": 1.25}
CREATION_HEIGHTS = {"small": 0.4, "medium": 1.0, "large": 1.8}
SMALL = 0.5          # creations up to this high can stand on tables
MAX_TEXT = 100       # characters on a sign
MAX_LAMPS = 8        # the browser draws every light for real, so there is a limit
MAX_SPOTLIGHTS = 6
MAX_CREATIONS = 20
MAX_ITEMS = 60


def spec_of(kind):
    return SPECS.get(kind) or MADE[kind]


def label(kind):
    return kind.replace("_", " ")
