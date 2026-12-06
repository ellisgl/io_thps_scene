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

import math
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

# Start points, as theme 0 ids; the park editor takes up to 6 Horse start points
START_P1_ID = 0x72
START_P2_ID = 0x73
START_HORSE_ID = 0x74
MAX_HORSE_STARTS = 6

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

    @classmethod
    def new(cls, version, theme):
        """An empty park, as the park editor starts one (level_gen_maps.cpp)."""
        park = cls()
        park.version, park.theme = version, theme
        width, depth = park.size
        park.cells = [ParkCell([0xff] * NUM_LAYERS, [0] * NUM_LAYERS, 1) for _ in range(width * depth)]
        park.items = [blank_item(i) for i in range(NUM_ITEMS)]
        park.trailing = (b"AAA" + b"\0" * 5) * (TRAILING_BYTES // 8)
        return park

    def save(self, path):
        with open(path, "wb") as f:
            f.write(self.to_bytes())

    def upgrade(self):
        """An older (0x4e24) park's items in the current layout, as the game converts them
        when it loads one and saves it again."""
        if self.magic == PRK_MAGIC:
            return
        items = []
        for old in self.items:
            new = bytearray(old[:8])
            new += struct.pack("<H", old[8])   # each end's turn, and the marker above them
            new += bytes([old[9]])
            new += old[10:ITEM_BYTES - 1]
            items.append(bytes(new))
        self.items = items
        self.magic = PRK_MAGIC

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
#- Item records (gaps)
#----------------------------------------------------------------------------------
# A record in the current format: bytes 0-1 the x of each end, 2-3 the layer, 4-5 the z;
# a word of nibbles (the gap's edges at each end); a word with each end's turn (2 bits)
# and the marker above them; the score byte; the name. Marker 0x80 is a free record.
ITEM_FREE = 0x80
ITEM_DISABLED = 0x81


def blank_item(index):
    """A free record, as a new park has it: 'Gap <n>'."""
    item = bytearray([FILL_BYTE] * ITEM_BYTES)
    struct.pack_into("<H", item, 8, (ITEM_FREE << 4) | 0xf)
    item[10] = 0
    name = "Gap {}".format(index + 1).encode("ascii")
    item[11:11 + len(name) + 1] = name + b"\0"
    return bytes(item)


def item_marker(item):
    return struct.unpack_from("<H", item, 8)[0] >> 4


def item_is_used(item):
    return item_marker(item) not in (ITEM_FREE, ITEM_DISABLED)


def item_name(item):
    return item[11:].split(b"\0", 1)[0].decode("ascii", "replace")


def item_end(item, end):
    """(x, layer, z) of one end of a record."""
    return (item[end], item[2 + end], item[4 + end])


def item_with_end(item, end, x, layer, z):
    item = bytearray(item)
    item[end], item[2 + end], item[4 + end] = x, layer, z
    return bytes(item)


def item_freed(item):
    item = bytearray(item)
    high = struct.unpack_from("<H", item, 8)[0]
    struct.pack_into("<H", item, 8, (high & 0xf) | (ITEM_FREE << 4))
    return bytes(item)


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
                    position = position_of(x, z, k, rotation, shapes[piece_id], park.size)
                    placements.append(Placement(piece_id, x, z, k, rotation, is_floor, position))
    return placements


#----------------------------------------------------------------------------------
#- Building a park from placed pieces (the export side)
#----------------------------------------------------------------------------------
class ParkPiece:
    """A piece to write: its theme piece id, origin cell, layer and quarter turns.
    `gap_ends` are the (item, end) pairs of the gaps that end on it, and `original` the
    (x, z, layer, rotation) it had when it was read, if it was read from a park."""
    __slots__ = ("piece_id", "x", "z", "layer", "rotation", "label", "gap_ends", "original")

    def __init__(self, piece_id, x, z, layer, rotation, label="", gap_ends=(), original=None):
        self.piece_id = piece_id
        self.x, self.z, self.layer = x, z, layer
        self.rotation = rotation & 3
        self.label = label or "piece {}".format(piece_id)
        self.gap_ends = [tuple(e) for e in gap_ends]
        self.original = tuple(original) if original is not None else None


def position_of(x, z, layer, rotation, shape, size):
    """Where build_pieces puts a piece: (x, y, z) in game units (y points down)."""
    width, depth = size
    a, b = shape.offsets(rotation)
    return ((x - width // 2) * CELL_SIZE + a, -LAYER_HEIGHT * layer, (depth // 2 - z) * CELL_SIZE - b)


def cell_at(position, size):
    """The cell (x, z) and layer a point in game units is in."""
    width, depth = size
    px, py, pz = position
    return (math.floor(px / CELL_SIZE) + width // 2, depth // 2 - 1 - math.floor(pz / CELL_SIZE),
            round(-py / LAYER_HEIGHT))


def cell_from_position(position, rotation, shape, size):
    """The inverse of layout(): a piece's position in game units -> (x, z, layer) and how
    far, in game units, the position is from that cell's exact spot."""
    width, depth = size
    a, b = shape.offsets(rotation)
    px, py, pz = position
    fx = (px - a) / CELL_SIZE + width // 2
    fz = depth // 2 - (pz + b) / CELL_SIZE
    fk = -py / LAYER_HEIGHT
    x, z, k = round(fx), round(fz), round(fk)
    off = max(abs(fx - x) * CELL_SIZE, abs(fz - z) * CELL_SIZE, abs(fk - k) * LAYER_HEIGHT)
    return x, z, k, off


def gaps_by_piece(park):
    """(x, z, layer) of a piece -> the (item, end) pairs of the used gaps that end on it."""
    ends = {}
    for i, item in enumerate(park.items):
        if not item_is_used(item):
            continue
        for end in range(2):
            x, layer, z = item_end(item, end)
            ends.setdefault((x, z, layer), []).append((i, end))
    return ends


def build_park(base, pieces, tables, shapes):
    """A park with `base`'s header, gaps and trailing table and the given pieces (a list of
    ParkPiece). Returns (park, errors, warnings): with errors the park must not be written.
    Every check follows what the park editor allows (level_editor_cursor.cpp, cursor_place)."""
    errors, warnings = [], []
    park = Park()
    park.magic, park.version, park.theme = base.magic, base.version, base.theme
    park.items = list(base.items)
    park.trailing = base.trailing
    park.upgrade()
    width, depth = park.size
    same_grid = len(base.cells) == width * depth
    park.padding = base.padding if same_grid else b""
    theme = park.theme

    slots = {}              # (x, z, layer) -> piece stored there
    occupied = {}           # (x, z, layer) -> piece that fills the slot
    heights = [[1] * width for _ in range(depth)]
    good = []
    for piece in pieces:
        shape = shapes.get(piece.piece_id)
        if shape is None or tables.find(piece.piece_id, theme) is None:
            errors.append("{}: piece {} is not a {} park piece".format(piece.label, piece.piece_id, THEME_NAMES[theme]))
            continue
        try:
            tables.list_position(piece.piece_id, theme)
        except ParkFormatError as e:
            errors.append("{}: {}".format(piece.label, e))
            continue
        w, d = shape.footprint(piece.rotation)
        solid = bool(tables.kind(piece.piece_id, theme) & KIND_SOLID)
        height = shape.layers if solid else 1
        if piece.x < 0 or piece.z < 0 or piece.x + w > width or piece.z + d > depth:
            errors.append("{}: cell ({}, {}) with its {}x{} footprint is outside the {}x{} park".format(
                piece.label, piece.x, piece.z, w, d, width, depth))
            continue
        if piece.layer < 0 or piece.layer + height > NUM_LAYERS:
            errors.append("{}: layer {} is out of range (pieces stack up to {} layers)".format(piece.label, piece.layer, NUM_LAYERS))
            continue
        key = (piece.x, piece.z, piece.layer)
        if key in slots:
            errors.append("{} and {} are both at cell ({}, {}), layer {}".format(slots[key].label, piece.label, *key))
            continue
        slots[key] = piece
        clash = None
        for zz in range(piece.z, piece.z + d):
            for xx in range(piece.x, piece.x + w):
                for k in range(piece.layer, piece.layer + height):
                    other = occupied.get((xx, zz, k))
                    if other is not None and clash is None:
                        clash = other
                    occupied[(xx, zz, k)] = piece
                if solid:
                    heights[zz][xx] = max(heights[zz][xx], piece.layer + height + 1)
        heights[piece.z][piece.x] = max(heights[piece.z][piece.x], piece.layer + 1)
        if clash is not None:
            errors.append("{} overlaps {}".format(piece.label, clash.label))
        good.append((piece, shape, w, d, solid, height))

    # A piece rests on the ground the solid pieces under it make (the editor only places
    # a piece on level ground). One that does not is still written: the game fills the
    # layers under its own cell.
    for piece, shape, w, d, solid, height in good:
        grounds = set()
        for zz in range(piece.z, piece.z + d):
            for xx in range(piece.x, piece.x + w):
                ground = 0
                for k in range(piece.layer):
                    below = occupied.get((xx, zz, k))
                    if below is not None and tables.kind(below.piece_id, theme) & KIND_SOLID:
                        ground = k + 1
                grounds.add(ground)
        if grounds != {piece.layer}:
            warnings.append("{} at cell ({}, {}), layer {} does not rest on level ground".format(
                piece.label, piece.x, piece.z, piece.layer))

    starts = {}
    for piece, *_rest in good:
        rec = tables.find(piece.piece_id, theme)
        starts[rec.ids[0]] = starts.get(rec.ids[0], 0) + 1
    if starts.get(START_HORSE_ID, 0) > MAX_HORSE_STARTS:
        errors.append("The park has {} Horse start points; the park editor takes up to {}".format(
            starts[START_HORSE_ID], MAX_HORSE_STARTS))
    for start_id, who in ((START_P1_ID, "Player 1"), (START_P2_ID, "Player 2")):
        if starts.get(start_id, 0) > 1:
            warnings.append("The park has {} {} start points; the park editor keeps one".format(starts[start_id], who))

    park.cells = []
    for z in range(depth):
        for x in range(width):
            old = base.cells[z * width + x] if same_grid else None
            refs = [0xff] * NUM_LAYERS
            # Empty slots keep whatever turn the cell had: the game leaves it there
            rotations = list(old.rotations) if old else [0] * NUM_LAYERS
            for k in range(NUM_LAYERS):
                piece = slots.get((x, z, k))
                if piece is not None:
                    refs[k] = tables.list_position(piece.piece_id, theme)
                    rotations[k] = piece.rotation
            park.cells.append(ParkCell(refs, rotations, heights[z][x]))

    _rebuild_gaps(park, [g[0] for g in good], warnings)
    return park, errors, warnings


def _rebuild_gaps(park, pieces, warnings):
    """Move the ends of every used gap to where its pieces are now; free the gaps whose
    piece is gone, as the park editor does when a piece is deleted."""
    claims = {}
    for piece in pieces:
        for item_end_pair in piece.gap_ends:
            claims.setdefault(item_end_pair, []).append(piece)
    for i, item in enumerate(park.items):
        if not item_is_used(item):
            continue
        name = item_name(item)
        moved = []
        new = item
        for end in range(2):
            was = item_end(item, end)
            owners = claims.get((i, end), [])
            if not owners:
                new = None
                break
            if len(owners) > 1:
                # A duplicated piece copies its gap ends: keep the one that has not moved
                stay = [p for p in owners if (p.x, p.layer, p.z) == was]
                owner = stay[0] if stay else owners[0]
                warnings.append("Gap '{}': {} pieces claim one end; kept {}".format(name, len(owners), owner.label))
            else:
                owner = owners[0]
            if owner.original is not None and owner.original[3] != owner.rotation:
                warnings.append("Gap '{}': {} was turned; check the gap in the park editor".format(name, owner.label))
            moved.append((owner.x - was[0], owner.layer - was[1], owner.z - was[2]))
            new = item_with_end(new, end, owner.x, owner.layer, owner.z)
        if new is None:
            park.items[i] = item_freed(item)
            warnings.append("Gap '{}' was removed: a piece it ends on is gone".format(name))
            continue
        if moved[0] != moved[1]:
            warnings.append("Gap '{}': its ends moved apart; check the gap in the park editor".format(name))
        park.items[i] = new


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


#----------------------------------------------------------------------------------
#- Faces hidden between pieces
#----------------------------------------------------------------------------------
# The game drops the wall faces two neighbouring pieces turn to each other (gen_objs_out.cpp,
# out_remove_hidden and out_hide_pair): a wall face (its corners share one x or one z) and a
# face of another piece in the same plane, facing the other way, take their overlap off each
# other's area; a face with less than HIDE_AREA left, or no more than 1/32 of what it had
# before, is not built.
HIDE_AREA = 0x12d           # square game units
WALL_TOLERANCE = 1.5        # game units a wall face's corners may stray from its plane
KIND_NO_HIDING = 0x01       # a piece kind bit: its faces are never hidden


def _wall(points):
    """(axis, plane coordinate, 2D points) of a wall face (game units), or None. Axis 0: the
    plane x = c, the 2D points (z, y); axis 2: z = c, (x, y)."""
    for axis, other in ((0, 2), (2, 0)):
        values = [p[axis] for p in points]
        if max(values) - min(values) <= WALL_TOLERANCE:
            return axis, sum(values) / len(values), [(p[other], p[1]) for p in points]
    return None


def _signed_area(poly):
    return sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
               for i in range(len(poly))) / 2


def _clip(subject, clip):
    """Sutherland-Hodgman: `subject` cut to the convex polygon `clip` (counter-clockwise)."""
    out = list(subject)
    for i in range(len(clip)):
        a, b = clip[i], clip[(i + 1) % len(clip)]
        inside = lambda p: (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= 0
        points, out = out, []
        for j in range(len(points)):
            p, q = points[j], points[(j + 1) % len(points)]
            if inside(q):
                if not inside(p):
                    out.append(_cross(a, b, p, q))
                out.append(q)
            elif inside(p):
                out.append(_cross(a, b, p, q))
        if not out:
            break
    return out


def _cross(a, b, p, q):
    dx1, dy1 = b[0] - a[0], b[1] - a[1]
    dx2, dy2 = q[0] - p[0], q[1] - p[1]
    d = dx1 * dy2 - dy1 * dx2
    if d == 0:
        return q
    t = ((a[0] - p[0]) * dy1 - (a[1] - p[1]) * dx1) / -d
    return (p[0] + t * dx2, p[1] + t * dy2)


def overlap_area(a, b):
    """The area two convex polygons (2D) share."""
    a = a if _signed_area(a) >= 0 else a[::-1]
    b = b if _signed_area(b) >= 0 else b[::-1]
    shared = _clip(a, b)
    return abs(_signed_area(shared)) if len(shared) >= 3 else 0.0


def hidden_faces(pieces):
    """The faces the game does not build. `pieces` is a list of (key, kind, faces), each face
    (index, corners in game units, normal); returns a set of (key, index)."""
    walls = {}
    for key, kind, faces in pieces:
        if kind & KIND_NO_HIDING:
            continue
        for index, points, normal in faces:
            wall = _wall(points)
            if wall is None:
                continue
            axis, plane, flat = wall
            if abs(normal[axis]) < 0.5 or abs(_signed_area(flat)) == 0:
                continue
            facing = 1 if normal[axis] > 0 else -1
            walls.setdefault(axis, []).append([key, index, plane, facing, flat, abs(_signed_area(flat))])
    hidden = set()
    for axis, faces in walls.items():
        faces.sort(key=lambda w: w[2])
        for i, a in enumerate(faces):
            for b in faces[i + 1:]:
                if b[2] - a[2] > WALL_TOLERANCE:
                    break
                if a[0] == b[0] or a[3] == b[3]:
                    continue
                if (a[0], a[1]) in hidden and (b[0], b[1]) in hidden:
                    continue
                shared = overlap_area(a[4], b[4])
                if shared <= 0:
                    continue
                for face in (a, b):
                    before = face[5]
                    face[5] = before - shared
                    if face[5] < HIDE_AREA or face[5] <= before / 32:
                        hidden.add((face[0], face[1]))
    return hidden
