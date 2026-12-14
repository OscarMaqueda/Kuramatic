"""A tiny, read-only JVM bytecode interpreter driven by `javap -c -p -v` output.

It is only meant for the maintainer tools in this folder: Minecraft (26.1+) ships
unobfuscated, and its DataFixer classes describe every block rename with plain,
straight-line code such as

    sipush 608
    ldc "minecraft:poppy"            -> create(String)
    ldc "minecraft:red_flower"
    ldc "type" / ldc "poppy"         -> Map.of(...) -> create(String, Map)
    invokestatic register(int, Dynamic, Dynamic...)

Instead of hand-copying those tables we "run" that code: constants, locals, arrays
and a handful of well-known calls are emulated; everything else becomes an opaque
value. Branching code is not supported (and not needed).
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field

INSN = re.compile(r'^\s+(\d+): (\w+)\s*(.*?)\s*$')
METHOD = re.compile(r'^  (?:[\w.$<>\[\], ?]+ )?([\w$<>]+)\((.*)\);$')
STATIC_INIT = re.compile(r'^  static \{\};$')
BOOTSTRAP = re.compile(r'^\s+(\d+): #\d+ REF_invokeStatic java/lang/invoke/LambdaMetafactory')
LAMBDA_TARGET = re.compile(r'REF_invoke\w+ ([\w/$]+)\.([\w$]+):')


@dataclass
class Opaque:
    what: str


@dataclass
class Lambda:
    owner: str
    method: str


@dataclass
class Builder:
    items: dict = field(default_factory=dict)


@dataclass
class Schema:
    version: int
    sub: int = 0


@dataclass
class Renamer:
    mapping: dict


def descriptor_args(desc: str) -> int:
    """Number of arguments in a method descriptor such as (ILjava/lang/String;[I)V."""
    inner = desc[desc.index('(') + 1:desc.index(')')]
    n = i = 0
    while i < len(inner):
        c = inner[i]
        if c == '[':
            i += 1
            continue
        if c == 'L':
            i = inner.index(';', i)
        n += 1
        i += 1
    return n


def returns_value(desc: str) -> bool:
    return not desc.endswith(')V')


class ClassFile:
    """Methods (as instruction lists) and lambda bootstrap targets of one class."""

    def __init__(self, path: str):
        out = subprocess.run(['javap', '-c', '-p', '-v', path], check=True,
                             capture_output=True, text=True).stdout
        self.name = path.rsplit('/', 1)[-1].removesuffix('.class')
        self.methods: dict[str, list[tuple[str, str]]] = {}
        self.bootstrap: dict[int, Lambda] = {}
        current = None
        in_bootstrap = None
        for line in out.splitlines():
            if line.startswith('BootstrapMethods:'):
                current = None
                in_bootstrap = -1
                continue
            if in_bootstrap is not None:
                m = BOOTSTRAP.match(line)
                if m:
                    in_bootstrap = int(m.group(1))
                    continue
                m = LAMBDA_TARGET.search(line)
                if m and in_bootstrap >= 0 and in_bootstrap not in self.bootstrap:
                    self.bootstrap[in_bootstrap] = Lambda(m.group(1), m.group(2))
                continue
            if STATIC_INIT.match(line):
                current = '<clinit>'
                self.methods[current] = []
                continue
            m = METHOD.match(line)
            if m:
                current = m.group(1)
                # Overloads are rare in the classes we read; keep the first.
                if current in self.methods:
                    current = f'{current}#{len(self.methods)}'
                self.methods[current] = []
                continue
            if current:
                m = INSN.match(line)
                if m:
                    self.methods[current].append((m.group(2), m.group(3)))


def comment(operands: str) -> str:
    return operands.split('//', 1)[1].strip() if '//' in operands else ''


def constant(operands: str):
    c = comment(operands)
    if c.startswith('String '):
        return c[len('String '):]
    for kind in ('int ', 'long '):
        if c.startswith(kind):
            return int(c[len(kind):].rstrip('l'))
    if c.startswith(('float ', 'double ')):
        return float(c.split(' ', 1)[1].rstrip('fd'))
    return Opaque(c)


class Machine:
    """Runs straight-line static methods and lets hooks observe calls."""

    def __init__(self, statics: dict | None = None):
        self.statics: dict[str, object] = statics if statics is not None else {}
        self.hooks = {}      # 'Owner.method' or 'method' -> callable(args) -> value

    def call(self, owner: str, method: str, args: list):
        for key in (f'{owner}.{method}', method):
            if key in self.hooks:
                return self.hooks[key](args)
        if method == 'of' and owner in ('java/util/Map', 'com/google/common/collect/ImmutableMap'):
            return {args[i]: args[i + 1] for i in range(0, len(args), 2)}
        if owner == 'com/google/common/collect/ImmutableMap' and method == 'builder':
            return Builder()
        if owner == 'com/google/common/collect/ImmutableMap$Builder':
            b = args[0]
            if method == 'put' and isinstance(b, Builder):
                b.items[args[1]] = args[2]
                return b
            if method in ('build', 'buildOrThrow', 'buildKeepingLast') and isinstance(b, Builder):
                return dict(b.items)
        return Opaque(f'{owner}.{method}')

    @staticmethod
    def _slot(op: str, operands: str) -> int:
        """Local variable index of aload_1 / aload 31 / aload_w 300."""
        suffix = op.rsplit('_', 1)[-1]
        return int(suffix) if suffix.isdigit() else int(operands.split()[0])

    def run(self, cls: ClassFile, method: str, this_class: str):
        stack: list = []
        local: dict[int, object] = {}
        for op, operands in cls.methods[method]:
            c = comment(operands)
            if op.startswith('iconst_'):
                stack.append(-1 if op == 'iconst_m1' else int(op[7:]))
            elif op in ('bipush', 'sipush'):
                stack.append(int(operands.split()[0]))
            elif op in ('ldc', 'ldc_w', 'ldc2_w'):
                stack.append(constant(operands))
            elif op == 'aconst_null':
                stack.append(None)
            elif op.startswith(('aload', 'iload', 'lload')):
                stack.append(local.get(self._slot(op, operands), Opaque('local')))
            elif op.startswith(('astore', 'istore', 'lstore')):
                local[self._slot(op, operands)] = stack.pop()
            elif op == 'dup':
                stack.append(stack[-1])
            elif op == 'pop':
                stack.pop()
            elif op == 'anewarray' or op == 'newarray':
                stack.append([None] * stack.pop())
            elif op == 'aastore':
                value, index, array = stack.pop(), stack.pop(), stack.pop()
                if isinstance(array, list):
                    array[index] = value
            elif op == 'new':
                stack.append(Opaque(c.removeprefix('class ')))
            elif op in ('checkcast', 'nop'):
                pass
            elif op == 'getstatic':
                ref = c.removeprefix('Field ').split(':')[0]
                key = ref if '.' in ref else f'{this_class}.{ref}'
                stack.append(self.statics.get(key, Opaque(key)))
            elif op == 'putstatic':
                ref = c.removeprefix('Field ').split(':')[0]
                key = ref if '.' in ref else f'{this_class}.{ref}'
                self.statics[key] = stack.pop()
            elif op.startswith('invoke'):
                if op == 'invokedynamic':
                    index = int(re.search(r'InvokeDynamic #(\d+):', c).group(1))
                    desc = c.split(':', 2)[2]
                    for _ in range(descriptor_args(desc)):
                        stack.pop()
                    stack.append(cls.bootstrap.get(index, Opaque(f'indy#{index}')))
                    continue
                ref = c.split(' ', 1)[1]          # owner.name:desc  (owner optional)
                name_part, desc = ref.split(':', 1)
                owner, _, name = name_part.rpartition('.')
                owner = owner or this_class
                name = name.strip('"')
                n = descriptor_args(desc)
                args = [stack.pop() for _ in range(n)][::-1]
                if op in ('invokevirtual', 'invokeinterface', 'invokespecial'):
                    args.insert(0, stack.pop())
                if name == '<init>':
                    continue
                result = self.call(owner, name, args)
                if returns_value(desc):
                    stack.append(result)
            elif op == 'return' or op == 'areturn':
                return stack[-1] if op == 'areturn' and stack else None
            else:
                raise NotImplementedError(f'{cls.name}.{method}: opcode {op} {operands}')
        return None
