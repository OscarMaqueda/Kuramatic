"""Minimal, dependency-light NBT reader/writer (Java Edition, big endian).

* Compounds become dicts, lists become lists, strings become str.
* Byte/Int/Long arrays become numpy arrays (int8 / int32 / int64), which keeps the
  huge `BlockStates` / `BlockData` arrays of schematics cheap to hold and decode.
* Vanilla structure files store one compound per block. Reading 300k of them as dicts
  costs ~150 MB, so `read()` can decode that list straight into numpy arrays
  (`BlockList`), skipping the per-block NBT (chest contents, sign text...).
"""
from __future__ import annotations

import gzip
import io
import struct
import zlib
from dataclasses import dataclass

import numpy as np

END, BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, BYTE_ARRAY, STRING, LIST, COMPOUND, INT_ARRAY, LONG_ARRAY = range(13)
_FIXED = {BYTE: 1, SHORT: 2, INT: 4, LONG: 8, FLOAT: 4, DOUBLE: 8}
_FMT = {BYTE: '>b', SHORT: '>h', INT: '>i', LONG: '>q', FLOAT: '>f', DOUBLE: '>d'}


class NBTError(ValueError):
    pass


@dataclass
class BlockList:
    """The `blocks` list of a structure file, decoded column-wise."""
    pos: np.ndarray        # (n, 3) int32
    state: np.ndarray      # (n,) int32
    with_nbt: int          # how many blocks carry block-entity data


# Biggest uncompressed NBT accepted. Schematics compress very well, but a few hundred KB of zeros
# can claim many GB ("zip bomb"): reading stops here instead of filling the memory.
MAX_UNCOMPRESSED = 512 * 1024 * 1024


def _inflate(data: bytes, wbits: int) -> bytes:
    d = zlib.decompressobj(wbits)
    out = d.decompress(data, MAX_UNCOMPRESSED + 1)
    if len(out) > MAX_UNCOMPRESSED or d.unconsumed_tail:
        raise NBTError('too big once uncompressed')
    return out


def decompress(data: bytes) -> bytes:
    if data[:2] == b'\x1f\x8b':
        try:
            return _inflate(data, 16 + zlib.MAX_WBITS)          # gzip
        except zlib.error as e:
            raise NBTError('corrupt gzip data') from e
    if data[:1] == b'\x78':                     # zlib (rare, but some tools write it)
        try:
            return _inflate(data, zlib.MAX_WBITS)
        except zlib.error:
            pass
    return data


class _Reader:
    def __init__(self, data: bytes, fast_blocks: bool):
        self.b = memoryview(data)
        self.p = 0
        self.fast_blocks = fast_blocks

    def _unpack(self, fmt: str, size: int):
        v = struct.unpack_from(fmt, self.b, self.p)[0]
        self.p += size
        return v

    def string(self) -> str:
        n = self._unpack('>H', 2)
        s = bytes(self.b[self.p:self.p + n]).decode('utf-8', 'replace')
        self.p += n
        return s

    def array(self, dtype: str, item: int) -> np.ndarray:
        n = self._unpack('>i', 4)
        if n < 0 or self.p + n * item > len(self.b):
            raise NBTError('corrupt array length')
        a = np.frombuffer(self.b, dtype=dtype, count=n, offset=self.p).astype(dtype.lstrip('>'))
        self.p += n * item
        return a

    def payload(self, tag: int, depth: int = 0):
        if depth > 512:
            raise NBTError('NBT nested too deeply')
        if tag in _FIXED:
            return self._unpack(_FMT[tag], _FIXED[tag])
        if tag == STRING:
            return self.string()
        if tag == BYTE_ARRAY:
            return self.array('>i1', 1)
        if tag == INT_ARRAY:
            return self.array('>i4', 4)
        if tag == LONG_ARRAY:
            return self.array('>i8', 8)
        if tag == LIST:
            sub = self.b[self.p]
            self.p += 1
            n = self._unpack('>i', 4)
            # every entry takes at least one byte: a length the data cannot hold is a lie
            if n < 0 or self.p + n * _FIXED.get(sub, 1) > len(self.b):
                raise NBTError('corrupt list length')
            if sub in _FIXED and n:                       # lists of numbers: read at once
                size = _FIXED[sub]
                vals = np.frombuffer(self.b, dtype=_FMT[sub], count=n, offset=self.p).tolist()
                self.p += size * n
                return vals
            return [self.payload(sub, depth + 1) for _ in range(n)]
        if tag == COMPOUND:
            out = {}
            while True:
                t = self.b[self.p]
                self.p += 1
                if t == END:
                    return out
                key = self.string()
                if self.fast_blocks and depth == 0 and key == 'blocks' and t == LIST:
                    out[key] = self.block_list()
                else:
                    out[key] = self.payload(t, depth + 1)
        raise NBTError(f'unknown NBT tag {tag}')

    def _ahead(self, n: int, size: int = 1) -> None:
        """Move forward over n items of `size` bytes, refusing lengths the data cannot hold."""
        if n < 0 or self.p + n * size > len(self.b):
            raise NBTError('corrupt length')
        self.p += n * size

    def skip(self, tag: int, depth: int = 0):
        if depth > 512:
            raise NBTError('NBT nested too deeply')
        if tag in _FIXED:
            self.p += _FIXED[tag]
        elif tag == STRING:
            self.p += 2 + struct.unpack_from('>H', self.b, self.p)[0]
        elif tag in (BYTE_ARRAY, INT_ARRAY, LONG_ARRAY):
            n = struct.unpack_from('>i', self.b, self.p)[0]
            self.p += 4
            self._ahead(n, {BYTE_ARRAY: 1, INT_ARRAY: 4, LONG_ARRAY: 8}[tag])
        elif tag == LIST:
            sub = self.b[self.p]
            n = struct.unpack_from('>i', self.b, self.p + 1)[0]
            self.p += 5
            if sub in _FIXED:
                self._ahead(n, _FIXED[sub])
            else:
                if n < 0 or self.p + n > len(self.b):
                    raise NBTError('corrupt list length')
                for _ in range(n):
                    self.skip(sub, depth + 1)
        elif tag == COMPOUND:
            while True:
                t = self.b[self.p]
                self.p += 1
                if t == END:
                    return
                self.p += 2 + struct.unpack_from('>H', self.b, self.p)[0]
                self.skip(t, depth + 1)
        else:
            raise NBTError(f'unknown NBT tag {tag}')

    def block_list(self) -> BlockList:
        sub = self.b[self.p]
        n = struct.unpack_from('>i', self.b, self.p + 1)[0]
        self.p += 5
        if n < 0 or self.p + n > len(self.b):             # each block takes at least one byte
            raise NBTError('corrupt list length')
        pos = np.zeros((n, 3), dtype=np.int32)
        state = np.zeros(n, dtype=np.int32)
        with_nbt = 0
        if sub != COMPOUND:
            for _ in range(n):
                self.skip(sub)
            return BlockList(pos[:0], state[:0], 0)
        b, unpack = self.b, struct.unpack_from
        for i in range(n):
            while True:
                t = b[self.p]
                self.p += 1
                if t == END:
                    break
                klen = unpack('>H', b, self.p)[0]
                key = bytes(b[self.p + 2:self.p + 2 + klen])
                self.p += 2 + klen
                if key == b'pos' and t == LIST and b[self.p] == INT:
                    pos[i] = unpack('>3i', b, self.p + 5)
                    count = unpack('>i', b, self.p + 1)[0]
                    self.p += 5
                    self._ahead(count, 4)
                elif key == b'state' and t == INT:
                    state[i] = unpack('>i', b, self.p)[0]
                    self.p += 4
                else:
                    if key == b'nbt':
                        with_nbt += 1
                    self.skip(t)
        return BlockList(pos, state, with_nbt)


def read(data: bytes, fast_blocks: bool = True) -> tuple[str, dict]:
    """Parse (possibly gzipped) NBT bytes. Returns (root name, root compound)."""
    data = decompress(data)
    if not data or data[0] != COMPOUND:
        raise NBTError('not an NBT file')
    r = _Reader(data, fast_blocks)
    r.p = 1
    try:
        name = r.string()
        return name, r.payload(COMPOUND)
    except (struct.error, IndexError) as e:
        raise NBTError(f'truncated or corrupt NBT ({e})') from e


# ---------------------------------------------------------------------------- writer
# Used by the tests to build sample schematics; values are written with explicit types.

class Tag:
    __slots__ = ('tag', 'value')

    def __init__(self, tag: int, value):
        self.tag, self.value = tag, value


def Byte(v): return Tag(BYTE, v)          # noqa: E302,E704 - tiny constructors
def Short(v): return Tag(SHORT, v)        # noqa: E302,E704
def Int(v): return Tag(INT, v)            # noqa: E302,E704
def Long(v): return Tag(LONG, v)          # noqa: E302,E704
def Float(v): return Tag(FLOAT, v)        # noqa: E302,E704
def Double(v): return Tag(DOUBLE, v)      # noqa: E302,E704
def ByteArray(v): return Tag(BYTE_ARRAY, v)  # noqa: E302,E704
def IntArray(v): return Tag(INT_ARRAY, v)    # noqa: E302,E704
def LongArray(v): return Tag(LONG_ARRAY, v)  # noqa: E302,E704
def List(sub, items): return Tag(LIST, (sub, items))  # noqa: E302,E704


def _tag_of(v) -> int:
    if isinstance(v, Tag):
        return v.tag
    if isinstance(v, bool):
        return BYTE
    if isinstance(v, int):
        return INT
    if isinstance(v, float):
        return DOUBLE
    if isinstance(v, str):
        return STRING
    if isinstance(v, dict):
        return COMPOUND
    if isinstance(v, (list, tuple)):
        return LIST
    if isinstance(v, np.ndarray):                    # what read() returns for arrays
        return {1: BYTE_ARRAY, 4: INT_ARRAY, 8: LONG_ARRAY}[v.dtype.itemsize]
    raise TypeError(f'cannot write {type(v)} as NBT')


def _write(out: io.BytesIO, tag: int, v):
    if isinstance(v, Tag):
        v = v.value
    if tag in _FMT:
        out.write(struct.pack(_FMT[tag], v))
    elif tag == STRING:
        b = v.encode('utf-8')
        out.write(struct.pack('>H', len(b)) + b)
    elif tag in (BYTE_ARRAY, INT_ARRAY, LONG_ARRAY):
        dt = {BYTE_ARRAY: '>i1', INT_ARRAY: '>i4', LONG_ARRAY: '>i8'}[tag]
        a = np.asarray(v).astype(dt)
        out.write(struct.pack('>i', len(a)) + a.tobytes())
    elif tag == LIST:
        if isinstance(v, tuple) and len(v) == 2 and isinstance(v[0], int):
            sub, items = v
        else:
            items = list(v)
            sub = _tag_of(items[0]) if items else END
        out.write(struct.pack('>bi', sub, len(items)))
        for it in items:
            _write(out, sub, it)
    elif tag == COMPOUND:
        for k, x in v.items():
            t = _tag_of(x)
            out.write(bytes([t]))
            _write(out, STRING, k)
            _write(out, t, x)
        out.write(b'\x00')


def write(root: dict, name: str = '', compress: bool = True) -> bytes:
    out = io.BytesIO()
    out.write(bytes([COMPOUND]))
    _write(out, STRING, name)
    _write(out, COMPOUND, root)
    data = out.getvalue()
    return gzip.compress(data, mtime=0) if compress else data
