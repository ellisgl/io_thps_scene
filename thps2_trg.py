#############################################
# THPS2 .TRG FILES (READ AND WRITE)
#############################################
# A level's trigger file: a table of nodes. Node 0 is the autoexec script, which
# names the start points and loads the texture library; each restart node places a
# start point and loads the level's geometry; rail nodes link into rails. Nodes this
# add-on does not build are kept as their bytes. The layout follows THPSource2
# (src/trg/trg_runtime.cpp, src/runtime/world_trig.cpp, src/runtime/rail_create.cpp).
# Nothing in here uses bpy.

import struct

TRG_MAGIC = b"_TRG"
TRG_VERSION = 2

NODE_POINT = 3
NODE_AUTOEXEC = 4
NODE_AUTOEXEC_2P = 0xf
NODE_RESTART = 8
NODE_RAIL_POINT = 10
NODE_RAIL_START = 11
NODE_COMMAND_POINT = 6
NODE_TERMINATOR = 0xff

SCRIPT_END = 0xffff

# Script commands (opcode: what follows it)
OP_SEND_PULSE = 0x03                # nothing
OP_RESTART_NAMES = 0x02             # names, each ended by a zero byte, then an empty one
OP_SET_FOG = 0x68                   # near, far, a third value
OP_LOAD_RESOURCE = 0x7e             # name (autoexec: the texture library and the objects)
OP_LOAD_LEVEL = 0x80                # name (restart: the level geometry, "load_resource_mode1")
OP_START_RESTART = 0x8c             # name of the one-player start
OP_OBJECTS_NAME = 0x8e              # name ("set_competition_name"; the levels give their _O file)
OP_INITIAL_STATE = 0x93             # one word
OP_KILL_SKATER = 0x98               # nothing: the skater back at the one restart the node links to (KILLBRUCE)
OP_REVERB = 0x9d                    # one word
OP_A6 = 0xa6                        # one word (every level sets it after the fog)
OP_A9 = 0xa9                        # one word
OP_TWO_PLAYER_RESTART = 0xb2        # name of the two-player start

# A rail node's trigger word: the low 4 bits are the rail's kind, bits 4-5 the player counts
# it is used in (0: all), 0x40 starts it switched off
RAIL_KIND_MASK = 0x000f
RAIL_PLAYERS_MASK = 0x0030
RAIL_OFF = 0x0040


def rail_nodes_extended(level_index):
    """Whether the level's rail nodes carry three angle words before their trigger word and
    end with a script terminator: the game reads them so from level 10 on (Downhill Jam,
    Skate Park, Warehouse), and as position then trigger word alone in levels 0 to 9."""
    return level_index >= 10 and level_index != 13

STRING_OPS = {OP_LOAD_RESOURCE, OP_LOAD_LEVEL, OP_START_RESTART, OP_OBJECTS_NAME, OP_TWO_PLAYER_RESTART}


class TrgFormatError(Exception):
    pass


class RawNode:
    """A node kept as it was read. Its fields are aligned to its place in the file, so it
    is written at an offset that matches its old one modulo 4 (`offset`, when known)."""
    def __init__(self, data, offset=None):
        self.data = bytes(data)
        self.offset = offset

    @property
    def type(self):
        return struct.unpack_from("<H", self.data, 0)[0]

    def build(self, offset):
        return self.data


class Trg:
    def __init__(self):
        self.version = TRG_VERSION
        self.nodes = []

    @classmethod
    def load(cls, path):
        with open(path, "rb") as f:
            return cls.from_bytes(f.read())

    @classmethod
    def from_bytes(cls, data):
        if data[:4] != TRG_MAGIC:
            raise TrgFormatError("Not a THPS2 TRG file")
        trg = cls()
        trg.version, count = struct.unpack_from("<II", data, 4)
        if trg.version != TRG_VERSION:
            raise TrgFormatError("Unsupported TRG version {}".format(trg.version))
        offsets = list(struct.unpack_from("<{}I".format(count), data, 12)) + [len(data)]
        if count and offsets[0] != 12 + 4 * count:
            raise TrgFormatError("The node table is not followed by the first node")
        for i in range(count):
            trg.nodes.append(RawNode(data[offsets[i]:offsets[i + 1]], offsets[i]))
        return trg

    def to_bytes(self):
        count = len(self.nodes)
        out = bytearray(TRG_MAGIC + struct.pack("<II", self.version, count))
        out += b"\0" * (4 * count)
        for i, node in enumerate(self.nodes):
            if len(out) & 1:
                out += b"\0"
            align = getattr(node, "offset", None)
            if align is not None:
                while (len(out) - align) & 3:
                    out += b"\0"
            struct.pack_into("<I", out, 12 + 4 * i, len(out))
            out += node.build(len(out))
        return bytes(out)

    def save(self, path):
        with open(path, "wb") as f:
            f.write(self.to_bytes())


#----------------------------------------------------------------------------------
#- Scripts
#----------------------------------------------------------------------------------
def _string(text):
    raw = text.encode("latin-1") + b"\0"
    return raw


def encode_script(commands, offset):
    """Script bytes for `commands`, a list of (opcode, operands), starting at file offset
    `offset` (even). Operands are ints (words), a str (a name) or a list of str (the
    restart names). Ends with the script terminator."""
    out = bytearray()
    for opcode, operands in commands:
        out += struct.pack("<H", opcode)
        if isinstance(operands, str):
            out += _string(operands)
        elif isinstance(operands, (list, tuple)) and operands and isinstance(operands[0], str):
            # each name padded to an even address, then an empty name of two bytes
            for name in operands:
                out += _string(name)
                if (offset + len(out)) & 1:
                    out += b"\0"
            out += b"\0\0"
        elif isinstance(operands, Aligned):
            while (offset + len(out)) & 3:
                out += b"\0"
            out += operands
        elif isinstance(operands, Boxes):
            out += operands.prefix
            for box in operands.boxes:
                while (offset + len(out)) & 3:
                    out += b"\0"
                out += box
            out += struct.pack("<H", 0xff)
        elif isinstance(operands, (bytes, bytearray)):
            out += operands
        else:
            for value in operands or ():
                out += struct.pack("<H", value & 0xffff)
        if (offset + len(out)) & 1:
            out += b"\0"
    out += struct.pack("<H", SCRIPT_END)
    return bytes(out)


#----------------------------------------------------------------------------------
#- Built nodes
#----------------------------------------------------------------------------------
def _links_and_position(node_type, links, position, offset):
    """type, link count, links, then the position aligned to 4 in the file."""
    out = bytearray(struct.pack("<HH", node_type, len(links)))
    for link in links:
        out += struct.pack("<H", link)
    while (offset + len(out)) & 3:
        out += b"\0"
    out += struct.pack("<3i", *[int(round(v)) for v in position])
    return out


class AutoexecNode:
    """Node 0: the start points, the texture library (a name, or a list of them, loaded in
    order) and the objects file."""
    type = NODE_AUTOEXEC

    def __init__(self, start, two_player_start, texture_library, objects=None, reverb=None, initial_state=1):
        self.start = start
        self.two_player_start = two_player_start
        self.texture_library = texture_library
        self.objects = objects
        self.reverb = reverb
        self.initial_state = initial_state

    def commands(self):
        commands = []
        if self.reverb is not None:
            commands.append((OP_REVERB, [self.reverb]))
        commands.append((OP_START_RESTART, self.start))
        commands.append((OP_TWO_PLAYER_RESTART, self.two_player_start))
        commands.append((OP_INITIAL_STATE, [self.initial_state]))
        libraries = self.texture_library
        for library in ([libraries] if isinstance(libraries, str) else libraries):
            commands.append((OP_LOAD_RESOURCE, library))
        if self.objects:
            commands.append((OP_LOAD_RESOURCE, self.objects))
            commands.append((OP_OBJECTS_NAME, self.objects))
        return commands

    def build(self, offset):
        return struct.pack("<H", NODE_AUTOEXEC) + encode_script(self.commands(), offset + 2)


class RestartNode:
    """A start point: where the skater starts, facing `angles` (x, y, z; 4096 is a full
    turn), and the script run there, which loads the level's geometry."""
    type = NODE_RESTART

    def __init__(self, name, position, angles=(0, 0, 0), level=None, names=None, fog=(10, 20000, 512),
                 reverb=None, a6=512, a9=1000, links=(), commands=None):
        self.name = name
        self.position = position
        self.angles = angles
        self.level = level
        self.names = names
        self.fog = fog
        self.reverb = reverb
        self.a6 = a6
        self.a9 = a9
        self.links = list(links)
        self.extra_commands = commands

    def commands(self):
        if self.extra_commands is not None:
            return self.extra_commands
        commands = []
        if self.names:
            commands.append((OP_RESTART_NAMES, list(self.names)))
        if self.fog:
            commands.append((OP_SET_FOG, list(self.fog)))
        if self.reverb is not None:
            commands.append((OP_REVERB, [self.reverb]))
        if self.a6 is not None:
            commands.append((OP_A6, [self.a6]))
        if self.a9 is not None:
            commands.append((OP_A9, [self.a9]))
        if self.level:
            commands.append((OP_LOAD_LEVEL, self.level))
        commands.append((OP_SEND_PULSE, None))
        return commands

    def build(self, offset):
        out = _links_and_position(NODE_RESTART, self.links, self.position, offset)
        out += struct.pack("<3H", *[a & 0xffff for a in self.angles])
        out += _string(self.name)
        if (offset + len(out)) & 1:
            out += b"\0"
        out += encode_script(self.commands(), offset + len(out))
        return bytes(out)


class RailNode:
    """A point of a rail: links to the next point (none at the rail's end). `extended`
    picks the layout of levels 10 and on (see rail_nodes_extended)."""
    def __init__(self, position, links=(), trigger=0, angles=(0, 0, 0), extended=True, start=False):
        self.type = NODE_RAIL_START if start else NODE_RAIL_POINT
        self.position = position
        self.links = list(links)
        self.trigger = trigger
        self.angles = angles
        self.extended = extended

    def build(self, offset):
        out = _links_and_position(self.type, self.links, self.position, offset)
        if self.extended:
            out += struct.pack("<3H", *[a & 0xffff for a in self.angles])
            out += struct.pack("<HH", self.trigger, SCRIPT_END)
        else:
            out += struct.pack("<H", self.trigger)
        return bytes(out)


class ScriptNode:
    """A node that is only a script (the autoexec, type 4): `commands` as encode_script takes
    them."""
    def __init__(self, node_type, commands):
        self.type = node_type
        self.commands = commands

    def build(self, offset):
        return struct.pack("<H", self.type) + encode_script(self.commands, offset + 2)


class TriggerNode:
    """A command point (type 6): the script a trigger zone runs when the skater touches it.
    `key` is the zone's model name checksum (the level PSX's name for the model with the
    trigger faces); `links` are the node indices its commands act on (KILLBRUCE, 0x98, puts
    the skater at the one restart it links to)."""
    type = NODE_COMMAND_POINT

    def __init__(self, key, commands, links=()):
        self.key = key
        self.commands = commands
        self.links = list(links)

    def build(self, offset):
        out = bytearray(struct.pack("<HH", self.type, len(self.links)))
        for link in self.links:
            out += struct.pack("<H", link)
        while (offset + len(out)) & 3:
            out += b"\0"
        out += struct.pack("<I", self.key)
        out += encode_script(self.commands, offset + len(out))
        return bytes(out)


def trigger_info(data, offset):
    """(links, key, script start) of a command point (type 6) at file offset `offset`."""
    links = node_links(data)
    at = ((offset + 4 + 2 * len(links) + 3) & ~3) - offset
    return links, struct.unpack_from("<I", data, at)[0], at + 4


def autoexec_script(data):
    """The commands of the level's (one-player) autoexec node, or None."""
    trg = Trg.from_bytes(data)
    offsets = struct.unpack_from("<{}I".format(len(trg.nodes)), data, 12)
    for node, offset in zip(trg.nodes, offsets):
        if node.type == NODE_AUTOEXEC:
            return script_commands(node.data, offset, 2)
    return None


class PointNode:
    """A bare point (type 3): no links, a position. The game only reads its position, so it
    stands in for a node that is gone without moving the nodes after it."""
    type = NODE_POINT

    def __init__(self, position=(0, 0, 0)):
        self.position = position

    def build(self, offset):
        return bytes(_links_and_position(NODE_POINT, [], self.position, offset))


class TerminatorNode:
    type = NODE_TERMINATOR

    def build(self, offset):
        return struct.pack("<H", NODE_TERMINATOR)


#----------------------------------------------------------------------------------
#- Reading the nodes this add-on knows
#----------------------------------------------------------------------------------
def node_links(data):
    count = struct.unpack_from("<H", data, 2)[0]
    return list(struct.unpack_from("<{}H".format(count), data, 4))


def any_node_links(data):
    """The links of a node of any type, where the game reads them (TRG_GetNodeLinks): after
    the type for most, after the object type for type 1, after a word for type 5. None for
    the types that have none (start-up scripts, extended records, the terminator)."""
    node_type = struct.unpack_from("<H", data, 0)[0]
    if node_type == 1:
        at = 6
    elif node_type == 5:
        at = 4
    elif node_type in (2, 3, 6, 1000, 1001) or 8 <= node_type <= 14:
        at = 2
    else:
        return None
    count = struct.unpack_from("<H", data, at)[0]
    return list(struct.unpack_from("<{}H".format(count), data, at + 2))


def node_position(data, offset):
    """(x, y, z) in game units of a restart or rail node at file offset `offset`."""
    count = struct.unpack_from("<H", data, 2)[0]
    at = ((offset + 4 + 2 * count + 3) & ~3) - offset
    return struct.unpack_from("<3i", data, at), at


def restart_info(data, offset):
    position, at = node_position(data, offset)
    angles = struct.unpack_from("<3H", data, at + 12)
    name = data[at + 18:].split(b"\0", 1)[0].decode("latin-1")
    return position, angles, name


def rail_info(data, offset):
    """(position, angles or None, trigger word) of a rail node at file offset `offset`."""
    position, at = node_position(data, offset)
    tail = data[at + 12:]
    if len(tail) >= 10:
        angles = struct.unpack_from("<3H", tail, 0)
        return position, angles, struct.unpack_from("<H", tail, 6)[0]
    trigger = struct.unpack_from("<H", tail, 0)[0] if len(tail) >= 2 else 0
    return position, None, trigger


#----------------------------------------------------------------------------------
#- The level's start points and rails
#----------------------------------------------------------------------------------
# Operand sizes of every script command, as the game skips them (THPSource2
# src/runtime/world_trig_commands.cpp, trg_skip_command_payload): a byte count, "s" a
# name, "a<n>" n bytes after aligning to 4, "names" the restart name list, "boxes" a list
# of boxes ended by 0xff (0x8d has 4 bytes before it)
_OPERANDS = {}
for _op in (0x03, 0x04, 0x05, 0x0a, 0x0b, 0x0c, 0x66, 0x67, 0x79, 0x7a, 0x81, 0x88, 0x89, 0x95, 0xad, 0xaf):
    _OPERANDS[_op] = 0
for _op in (0x0d, 0x69, 0x6a, 0x83, 0x84, 0x86, 0x8a, 0x93, 0x94, 0x99, 0x9a, 0x9b, 0x9c, 0xa0, 0xa3, 0xa4,
            0xa5, 0xa6, 0xa8, 0xa9, 0xaa, 0xac, 0xb1, 0xcb, 0xcc, 0xcd):
    _OPERANDS[_op] = 2
for _op in (0x82, 0x87, 0x8b, 0x8f, 0x90, 0x91, 0x92, 0xa7, 0xae, 0xc8, 0xca):
    _OPERANDS[_op] = 4
_OPERANDS[0x68] = 6
for _op in (0x73, 0x77, 0x7e, 0x7f, 0x80, 0x8c, 0x8e, 0xb0, 0xb2):
    _OPERANDS[_op] = "s"
_OPERANDS[0x02] = "names"
_OPERANDS[0x85] = "boxes"
_OPERANDS[0x8d] = "boxes"
_OPERANDS[0xab] = ("a", 0xa)
_OPERANDS[0xc9] = ("a", 6)
# The skip table leaves these out; their operands, as the interpreter reads them
_OPERANDS.update({0x96: 2, 0x97: 2, 0x98: 0, 0x9d: 2, 0x9e: "s", 0x9f: "s", 0xa1: 2, 0xa2: "s"})


class Aligned(bytes):
    """An operand that starts at the next multiple of 4 in the file."""


class Boxes:
    """The box list of commands 0x85 and 0x8d: a prefix (4 bytes for 0x8d), then boxes of
    24 bytes, each at a multiple of 4, ended by the word 0xff."""
    def __init__(self, prefix, boxes):
        self.prefix = bytes(prefix)
        self.boxes = [bytes(b) for b in boxes]

    def __eq__(self, other):
        return isinstance(other, Boxes) and (self.prefix, self.boxes) == (other.prefix, other.boxes)


def script_to_json(commands):
    """A script's commands as plain lists (to keep on a Blender object)."""
    out = []
    for opcode, operand in commands:
        if isinstance(operand, str):
            out.append([opcode, "s", operand])
        elif isinstance(operand, list):
            out.append([opcode, "names", list(operand)])
        elif isinstance(operand, Boxes):
            out.append([opcode, "boxes", operand.prefix.hex(), [b.hex() for b in operand.boxes]])
        elif isinstance(operand, Aligned):
            out.append([opcode, "aligned", bytes(operand).hex()])
        else:
            out.append([opcode, "bytes", bytes(operand or b"").hex()])
    return out


def script_from_json(items):
    commands = []
    for item in items:
        opcode, kind = int(item[0]), item[1]
        if kind == "s":
            commands.append((opcode, str(item[2])))
        elif kind == "names":
            commands.append((opcode, [str(n) for n in item[2]]))
        elif kind == "boxes":
            commands.append((opcode, Boxes(bytes.fromhex(item[2]), [bytes.fromhex(b) for b in item[3]])))
        elif kind == "aligned":
            commands.append((opcode, Aligned(bytes.fromhex(item[2]))))
        else:
            commands.append((opcode, bytes.fromhex(item[2])))
    return commands


def _skip_string(data, at, offset):
    at = data.index(b"\0", at) + 1
    return at + ((offset + at) & 1)


def script_commands(data, offset, start):
    """The commands of the script at `start` in node `data` (at file offset `offset`), as
    (opcode, operand bytes) with names decoded, up to the script's end. Raises
    TrgFormatError on an opcode the game does not know."""
    commands = []
    at = start
    while True:
        if at + 2 > len(data):
            raise TrgFormatError("A script runs past its node")
        opcode = struct.unpack_from("<H", data, at)[0]
        at += 2
        if opcode == SCRIPT_END:
            return commands
        kind = _OPERANDS.get(opcode)
        if kind is None:
            raise TrgFormatError("Unknown script command 0x{:x}".format(opcode))
        begin = at
        if kind == "s":
            end = _skip_string(data, at, offset)
            commands.append((opcode, data[begin:data.index(b"\0", begin)].decode("latin-1")))
            at = end
            continue
        if kind == "names":
            names = []
            while data[at] != 0:
                names.append(data[at:data.index(b"\0", at)].decode("latin-1"))
                at = _skip_string(data, at, offset)
            commands.append((opcode, names))
            at += 2
            continue
        if kind == "boxes":
            prefix = bytes(data[at:at + 4]) if opcode == 0x8d else b""
            box = at + len(prefix)
            boxes = []
            while struct.unpack_from("<H", data, box)[0] != 0xff:
                box = ((offset + box + 3) & ~3) - offset
                boxes.append(bytes(data[box:box + 0x18]))
                box += 0x18
            at = box + 2
            commands.append((opcode, Boxes(prefix, boxes)))
        elif isinstance(kind, tuple):
            start = ((offset + at + 3) & ~3) - offset
            at = start + kind[1]
            commands.append((opcode, Aligned(data[start:at])))
        else:
            at += kind
            commands.append((opcode, bytes(data[begin:at])))


def leading_commands(data, offset, start):
    """script_commands, or the commands up to one it cannot read."""
    try:
        return script_commands(data, offset, start)
    except (TrgFormatError, ValueError, IndexError, struct.error):
        return []


def start_names(data):
    """(one-player start, two-player start) as the level's autoexec node names them, else
    the names every level uses."""
    trg = Trg.from_bytes(data)
    offsets = struct.unpack_from("<{}I".format(len(trg.nodes)), data, 12)
    p1, p2 = "Re_Start_Skate", "Re_Start_2P"
    for node, offset in zip(trg.nodes, offsets):
        if node.type == NODE_AUTOEXEC:
            for opcode, operand in leading_commands(node.data, offset, 2):
                if opcode == OP_START_RESTART:
                    p1 = operand
                elif opcode == OP_TWO_PLAYER_RESTART:
                    p2 = operand
            break
    return p1, p2


def rail_chains(data):
    """The level's rails as (node indices, closed): each node goes on to its last link that
    is a rail node, as the game follows them. A chain that runs into a node another chain
    has already taken ends there, sharing that point."""
    trg = Trg.from_bytes(data)
    rails = {i for i, n in enumerate(trg.nodes) if n.type in (NODE_RAIL_POINT, NODE_RAIL_START)}
    following = {}
    for i in rails:
        links = [l for l in node_links(trg.nodes[i].data) if l in rails and l != 0]
        if links:
            following[i] = links[-1]
    has_previous = set(following.values())
    chains, taken = [], set()
    for first in sorted(rails):
        if first in has_previous:
            continue
        chain, i = [], first
        while i is not None and i not in taken:
            chain.append(i)
            taken.add(i)
            i = following.get(i)
        if i is not None:
            chain.append(i)         # the shared point where it joins another chain
        chains.append((chain, False))
    for first in sorted(rails - taken):
        if first in taken:
            continue
        chain, i = [], first
        while i not in taken:
            chain.append(i)
            taken.add(i)
            i = following.get(i)
        chains.append((chain, i == first))
    return chains


def restart_script_start(data, offset):
    """Where a restart node's script starts: after its name, at an even address."""
    _position, at = node_position(data, offset)
    at = data.index(b"\0", at + 18) + 1
    return at + ((offset + at) & 1)


def restart_script(data, offset):
    """A restart node's script commands (see script_commands)."""
    return script_commands(data, offset, restart_script_start(data, offset))
