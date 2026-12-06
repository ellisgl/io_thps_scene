#############################################
# THPS2 CUSTOM PARK (.PRK) FORMAT
#############################################
# Reads THPS2 park files and the park editor's piece tables, and works out where
# every piece of a park goes. Nothing in here uses bpy, so it can be tested on its
# own. The layout follows the decompiled game in THPSource2 (src/runtime/
# level_gen_prk.cpp, level_gen_pieces.cpp, gen_piece_tables.cpp, gen_objs_pool.cpp).
#
# The piece tables are not shipped with the add-on: they are read from the user's
# own THawk2.exe.

import struct

PRK_MAGIC = 0x4e25          # current format
PRK_MAGIC_OLD = 0x4e24      # older format (item byte one earlier)

# Park version -> (width, depth) in cells
PARK_SIZES = { 0: (16, 16), 1: (24, 24), 2: (30, 30), 3: (30, 18), 4: (60, 6) }

THEME_NAMES = [ "Power Plant", "Industrial", "Outdoor", "School" ]

CELL_SIZE = 0x154           # 340: one cell, in game units
LAYER_HEIGHT = 0xaa         # 170: one layer
NUM_LAYERS = 5
NUM_ITEMS = 10
ITEM_BYTES = 0x24
TRAILING_BYTES = 0x40
FILL_BYTE = 0x33            # the game's allocator fill: the unused cell byte and the file padding

# Piece kind bits (byte +0x24 of a piece record)
KIND_SOLID = 0x10           # takes every layer it spans
KIND_NO_FLOOR = 0x02        # no floor under it on its own layer
KIND_SUNKEN = 0x04          # in game: no floor under it above ground level

# The specially handled pieces, as theme 0 ids (gen_piece_tables.cpp, pieces_setup):
# the fill piece of each layer, and the 2x1 and 2x2 pieces the fill is merged into.
FILL_IDS = [ 0x15, 0x24, 0x24, 0x24, 0x24 ]
FILL_2X1_IDS = [ 0x17, 0x2b, 0x2b, 0x2b, 0x2b ]
FILL_2X2_IDS = [ 0x76, 0x2a, 0x2a, 0x2a, 0x2a ]

# Addresses in THawk2.exe (retail PC build)
EXE_PIECE_RECORDS = 0x00528820
EXE_RECORD_BYTES = 0x25
EXE_LISTED_PIECES = 0x0052a0c0

EMPTY = 0xffff


class ParkFormatError(Exception):
    pass


#----------------------------------------------------------------------------------
#- Piece tables
#----------------------------------------------------------------------------------
class PieceRecord:
    def __init__(self, index, ids, name, kind):
        self.index = index      # position in the record table
        self.ids = ids          # the piece's id in each of the 4 themes (= model index in SKEDn.PSX)
        self.name = name
        self.kind = kind

    def __repr__(self):
        return "PieceRecord({}, {}, {!r}, kind=0x{:02x})".format(self.index, self.ids, self.name, self.kind)


class PieceTables:
    def __init__(self, records, listed):
        self.records = records  # list of PieceRecord
        self.listed = listed    # list position -> theme 0 id (0xff: empty position)

    @classmethod
    def from_exe(cls, path):
        with open(path, "rb") as f:
            data = f.read()
        reader = _PEReader(data)
        records = []
        va = EXE_PIECE_RECORDS
        while True:
            raw = reader.read(va, EXE_RECORD_BYTES)
            if raw[0] == 0xff:
                break
            name = raw[4:0x24].split(b"\0", 1)[0].decode("ascii", "replace")
            records.append(PieceRecord(len(records), list(raw[0:4]), name, raw[0x24]))
            va += EXE_RECORD_BYTES
            if len(records) > 255:
                raise ParkFormatError("Piece record table has no end marker; is this the retail THawk2.exe?")
        listed = []
        va = EXE_LISTED_PIECES
        while True:
            value = reader.read(va, 1)[0]
            if value == 0xfe:
                break
            listed.append(value)
            va += 1
            if len(listed) > 255:
                raise ParkFormatError("Listed piece table has no end marker; is this the retail THawk2.exe?")
        if not records or not listed:
            raise ParkFormatError("No piece tables found; is this the retail THawk2.exe?")
        return cls(records, listed)

    def find(self, piece_id, theme):
        """Record whose id in `theme` is `piece_id` (None if there is none)."""
        for rec in self.records:
            if rec.ids[theme] == piece_id:
                return rec
        return None

    def theme_id(self, theme0_id, theme):
        rec = self.find(theme0_id, 0)
        if rec is None:
            raise ParkFormatError("No piece with theme 0 id {}".format(theme0_id))
        return rec.ids[theme]

    def translate(self, position, theme):
        """A cell's stored reference (position in the listed pieces) -> the theme's piece id."""
        if position == 0xff:
            return EMPTY
        if position >= len(self.listed):
            raise ParkFormatError("Piece reference {} is outside the listed pieces".format(position))
        theme0_id = self.listed[position]
        if theme0_id == 0xff:
            return EMPTY
        return self.theme_id(theme0_id, theme)

    def list_position(self, piece_id, theme):
        """The theme's piece id -> its position in the listed pieces (the value a .PRK stores)."""
        if piece_id == EMPTY:
            return 0xff
        rec = self.find(piece_id, theme)
        if rec is None:
            raise ParkFormatError("No piece with id {} in theme {}".format(piece_id, theme))
        wanted = rec.ids[0]
        for position, value in enumerate(self.listed):
            if value == wanted:
                return position
        raise ParkFormatError("Piece {!r} is not in the listed pieces".format(rec.name))

    def kind(self, piece_id, theme):
        rec = self.find(piece_id, theme)
        return 3 if rec is None else rec.kind

    def name(self, piece_id, theme):
        rec = self.find(piece_id, theme)
        return "piece_{}".format(piece_id) if rec is None else rec.name


class _PEReader:
    """Reads bytes of a PE image by virtual address."""
    def __init__(self, data):
        if data[:2] != b"MZ":
            raise ParkFormatError("Not a Windows executable")
        pe = struct.unpack_from("<I", data, 0x3c)[0]
        if data[pe:pe+4] != b"PE\0\0":
            raise ParkFormatError("Not a Windows executable")
        num_sections = struct.unpack_from("<H", data, pe + 6)[0]
        opt_size = struct.unpack_from("<H", data, pe + 20)[0]
        image_base = struct.unpack_from("<I", data, pe + 24 + 28)[0]
        self.data = data
        self.sections = []
        for i in range(num_sections):
            o = pe + 24 + opt_size + 40 * i
            vsize, va, rsize, raw = struct.unpack_from("<IIII", data, o + 8)
            self.sections.append((image_base + va, max(vsize, rsize), raw, rsize))

    def read(self, va, length):
        for start, size, raw, rsize in self.sections:
            if start <= va and va + length <= start + size:
                offset = va - start
                if offset + length > rsize:
                    raise ParkFormatError("Address 0x{:08x} is not in the file".format(va))
                return self.data[raw + offset:raw + offset + length]
        raise ParkFormatError("Address 0x{:08x} is not in the executable".format(va))


#----------------------------------------------------------------------------------
#- .PRK files
#----------------------------------------------------------------------------------
class ParkCell:
    __slots__ = ("refs", "rotations", "layers")

    def __init__(self, refs, rotations, layers):
        self.refs = refs            # 5 stored references (positions in the listed pieces, 0xff: none)
        self.rotations = rotations  # 5 quarter turns (0..3)
        self.layers = layers        # how many layers the cell's stack uses (0..7)


class Park:
    def __init__(self):
        self.magic = PRK_MAGIC
        self.version = 0
        self.theme = 0
        self.cells = []             # row-major: index = z * width + x
        self.items = []             # 10 raw item records (gaps), kept as stored
        self.trailing = b"\0" * TRAILING_BYTES
        self.padding = b""          # bytes after the content (the file is padded to 0x80)

    @property
    def size(self):
        if self.version not in PARK_SIZES:
            raise ParkFormatError("Unsupported park version {}".format(self.version))
        return PARK_SIZES[self.version]

    def cell(self, x, z):
        return self.cells[z * self.size[0] + x]

    @classmethod
    def from_bytes(cls, data):
        if len(data) < 12:
            raise ParkFormatError("Park file is too short")
        park = cls()
        park.magic, park.version, park.theme = struct.unpack_from("<III", data, 0)
        if park.magic not in (PRK_MAGIC, PRK_MAGIC_OLD):
            raise ParkFormatError("Not a THPS2 park file (magic 0x{:x})".format(park.magic))
        if park.theme >= len(THEME_NAMES):
            raise ParkFormatError("Unknown park theme {}".format(park.theme))
        width, depth = park.size
        offset = 12
        end = offset + width * depth * 8 + NUM_ITEMS * ITEM_BYTES + TRAILING_BYTES
        if len(data) < end:
            raise ParkFormatError("Park file is truncated")
        for _ in range(width * depth):
            refs = list(data[offset:offset + 5])
            packed = struct.unpack_from("<H", data, offset + 6)[0]
            layers = packed & 7
            packed >>= 3
            rotations = []
            for _k in range(5):
                rotations.append(packed & 3)
                packed >>= 2
            park.cells.append(ParkCell(refs, rotations, layers))
            offset += 8
        for _ in range(NUM_ITEMS):
            park.items.append(bytes(data[offset:offset + ITEM_BYTES]))
            offset += ITEM_BYTES
        park.trailing = bytes(data[offset:offset + TRAILING_BYTES])
        offset += TRAILING_BYTES
        park.padding = bytes(data[offset:])
        return park

    @classmethod
    def load(cls, path):
        with open(path, "rb") as f:
            return cls.from_bytes(f.read())

    def to_bytes(self):
        width, depth = self.size
        if len(self.cells) != width * depth:
            raise ParkFormatError("Park has {} cells, expected {}".format(len(self.cells), width * depth))
        out = bytearray(struct.pack("<III", self.magic, self.version, self.theme))
        for cell in self.cells:
            packed = 0
            for k in range(5):
                packed |= (cell.rotations[k] & 3) << (2 * k)
            packed = (packed << 3) | (cell.layers & 7)
            out += bytes(cell.refs) + bytes([FILL_BYTE]) + struct.pack("<H", packed & 0xffff)
        for item in self.items:
            out += item
        out += self.trailing
        content = len(out)
        if self.padding:
            out += self.padding
        else:
            # The game pads the file to a multiple of 0x80
            out += bytes([FILL_BYTE]) * (((content + 0x7f) & ~0x7f) - content)
        return bytes(out)


#----------------------------------------------------------------------------------
#- Piece geometry (from a PSX model's bounding box)
#----------------------------------------------------------------------------------
class PieceShape:
    """What the game derives from a model's header (gen_objs_pool.cpp, in_set_data)."""
    __slots__ = ("width", "layers", "depth", "xmin", "xmax", "zmin", "zmax")

    def __init__(self, bbox, kind):
        xmax, xmin, ymax, ymin, zmax, zmin = bbox
        self.xmin, self.xmax, self.zmin, self.zmax = xmin, xmax, zmin, zmax
        self.width = _cells(xmax - xmin, CELL_SIZE)
        layers = _cells(ymax - ymin, LAYER_HEIGHT)
        self.layers = max(layers, 1) if (kind & KIND_SOLID) else 1
        self.depth = _cells(zmax - zmin, CELL_SIZE)

    def footprint(self, rotation):
        """(width, depth) in cells after `rotation` quarter turns."""
        return (self.depth, self.width) if rotation & 1 else (self.width, self.depth)

    def offsets(self, rotation):
        """turn_piece: how far the piece's origin sits from the cell corner, in game units."""
        return {
            0: (-self.xmin, self.zmax),
            1: (self.zmax, self.xmax),
            2: (self.xmax, -self.zmin),
            3: (-self.zmin, -self.xmin),
        }[rotation & 3]


def _cells(extent, unit):
    cells = extent // unit
    if extent % unit > unit - 4:
        cells += 1
    return cells


#----------------------------------------------------------------------------------
#- Laying out a park
#----------------------------------------------------------------------------------
class Placement:
    __slots__ = ("piece_id", "x", "z", "layer", "rotation", "is_floor", "position")

    def __init__(self, piece_id, x, z, layer, rotation, is_floor, position):
        self.piece_id = piece_id
        self.x, self.z, self.layer = x, z, layer
        self.rotation = rotation
        self.is_floor = is_floor
        self.position = position    # (x, y, z) in game units (y points down)

    def __repr__(self):
        return "Placement(id={}, cell=({}, {}), layer={}, rot={}, floor={})".format(
            self.piece_id, self.x, self.z, self.layer, self.rotation, self.is_floor)


def piece_grid(park, tables):
    """The park's cells as theme piece ids: grid[z][x] = [(id, rotation)] * 5."""
    width, depth = park.size
    grid = []
    for z in range(depth):
        row = []
        for x in range(width):
            cell = park.cell(x, z)
            stack = []
            for k in range(NUM_LAYERS):
                if k < cell.layers and cell.refs[k] != 0xff:
                    stack.append((tables.translate(cell.refs[k], park.theme), cell.rotations[k]))
                else:
                    stack.append((EMPTY, 0))
            row.append(stack)
        grid.append(row)
    return grid


def floor_grid(park, tables, shapes, in_game=True):
    """build_floor_table (level_gen_pieces.cpp): the fill pieces under the park's stacks,
    merged into 2x2 and 2x1 pieces. Returns grid[z][x] = [(id, rotation)] * 5."""
    width, depth = park.size
    theme = park.theme
    fill = [tables.theme_id(i, theme) for i in FILL_IDS]
    fill_2x1 = [tables.theme_id(i, theme) for i in FILL_2X1_IDS]
    fill_2x2 = [tables.theme_id(i, theme) for i in FILL_2X2_IDS]
    pieces = piece_grid(park, tables)

    floor = [[[[EMPTY, 0] for _ in range(NUM_LAYERS)] for _ in range(width)] for _ in range(depth)]
    for z in range(depth):
        for x in range(width):
            layers = park.cell(x, z).layers
            for y in range(NUM_LAYERS):
                if y < layers:
                    floor[z][x][y][0] = fill[y]

    for y in range(NUM_LAYERS):
        for z in range(depth):
            for x in range(width):
                if y >= park.cell(x, z).layers:
                    continue
                piece_id, rotation = pieces[z][x][y]
                if piece_id == EMPTY:
                    continue
                shape = shapes[piece_id]
                w, d = shape.footprint(rotation)
                kind = tables.kind(piece_id, theme)
                height = shape.layers
                if z + d > depth:
                    raise ParkFormatError("Piece at ({}, {}) runs off the park".format(x, z))
                if kind & KIND_SOLID:
                    first = 1 if y <= 0 else 0
                    for zz in range(z, z + d):
                        for xx in range(x, x + w):
                            for j in range(height - first):
                                _clear_floor(floor, xx, zz, y + first + j)
                if kind & KIND_NO_FLOOR:
                    for zz in range(z, z + d):
                        for xx in range(x, x + w):
                            _clear_floor(floor, xx, zz, y)
                if in_game and (kind & KIND_SUNKEN) and y > 0:
                    for zz in range(z, z + d):
                        for xx in range(x, x + w):
                            _clear_floor(floor, xx, zz, y)

    layers = NUM_LAYERS if in_game else 1
    for a in range(layers):
        for zi in range(0, depth, 2):
            for xi in range(0, width, 2):
                cells = [(xi, zi), (xi + 1, zi), (xi, zi + 1), (xi + 1, zi + 1)]
                if all(_floor_id(floor, cx, cz, a) == fill[a] for cx, cz in cells):
                    floor[zi][xi][a][0] = fill_2x2[a]
                    for cx, cz in cells[1:]:
                        floor[cz][cx][a][0] = EMPTY
    for a in range(layers):
        for zi in range(depth):
            for xi in range(width):
                if floor[zi][xi][a][0] != fill[a]:
                    continue
                if xi < width - 1 and floor[zi][xi + 1][a][0] == fill[a]:
                    floor[zi][xi][a] = [fill_2x1[a], 0]
                    floor[zi][xi + 1][a][0] = EMPTY
                elif zi < depth - 1 and floor[zi + 1][xi][a][0] == fill[a]:
                    floor[zi][xi][a] = [fill_2x1[a], 3]
                    floor[zi + 1][xi][a][0] = EMPTY
    return [[[tuple(s) for s in stack] for stack in row] for row in floor]


def _clear_floor(floor, x, z, layer):
    # The game writes straight into the row, so a layer past 4 lands in the next
    # cell's slots; such stacks do not occur in a valid park, so they are ignored.
    if 0 <= layer < NUM_LAYERS and 0 <= z < len(floor) and 0 <= x < len(floor[0]):
        floor[z][x][layer][0] = EMPTY


def _floor_id(floor, x, z, layer):
    if 0 <= z < len(floor) and 0 <= x < len(floor[0]):
        return floor[z][x][layer][0]
    return EMPTY


def layout(park, tables, shapes, in_game=True):
    """Every piece of the park and its floor, placed as build_pieces does.
    `shapes` maps a theme piece id (model index) to its PieceShape."""
    width, depth = park.size
    placements = []
    for is_floor, grid in ((False, piece_grid(park, tables)), (True, floor_grid(park, tables, shapes, in_game))):
        for z in range(depth):
            for x in range(width):
                for k in range(NUM_LAYERS):
                    piece_id, rotation = grid[z][x][k]
                    if piece_id == EMPTY:
                        continue
                    if piece_id not in shapes:
                        raise ParkFormatError("Piece id {} has no model in the theme's library".format(piece_id))
                    a, b = shapes[piece_id].offsets(rotation)
                    px = (x - width // 2) * CELL_SIZE + a
                    pz = (depth // 2 - z) * CELL_SIZE - b
                    py = -LAYER_HEIGHT * k
                    placements.append(Placement(piece_id, x, z, k, rotation, is_floor, (px, py, pz)))
    return placements


def read_psx_model_bboxes(path):
    """The bounding box (xmax, xmin, ymax, ymin, zmax, zmin) of every model in a THPS2
    .PSX file, in model order (the order a piece id indexes)."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"\x04\x00\x02\x00":
        raise ParkFormatError("{} is not a THPS2 PSX file".format(path))
    obj_count = struct.unpack_from("<I", data, 8)[0]
    offset = 12 + obj_count * 36
    mdl_count = struct.unpack_from("<I", data, offset)[0]
    pointers = struct.unpack_from("<{}I".format(mdl_count), data, offset + 4)
    return [struct.unpack_from("<6h", data, ptr + 12) for ptr in pointers]


def library_shapes(psx_path, tables, theme):
    """PieceShape for every model of a theme's library, keyed by piece id."""
    shapes = {}
    for piece_id, bbox in enumerate(read_psx_model_bboxes(psx_path)):
        shapes[piece_id] = PieceShape(bbox, tables.kind(piece_id, theme))
    return shapes


def library_name(theme):
    """The park editor's model library for a theme: SKED<n>.PSX, SKED<n>_L.PSX, ..."""
    return "SKED{}".format(theme + 1)


def world_name(park):
    """The surroundings for the park's size: SKED<n>_W<version + 1>.PSX."""
    return "{}_W{}".format(library_name(park.theme), park.version + 1)
