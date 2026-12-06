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

NODE_AUTOEXEC = 4
NODE_RESTART = 8
NODE_RAIL_POINT = 10
NODE_RAIL_START = 11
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
OP_REVERB = 0x9d                    # one word
OP_A6 = 0xa6                        # one word (every level sets it after the fog)
OP_A9 = 0xa9                        # one word
OP_TWO_PLAYER_RESTART = 0xb2        # name of the two-player start

# Rail trigger word: the low 4 bits are the rail's kind, 0x40 starts it switched off
RAIL_TRIGGER_DEFAULT = 0x0c00

STRING_OPS = {OP_LOAD_RESOURCE, OP_LOAD_LEVEL, OP_START_RESTART, OP_OBJECTS_NAME, OP_TWO_PLAYER_RESTART}


class TrgFormatError(Exception):
    pass


class RawNode:
    """A node kept as it was read. It only fits where it was (its fields are aligned to
    its place in the file), so a file with raw nodes is written with them unmoved."""
    def __init__(self, data):
        self.data = bytes(data)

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
            trg.nodes.append(RawNode(data[offsets[i]:offsets[i + 1]]))
        return trg

    def to_bytes(self):
        count = len(self.nodes)
        out = bytearray(TRG_MAGIC + struct.pack("<II", self.version, count))
        out += b"\0" * (4 * count)
        for i, node in enumerate(self.nodes):
            if len(out) & 1:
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
    raw = text.encode("ascii") + b"\0"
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
            for name in operands:
                out += _string(name)
            out += b"\0"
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
    """Node 0: the start points, the texture library and the objects file."""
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
        commands.append((OP_LOAD_RESOURCE, self.texture_library))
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
    """A point of a rail: links to the next point (none at the rail's end)."""
    def __init__(self, position, links=(), trigger=RAIL_TRIGGER_DEFAULT, start=False, words=(0, 0, 0)):
        self.type = NODE_RAIL_START if start else NODE_RAIL_POINT
        self.position = position
        self.links = list(links)
        self.trigger = trigger
        self.words = words

    def build(self, offset):
        out = _links_and_position(self.type, self.links, self.position, offset)
        out += struct.pack("<4H", self.trigger, *self.words)
        out += struct.pack("<H", SCRIPT_END)
        return bytes(out)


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


def node_position(data, offset):
    """(x, y, z) in game units of a restart or rail node at file offset `offset`."""
    count = struct.unpack_from("<H", data, 2)[0]
    at = ((offset + 4 + 2 * count + 3) & ~3) - offset
    return struct.unpack_from("<3i", data, at), at


def restart_info(data, offset):
    position, at = node_position(data, offset)
    angles = struct.unpack_from("<3H", data, at + 12)
    name = data[at + 18:].split(b"\0", 1)[0].decode("ascii", "replace")
    return position, angles, name
