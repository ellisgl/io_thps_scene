#############################################
# THPS2 LEVEL BUILDING
#############################################
# Turns faces in game coordinates into a THPS2 level .PSX: the faces are gathered into
# small models (as the game's own levels are: up to 64 vertices each), each placed by
# an object, with a normal per face, the colour table for smooth-shaded faces and the
# block map the game finds objects with. Also builds a texture library (_L.PSX).
# Nothing in here uses bpy.

import math
import struct
import zlib
from . import thps2_psx as px

MAX_MODEL_VERTICES = 64     # a model cut from a larger object
MAX_OBJECT_VERTICES = 255   # an object kept whole as one model (vertex indices are bytes)
MAX_MODEL_EXTENT = 16000    # game units: vertices are 16-bit, relative to the object
BLOCKMAP_CELLS = 20         # every level's block map is 20 x 20
CHUNK_SIZE = 1024           # game units: faces are grouped into models by this grid

TAG_RGBS = 0x73424752       # "RGBs": the colour table of smooth-shaded faces

# Collision (the face's surface flags). The game's collision skips a face whose flags have
# 0x0001 without 0x0002; 0x0002 faces are trigger zones; bits 9-12 are the surface's class.
SURFACE_NON_COLLIDABLE = 0x0001
SURFACE_TRIGGER = 0x0002
SURFACE_WALLRIDE = 0x0010
SURFACE_VERT = 0x0040
SURFACE_NOT_SKATEABLE = 0x0100

# The add-on's collision flags (constants.FACE_FLAGS) for the surface bits they show
_COLLISION_BITS = ((SURFACE_WALLRIDE, 0x4), (SURFACE_VERT, 0x8), (SURFACE_NOT_SKATEABLE, 0x2),
                   (SURFACE_TRIGGER, 0x40))
COLLISION_NON_COLLIDABLE = 0x10
SURFACE_FROM_COLLISION = SURFACE_NON_COLLIDABLE | SURFACE_TRIGGER | SURFACE_WALLRIDE | SURFACE_VERT | SURFACE_NOT_SKATEABLE


def surface_to_collision(surface):
    """THPS2 surface flags -> the add-on's collision flags."""
    collision = 0
    for bit, flag in _COLLISION_BITS:
        if surface & bit:
            collision |= flag
    if surface & (SURFACE_NON_COLLIDABLE | SURFACE_TRIGGER) == SURFACE_NON_COLLIDABLE:
        collision |= COLLISION_NON_COLLIDABLE
    return collision


def collision_to_surface(collision, surface=0):
    """The add-on's collision flags -> THPS2 surface flags. `surface` is the face's own
    surface flags (from an imported level), whose other bits are kept."""
    out = surface & ~SURFACE_FROM_COLLISION
    for bit, flag in _COLLISION_BITS:
        if collision & flag:
            out |= bit
    if collision & COLLISION_NON_COLLIDABLE or surface & 3 == 3:
        out |= SURFACE_NON_COLLIDABLE
    return out

# Face flag bits an imported face keeps (their meaning is not known; the others say how
# the face is stored and drawn, and are set from the face)
CARRIED_FACE_FLAGS = 0x0040 | 0x0100 | 0x0200 | 0x0400 | 0x1000 | 0x2000 | 0x4000 | 0x8000

# Face flag sets, as the game's own levels use them
FLAGS_TEXTURED = 0x1023
FLAGS_TEXTURED_SMOOTH = 0x1823
FLAGS_PLAIN = 0x1000
FLAGS_PLAIN_SMOOTH = 0x1800
FLAGS_INVISIBLE = 0x0080

# The PlayStation drawing codes in a flat face's fourth shade byte
CODE_TRI_TEXTURED = 0x24
CODE_QUAD_TEXTURED = 0x2c
CODE_TRI = 0x20
CODE_QUAD = 0x28


#----------------------------------------------------------------------------------
#- The game's level slots (read from THawk2.exe)
#----------------------------------------------------------------------------------
EXE_LEVEL_RECORDS = 0x53c1f8    # the career levels' records in the retail THawk2.exe
EXE_LEVEL_RECORD_BYTES = 0x1ac
EXE_LEVEL_TRG_POINTER = 0x4c    # in a record: the address of the level's trigger file name
LEVEL_SLOT_COUNT = 13


class LevelSlot:
    """A level the game can load: its menu name and the trigger file (e.g. SkWare_T) that
    names everything else it loads."""
    def __init__(self, index, name, trg):
        self.index = index
        self.name = name
        self.trg = trg

    @property
    def base(self):
        """The level's file name stem (SkWare_T -> SkWare)."""
        return self.trg[:-2] if self.trg.upper().endswith("_T") else self.trg


def level_slots(exe_path):
    from .thps2_park import _PEReader, ParkFormatError
    with open(exe_path, "rb") as f:
        reader = _PEReader(f.read())
    slots = []
    for i in range(LEVEL_SLOT_COUNT):
        raw = reader.read(EXE_LEVEL_RECORDS + i * EXE_LEVEL_RECORD_BYTES, EXE_LEVEL_RECORD_BYTES)
        name = raw[:0x20].split(b"\0", 1)[0].decode("ascii", "replace").strip()
        pointer = struct.unpack_from("<I", raw, EXE_LEVEL_TRG_POINTER)[0]
        trg = reader.read(pointer, 16).split(b"\0", 1)[0].decode("ascii", "replace")
        if not name or not trg.upper().endswith("_T"):
            raise ParkFormatError("No level table found; is this the retail THawk2.exe?")
        slots.append(LevelSlot(i, name, trg))
    return slots


MODEL_PROP = "thps2_model"      # object: an imported model's name checksum ("0x...")
OBJECT_PROP = "thps2_object"    # object: an imported object's position (1/4096), flags, unknown_x, unknown_y


def name_checksum(name):
    """A 32-bit name for a texture, palette or model (the game only compares them)."""
    return zlib.crc32(name.lower().encode("utf-8")) & 0xffffffff


class LevelFace:
    """A face in game coordinates (y points down). `points` are 3 or 4 (x, y, z) in
    perimeter order, wound as the game draws them; `uvs` the texel (u, v) of each point."""
    __slots__ = ("points", "uvs", "texture", "colors", "surface", "invisible", "group", "flags", "normal")

    def __init__(self, points, uvs=None, texture=None, colors=None, surface=0, invisible=False, group="", flags=None,
                 normal=None):
        self.points = [tuple(p) for p in points]
        self.uvs = uvs
        self.texture = texture          # texture name checksum, or None
        self.colors = colors            # one (r, g, b) per point, 0..255 (128 is plain)
        self.surface = surface
        self.invisible = invisible
        self.group = group              # faces of one group share models (a Blender object)
        self.flags = flags              # an imported face's own flags: CARRIED_FACE_FLAGS are kept
        self.normal = normal            # an imported face's own normal (4096 = 1): kept if it still fits


class LevelBuilder:
    def __init__(self):
        self.faces = []
        self.groups = {}            # group -> (origin, model name checksum or None)
        self.object_fields = {}     # group -> PsxObject fields an imported object keeps

    def set_group(self, group, origin=None, name=None, fields=None):
        """A group (a Blender object) placed at `origin` (game units): it becomes one model
        there if it fits (MAX_OBJECT_VERTICES, 16-bit coordinates), named `name`. `fields`
        (flags, unknown_x, unknown_y) go on its object when it stays whole."""
        self.groups[group] = (origin, name)
        if fields:
            self.object_fields[group] = fields

    def add(self, face):
        if len(face.points) not in (3, 4):
            raise ValueError("A face has {} points; THPS2 faces have 3 or 4".format(len(face.points)))
        self.faces.append(face)

    # The level PSX ---------------------------------------------------------------
    def build(self):
        textures = []
        texture_index = {}
        for face in self.faces:
            if face.texture is not None and face.texture not in texture_index:
                texture_index[face.texture] = len(textures)
                textures.append(face.texture)
        palette = ColorPalette([c for f in self.faces if f.colors and not f.invisible for c in f.colors])

        psx = px.Psx()
        owners = {}                 # name -> the group that has it (its chunks share it)
        for chunk, origin, name, group in self._chunks():
            whole = origin is not None
            model, origin = self._model(chunk, texture_index, palette, origin)
            obj = px.PsxObject(len(psx.models), tuple(int(round(v * 4096)) for v in origin))
            if whole and group in self.object_fields:
                obj.flags, obj.unknown_x, obj.unknown_y = self.object_fields[group]
            psx.objects.append(obj)
            psx.models.append(model)
            if name is None or owners.get(name, group) != group:   # (objects can share an imported model)
                name = name_checksum("model_{}".format(len(psx.model_names)))
                while name in owners:
                    name = (name + 1) & 0xffffffff
            owners[name] = group
            psx.model_names.append(name)
        psx.texture_names = textures
        psx.tags = [(TAG_RGBS, palette.table()), (px.TAG_BLOCKMAP, blockmap(psx))]
        # Every object points at the colour table's entries
        data = psx.to_bytes()
        rgbs = struct.unpack_from("<I", data, 4)[0] + 8
        for obj in psx.objects:
            obj.unknown_rgbx = rgbs
        return psx

    def _chunks(self):
        """(faces, origin, name, group) of each model: a group whole where it can be, otherwise
        its faces in groups of up to MAX_MODEL_VERTICES vertices, close together, all named
        as the group (a trigger zone's command point finds every piece by the name). Groups come
        in the order they were added, their faces in theirs."""
        groups = {}
        for face in self.faces:
            groups.setdefault(face.group, []).append(face)
        for group, faces in groups.items():
            origin, name = self.groups.get(group, (None, None))
            if origin is not None and self._fits(faces, origin):
                yield faces, origin, name, group
                continue
            cells = {}
            for face in faces:
                cx = sum(p[0] for p in face.points) / len(face.points)
                cy = sum(p[1] for p in face.points) / len(face.points)
                cz = sum(p[2] for p in face.points) / len(face.points)
                cells.setdefault((int(cx // CHUNK_SIZE), int(cy // CHUNK_SIZE), int(cz // CHUNK_SIZE)), []).append(face)
            for key in sorted(cells, key=lambda k: (k[0], k[2], k[1])):
                chunk, verts = [], set()
                for face in cells[key]:
                    new = verts | set(face.points)
                    if len(new) > MAX_MODEL_VERTICES and chunk:
                        yield chunk, None, name, group
                        chunk, new = [], set(face.points)
                    chunk.append(face)
                    verts = new
                if chunk:
                    yield chunk, None, name, group

    @staticmethod
    def _fits(faces, origin):
        local = set()
        for face in faces:
            for p in face.points:
                v = tuple(int(round(p[k] - origin[k])) for k in range(3))
                if any(abs(c) > MAX_MODEL_EXTENT for c in v):
                    return False
                local.add(v)
        return len(local) <= MAX_OBJECT_VERTICES

    def _model(self, faces, texture_index, palette, origin=None):
        points = [p for f in faces for p in f.points]
        lo = [min(p[k] for p in points) for k in range(3)]
        hi = [max(p[k] for p in points) for k in range(3)]
        if origin is None:
            # Vertices are whole units from their object, whose position has a fraction
            # (1/4096): the origin takes the fraction of the first point, so the faces of an
            # imported object (whose points share their object's fraction) land where they were
            first = points[0]
            origin = [round((lo[k] + hi[k]) / 2) + (first[k] - round(first[k])) for k in range(3)]
        origin = [round(v * 4096) / 4096 for v in origin]
        if any(hi[k] - lo[k] > 2 * MAX_MODEL_EXTENT for k in range(3)):
            raise ValueError("A face is larger than {} game units; split it".format(2 * MAX_MODEL_EXTENT))
        model = px.PsxModel()
        model.flags = 0x8
        model.unknown_2 = 0xffff7fff
        index = {}
        for face in faces:
            stored = _stored_order(face.points)
            ids = []
            for p in stored:
                local = tuple(int(round(p[k] - origin[k])) for k in range(3))
                if local not in index:
                    index[local] = len(model.vertices)
                    model.vertices.append(local + (0,))
                ids.append(index[local])
            model.normals.append(_kept_normal(face.normal, _normal([model.vertices[i] for i in ids[:3]])) + (0,))
            model.faces.append(self._face(face, ids, len(model.normals) - 1, texture_index, palette))
        model.compute_bounds()
        model.unknown_1 = int(round(max(math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2) for v in model.vertices) * 4096))
        return model, origin

    def _face(self, face, ids, normal_index, texture_index, palette):
        tri = len(ids) == 3
        textured = face.texture is not None and face.uvs is not None and not face.invisible
        smooth = bool(face.colors) and not face.invisible and len(set(face.colors)) > 1
        if face.invisible:
            flags = FLAGS_INVISIBLE
        elif textured:
            flags = FLAGS_TEXTURED_SMOOTH if smooth else FLAGS_TEXTURED
        else:
            flags = FLAGS_PLAIN_SMOOTH if smooth else FLAGS_PLAIN
        if face.flags is not None and not face.invisible:
            flags = (flags & ~CARRIED_FACE_FLAGS) | (face.flags & CARRIED_FACE_FLAGS)
        if tri:
            flags |= px.FACE_TRIANGLE
        out = px.PsxFace(flags, tuple(ids) + ((0,) if tri else ()))
        out.normal_index = normal_index
        out.surface_flags = face.surface
        if smooth:
            colors = [palette.index(c) for c in _stored_order(face.colors)]
            out.shade = tuple(colors) + ((0,) if tri else ())
        else:
            r, g, b = face.colors[0] if face.colors else (128, 128, 128)
            code = (CODE_TRI_TEXTURED if tri else CODE_QUAD_TEXTURED) if textured else (CODE_TRI if tri else CODE_QUAD)
            out.shade = (_byte(r), _byte(g), _byte(b), code)
        if textured:
            out.texture_index = texture_index[face.texture]
            uvs = [(_byte(u), _byte(v)) for u, v in _stored_order(face.uvs)]
            if tri:
                uvs.append((0, 0))
            out.uv = tuple(c for uv in uvs for c in uv)
        return out


def _stored_order(values):
    """Perimeter order -> the order a face stores: a triangle as it is, a quad as
    0, 1, 3, 2 (the game draws a quad as the triangles 0-1-2 and 1-2-3)."""
    if len(values) == 4:
        return [values[0], values[1], values[3], values[2]]
    return list(values)


def _normal(v):
    a = [v[1][k] - v[0][k] for k in range(3)]
    b = [v[2][k] - v[0][k] for k in range(3)]
    c = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    length = math.sqrt(sum(x * x for x in c))
    if length == 0:
        return (0, -4096, 0)
    return tuple(int(round(-x * 4096 / length)) for x in c)


def _kept_normal(stored, computed):
    """An imported face's own normal while it still agrees with the face (it was made by the
    game's tools, and the collision reads it), else the one computed from the points."""
    if stored is None or not any(stored):
        return computed
    stored = tuple(int(round(c)) for c in stored)
    length = math.sqrt(sum(c * c for c in stored))
    dot = sum(a * b for a, b in zip(stored, computed)) / (length * 4096)
    return stored if dot > 0.999 else computed


def _byte(v):
    return max(0, min(255, int(round(v))))


class ColorPalette:
    """The 256-entry colour table smooth-shaded faces index (median cut)."""
    def __init__(self, colors):
        unique = sorted(set(tuple(_byte(c) for c in color[:3]) for color in colors))
        self.colors = _median_cut(unique, 256) if unique else []
        self._cache = {}

    def index(self, color):
        color = tuple(_byte(c) for c in color[:3])
        if color not in self._cache:
            best = min(range(len(self.colors)), key=lambda i: sum((self.colors[i][k] - color[k]) ** 2 for k in range(3)))
            self._cache[color] = best
        return self._cache[color]

    def table(self):
        colors = list(self.colors) + [(0, 0, 0)] * (256 - len(self.colors))
        return b"".join(bytes((r, g, b, 0)) for r, g, b in colors[:256])


def _median_cut(colors, count):
    return _median_cut_boxes(colors, count)[0]


def _median_cut_boxes(colors, count):
    """(palette, {colour: palette index}): `colors` (unique tuples) cut into at most
    `count` boxes, each box's colours mapped to its average."""
    if len(colors) <= count:
        return list(colors), {c: i for i, c in enumerate(colors)}
    boxes = [list(colors)]
    spans = [_span(boxes[0])]
    while len(boxes) < count:
        widest = max(range(len(boxes)), key=lambda i: spans[i][0])
        span, axis = spans[widest]
        if span <= 0:
            break
        box = boxes.pop(widest)
        spans.pop(widest)
        box.sort(key=lambda c: c[axis])
        half = len(box) // 2
        for part in (box[:half], box[half:]):
            boxes.append(part)
            spans.append(_span(part))
    palette, lookup = [], {}
    for i, box in enumerate(boxes):
        palette.append(tuple(int(round(sum(c[k] for c in box) / len(box))) for k in range(3)))
        for c in box:
            lookup[c] = i
    return palette, lookup


def _span(box):
    """(widest extent, its axis) of a box of colours (-1 for a single colour)."""
    if len(box) < 2:
        return -1, 0
    extents = [max(c[k] for c in box) - min(c[k] for c in box) for k in range(3)]
    axis = max(range(3), key=lambda k: extents[k])
    return extents[axis], axis


def blockmap(psx):
    """The block map: a 20 x 20 grid over the objects, each cell listing the objects whose
    bounds touch it (as the game's levels are built)."""
    boxes = []
    for obj in psx.objects:
        xmax, xmin, _ymax, _ymin, zmax, zmin = psx.models[obj.model_index].bounds
        x, z = obj.position[0], obj.position[2]
        boxes.append((x + xmin * 4096, x + xmax * 4096, z + zmin * 4096, z + zmax * 4096))
    x0 = min(b[0] for b in boxes)
    z0 = min(b[2] for b in boxes)
    extent = max(max(b[1] for b in boxes) - x0, max(b[3] for b in boxes) - z0)
    n = BLOCKMAP_CELLS
    cell = max(-(-extent // n), 1)
    out = bytearray(struct.pack("<4i2H", x0, z0, x0 + n * cell, z0 + n * cell, n, n))
    for cz in range(n):
        for cx in range(n):
            lx, hx = x0 + cx * cell, x0 + (cx + 1) * cell
            lz, hz = z0 + cz * cell, z0 + (cz + 1) * cell
            inside = [i for i, b in enumerate(boxes) if b[0] <= hx and b[1] >= lx and b[2] <= hz and b[3] >= lz]
            out += struct.pack("<3I", 0, 0, len(inside))
            out += struct.pack("<{}I".format(len(inside)), *inside)
            out += struct.pack("<I", 0)
    return bytes(out)


#----------------------------------------------------------------------------------
#- Texture library (_L.PSX)
#----------------------------------------------------------------------------------
TEXTURE_TILED = 0x1         # texture flag: the texture repeats (the game's own use it on most)
MAX_TEXTURE_SIZE = 256      # texture coordinates are bytes
TRANSPARENT = 0x0000        # the colour the game does not draw
OPAQUE_BLACK = 0x0421       # black that is drawn (0x0000 would be see-through)


def to_15bit(r, g, b):
    c = (r >> 3) | ((g >> 3) << 5) | ((b >> 3) << 10)
    return OPAQUE_BLACK if c == TRANSPARENT else c


class TextureLibrary:
    """Textures for a level, written as its _L.PSX: each quantised to a palette of 16 or
    256 colours (15-bit, as the PlayStation's), the name tables the level refers to."""
    def __init__(self):
        self.entries = []           # (checksum, width, height, palette, indices, tiled)
        self.names = {}

    def add(self, name, width, height, pixels, tiled=True):
        """`pixels`: rows from the top, each pixel (r, g, b, a) 0..255. Returns the texture's
        name checksum (what faces refer to)."""
        checksum = name_checksum(name)
        if checksum in self.names:
            return checksum
        if width > MAX_TEXTURE_SIZE or height > MAX_TEXTURE_SIZE:
            raise ValueError("Texture {} is {}x{}; THPS2 textures are at most {} on a side".format(
                name, width, height, MAX_TEXTURE_SIZE))
        colors = []
        for r, g, b, a in pixels:
            colors.append(TRANSPARENT if a < 128 else to_15bit(r, g, b))
        unique = sorted(set(colors))
        if len(unique) <= 16:
            palette = unique
            lookup = {c: i for i, c in enumerate(palette)}
        else:
            transparent = TRANSPARENT in unique
            rgb = [(c & 31, (c >> 5) & 31, (c >> 10) & 31) for c in unique if c != TRANSPARENT]
            reduced, boxes = _median_cut_boxes(rgb, 255 if transparent else 256)
            offset = 1 if transparent else 0
            palette = ([TRANSPARENT] if transparent else []) + [
                (r | (g << 5) | (b << 10)) or OPAQUE_BLACK for r, g, b in reduced]
            lookup = {TRANSPARENT: 0} if transparent else {}
            for r, g, b in rgb:
                lookup[r | (g << 5) | (b << 10)] = boxes[(r, g, b)] + offset
        indices = [lookup[c] for c in colors]
        self.names[checksum] = len(self.entries)
        self.entries.append((checksum, width, height, palette, indices, tiled))
        return checksum

    def size(self, checksum):
        entry = self.entries[self.names[checksum]]
        return entry[1], entry[2]

    def build(self):
        psx = px.Psx()
        psx.texture_names = [e[0] for e in self.entries]
        for i, (checksum, width, height, palette, indices, tiled) in enumerate(self.entries):
            count = 16 if len(palette) <= 16 else 256
            colors = list(palette) + [TRANSPARENT] * (count - len(palette))
            palette_name = name_checksum("palette_{:08x}".format(checksum))
            (psx.palettes4 if count == 16 else psx.palettes8).append((palette_name, colors))
            align = 3 if count == 16 else 1
            row = (width + align) & ~align
            data = bytearray()
            for y in range(height):
                line = indices[y * width:(y + 1) * width] + [0] * (row - width)
                if count == 16:
                    data += bytes(line[x] | (line[x + 1] << 4) for x in range(0, row, 2))
                else:
                    data += bytes(line)
            data += b"\0" * (-len(data) % 4)
            psx.textures.append(px.PsxTexture(TEXTURE_TILED if tiled else 0, count, palette_name, i, width, height, bytes(data)))
        return psx
