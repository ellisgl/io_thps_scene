#############################################
# THPS2 .PSX FILES (READ AND WRITE)
#############################################
# A faithful reader and writer for THPS2's PSX container (version 4, the PC game's):
# objects placing models, the models (vertices, face normals, faces), tagged chunks
# (the block map), the model and texture name tables, palettes and textures. Fields
# whose meaning is unknown are kept as they are, so a file read and written again is
# byte for byte the same. The layout follows THPSource2 (src/assets/psx_asset.cpp).
# Nothing in here uses bpy.

import struct

PSX_VERSION = 4
PSX_MARKER = 2
TAG_END = 0xffffffff
TAG_BLOCKMAP = 0x0a

# Face flags (the face's first word)
FACE_UV = 0x01              # four texture coordinates follow
FACE_TEXTURED = 0x02        # a texture index follows (in a model without flag 1)
FACE_TRIANGLE = 0x10
FACE_EXTRA8 = 0x08          # eight more bytes follow
FACE_EXTRA4 = 0x20          # four more bytes follow (in a model without flag 1)
FACE_GOURAUD = 0x800
FACE_INVISIBLE = 0x80

MODEL_NO_TEXTURES = 0x01    # model flag: faces carry no texture index


class PsxFormatError(Exception):
    pass


class PsxObject:
    """An instance of a model, placed in the level."""
    FORMAT = "<I3iIHHhhII"
    SIZE = 36

    def __init__(self, model_index=0, position=(0, 0, 0), flags=0, unknown_1=0, unknown_2=0,
                 unknown_x=0, unknown_y=0, unknown_3=0, unknown_rgbx=0):
        self.flags = flags
        self.position = tuple(position)     # game units * 4096 (fixed point)
        self.unknown_1 = unknown_1
        self.unknown_2 = unknown_2
        self.model_index = model_index
        self.unknown_x = unknown_x
        self.unknown_y = unknown_y
        self.unknown_3 = unknown_3
        self.unknown_rgbx = unknown_rgbx

    @classmethod
    def unpack(cls, data, offset):
        v = struct.unpack_from(cls.FORMAT, data, offset)
        return cls(model_index=v[6], position=v[1:4], flags=v[0], unknown_1=v[4], unknown_2=v[5],
                   unknown_x=v[7], unknown_y=v[8], unknown_3=v[9], unknown_rgbx=v[10])

    def pack(self):
        return struct.pack(self.FORMAT, self.flags, *self.position, self.unknown_1, self.unknown_2,
                           self.model_index, self.unknown_x, self.unknown_y, self.unknown_3, self.unknown_rgbx)


class PsxFace:
    __slots__ = ("flags", "vertices", "shade", "normal_index", "surface_flags", "texture_index",
                 "uv", "extra8", "extra4", "tail")

    def __init__(self, flags=0, vertices=(0, 0, 0, 0), shade=(0, 0, 0, 0), normal_index=0,
                 surface_flags=0, texture_index=None, uv=None, extra8=None, extra4=None, tail=b""):
        self.flags = flags
        self.vertices = tuple(vertices)     # 4 vertex indices (a triangle repeats one)
        self.shade = tuple(shade)           # 4 bytes: RGB(+code), or palette indices with Gouraud
        self.normal_index = normal_index
        self.surface_flags = surface_flags  # collision: vert, wallride, ...
        self.texture_index = texture_index  # into the texture name table
        self.uv = uv                        # (u0, v0, u1, v1, u2, v2, u3, v3) in texels
        self.extra8 = extra8
        self.extra4 = extra4
        self.tail = tail                    # bytes left in the face's declared length

    def pack(self, model_flags):
        out = bytearray(struct.pack("<HH", self.flags, 0))
        out += bytes(self.vertices) + bytes(self.shade)
        out += struct.pack("<HH", self.normal_index, self.surface_flags)
        if not model_flags & MODEL_NO_TEXTURES and self.flags & FACE_TEXTURED:
            out += struct.pack("<I", self.texture_index or 0)
        if self.flags & FACE_UV:
            out += bytes(self.uv) if self.uv else b"\0" * 8
        if self.flags & FACE_EXTRA8:
            out += self.extra8 if self.extra8 is not None else b"\0" * 8
        if not model_flags & MODEL_NO_TEXTURES and self.flags & FACE_EXTRA4:
            out += self.extra4 if self.extra4 is not None else b"\0" * 4
        out += self.tail
        struct.pack_into("<H", out, 2, len(out))
        return bytes(out)


class PsxModel:
    def __init__(self):
        self.flags = 0
        self.unknown_1 = 0
        self.bounds = (0, 0, 0, 0, 0, 0)    # xmax, xmin, ymax, ymin, zmax, zmin
        self.unknown_2 = 0
        self.vertices = []                  # (x, y, z, w) game units
        self.normals = []                   # (x, y, z, w), 4096 = 1.0
        self.faces = []
        self.tail = b""                     # bytes after the last face

    def pack(self):
        out = bytearray(struct.pack("<HHHH", self.flags, len(self.vertices), len(self.normals), len(self.faces)))
        out += struct.pack("<I6hI", self.unknown_1, *self.bounds, self.unknown_2)
        for v in self.vertices:
            out += struct.pack("<4h", *v)
        for n in self.normals:
            out += struct.pack("<4h", *n)
        for face in self.faces:
            out += face.pack(self.flags)
        out += self.tail
        return bytes(out)

    def compute_bounds(self):
        if not self.vertices:
            self.bounds = (0, 0, 0, 0, 0, 0)
            return
        xs = [v[0] for v in self.vertices]
        ys = [v[1] for v in self.vertices]
        zs = [v[2] for v in self.vertices]
        self.bounds = (max(xs), min(xs), max(ys), min(ys), max(zs), min(zs))


class PsxTexture:
    def __init__(self, flags=0, color_count=65536, palette_name=0, name_index=0, width=0, height=0, data=b""):
        self.flags = flags
        self.color_count = color_count      # 16, 256 (with a palette) or 65536 (15-bit colour)
        self.palette_name = palette_name
        self.name_index = name_index        # into the texture name table
        self.width = width
        self.height = height
        self.data = data                    # the texels, and whatever padding follows them

    def pack(self):
        return struct.pack("<IIIIHH", self.flags, self.color_count, self.palette_name, self.name_index,
                           self.width, self.height) + self.data


class Psx:
    def __init__(self):
        self.version = PSX_VERSION
        self.marker = PSX_MARKER
        self.objects = []
        self.models = []
        self.tags = []                      # (type, payload bytes), before the terminator
        self.model_names = []               # a checksum per model
        self.texture_names = []             # checksums, indexed by face texture indices
        self.palettes4 = []                 # (name, 16 colours)
        self.palettes8 = []                 # (name, 256 colours)
        self.textures = []
        self.has_terminator = True          # the tag list is terminated (an empty file has none)
        self.has_tables = True              # the name tables after the tags are present
        self.gaps = {}                      # unexplained bytes between sections, by place
        self.trailing = b""

    # Reading --------------------------------------------------------------------
    @classmethod
    def load(cls, path):
        with open(path, "rb") as f:
            return cls.from_bytes(f.read())

    @classmethod
    def from_bytes(cls, data):
        psx = cls()
        if len(data) < 12:
            raise PsxFormatError("PSX file is shorter than its header")
        psx.version, psx.marker, tag_offset, object_count = struct.unpack_from("<HHII", data, 0)
        if psx.version != PSX_VERSION or psx.marker != PSX_MARKER:
            raise PsxFormatError("Unsupported PSX version {} (only the PC game's version 4 is)".format(psx.version))
        cursor = 12
        for _ in range(object_count):
            psx.objects.append(PsxObject.unpack(data, cursor))
            cursor += PsxObject.SIZE
        model_count = struct.unpack_from("<I", data, cursor)[0]
        cursor += 4
        offsets = list(struct.unpack_from("<{}I".format(model_count), data, cursor))
        cursor += 4 * model_count
        ends = offsets[1:] + [tag_offset]
        if offsets and offsets[0] != cursor:
            psx.gaps["models"] = data[cursor:offsets[0]]
        for start, end in zip(offsets, ends):
            psx.models.append(_read_model(data, start, end))
        if not offsets and tag_offset != cursor:
            psx.gaps["models"] = data[cursor:tag_offset]

        cursor = tag_offset
        if cursor >= len(data):
            psx.has_terminator = psx.has_tables = False
            return psx
        while True:
            tag_type = struct.unpack_from("<I", data, cursor)[0]
            cursor += 4
            if tag_type == TAG_END:
                break
            size = struct.unpack_from("<I", data, cursor)[0]
            cursor += 4
            psx.tags.append((tag_type, bytes(data[cursor:cursor + size])))
            cursor += size

        if cursor >= len(data):
            psx.has_tables = False
            return psx
        psx.model_names = list(struct.unpack_from("<{}I".format(model_count), data, cursor))
        cursor += 4 * model_count
        count = struct.unpack_from("<I", data, cursor)[0]
        psx.texture_names = list(struct.unpack_from("<{}I".format(count), data, cursor + 4))
        cursor += 4 + 4 * count
        for palettes, colours in ((psx.palettes4, 16), (psx.palettes8, 256)):
            count = struct.unpack_from("<I", data, cursor)[0]
            cursor += 4
            for _ in range(count):
                name = struct.unpack_from("<I", data, cursor)[0]
                palettes.append((name, list(struct.unpack_from("<{}H".format(colours), data, cursor + 4))))
                cursor += 4 + 2 * colours
        count = struct.unpack_from("<I", data, cursor)[0]
        cursor += 4
        tex_offsets = list(struct.unpack_from("<{}I".format(count), data, cursor))
        cursor += 4 * count
        if tex_offsets and tex_offsets[0] != cursor:
            psx.gaps["textures"] = data[cursor:tex_offsets[0]]
        tex_ends = tex_offsets[1:] + [len(data)]
        for start, end in zip(tex_offsets, tex_ends):
            v = struct.unpack_from("<IIIIHH", data, start)
            psx.textures.append(PsxTexture(*v, data=bytes(data[start + 20:end])))
        if not tex_offsets:
            psx.trailing = bytes(data[cursor:])
        return psx

    # Writing --------------------------------------------------------------------
    def to_bytes(self):
        out = bytearray(struct.pack("<HHII", self.version, self.marker, 0, len(self.objects)))
        for obj in self.objects:
            out += obj.pack()
        out += struct.pack("<I", len(self.models))
        table = len(out)
        out += b"\0" * (4 * len(self.models))
        out += self.gaps.get("models", b"")
        for i, model in enumerate(self.models):
            struct.pack_into("<I", out, table + 4 * i, len(out))
            out += model.pack()
        struct.pack_into("<I", out, 4, len(out))
        for tag_type, payload in self.tags:
            out += struct.pack("<II", tag_type, len(payload)) + payload
        if self.has_terminator:
            out += struct.pack("<I", TAG_END)
        if not self.has_tables:
            return bytes(out)
        names = list(self.model_names) + [0] * (len(self.models) - len(self.model_names))
        out += struct.pack("<{}I".format(len(self.models)), *names[:len(self.models)])
        out += struct.pack("<I", len(self.texture_names))
        out += struct.pack("<{}I".format(len(self.texture_names)), *self.texture_names)
        for palettes, colours in ((self.palettes4, 16), (self.palettes8, 256)):
            out += struct.pack("<I", len(palettes))
            for name, values in palettes:
                out += struct.pack("<I{}H".format(colours), name, *values)
        out += struct.pack("<I", len(self.textures))
        table = len(out)
        out += b"\0" * (4 * len(self.textures))
        out += self.gaps.get("textures", b"")
        for i, texture in enumerate(self.textures):
            struct.pack_into("<I", out, table + 4 * i, len(out))
            out += texture.pack()
        out += self.trailing
        return bytes(out)

    def save(self, path):
        with open(path, "wb") as f:
            f.write(self.to_bytes())


def _read_model(data, start, end):
    model = PsxModel()
    model.flags, nv, nn, nf = struct.unpack_from("<HHHH", data, start)
    v = struct.unpack_from("<I6hI", data, start + 8)
    model.unknown_1, model.bounds, model.unknown_2 = v[0], v[1:7], v[7]
    cursor = start + 28
    for _ in range(nv):
        model.vertices.append(struct.unpack_from("<4h", data, cursor))
        cursor += 8
    for _ in range(nn):
        model.normals.append(struct.unpack_from("<4h", data, cursor))
        cursor += 8
    for _ in range(nf):
        face_start = cursor
        flags, length = struct.unpack_from("<HH", data, cursor)
        face = PsxFace(flags)
        face.vertices = tuple(data[cursor + 4:cursor + 8])
        face.shade = tuple(data[cursor + 8:cursor + 12])
        face.normal_index, face.surface_flags = struct.unpack_from("<HH", data, cursor + 12)
        cursor += 16
        if not model.flags & MODEL_NO_TEXTURES and flags & FACE_TEXTURED:
            face.texture_index = struct.unpack_from("<I", data, cursor)[0]
            cursor += 4
        if flags & FACE_UV:
            face.uv = tuple(data[cursor:cursor + 8])
            cursor += 8
        if flags & FACE_EXTRA8:
            face.extra8 = bytes(data[cursor:cursor + 8])
            cursor += 8
        if not model.flags & MODEL_NO_TEXTURES and flags & FACE_EXTRA4:
            face.extra4 = bytes(data[cursor:cursor + 4])
            cursor += 4
        face_end = face_start + length
        if cursor > face_end:
            raise PsxFormatError("A face at 0x{:x} is longer than its declared length".format(face_start))
        face.tail = bytes(data[cursor:face_end])
        cursor = face_end
        model.faces.append(face)
    if cursor > end:
        raise PsxFormatError("A model at 0x{:x} runs past its end".format(start))
    model.tail = bytes(data[cursor:end])
    return model

