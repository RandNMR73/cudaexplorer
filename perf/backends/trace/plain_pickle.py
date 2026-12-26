"""Reads a pickle that holds plain data only: numbers, text, lists, tuples and dictionaries.

A pickle is a small program, and Python's own `pickle` can be made to run anything with it. This reads the few instructions that build plain data and stops at every other one. It never imports, never calls
and never looks up a name from the file: there is nothing here that could. The instructions are those of protocols 0 to 5 (Python's Lib/pickletools.py).
"""
from __future__ import annotations

import struct

MOST_STEPS = 200_000_000
MOST_DIGITS = 16                    # bytes of one whole number

BAD = {b"c": "GLOBAL", b"\x93": "STACK_GLOBAL", b"R": "REDUCE", b"b": "BUILD", b"i": "INST", b"o": "OBJ", b"\x81": "NEWOBJ", b"\x92": "NEWOBJ_EX", b"\x82": "EXT1", b"\x83": "EXT2", b"\x84": "EXT4", b"P": "PERSID", b"Q": "BINPERSID"}


class NotPlain(ValueError):
    """The pickle holds something other than plain data, or is damaged. The message says what."""


def is_one(data) -> bool:
    return len(data) > 2 and data[0] == 0x80 and 2 <= data[1] <= 5


def loads(data):
    try:
        return _loads(data)
    except (IndexError, KeyError, struct.error, UnicodeDecodeError, OverflowError) as err:
        raise NotPlain(f"the pickle is damaged ({type(err).__name__})") from None


def _loads(data):
    stack, marks, memo, at, end = [], [], {}, 0, len(data)
    push, pop = stack.append, stack.pop
    u2, u4, i4, u8, f8 = (struct.Struct(x).unpack_from for x in ("<H", "<I", "<i", "<Q", ">d"))

    def since():
        """All that was pushed since the last mark."""
        m = marks.pop()
        got = stack[m:]
        del stack[m:]
        return got

    def text(a, n):
        if n > end - a:
            raise NotPlain("the pickle is damaged (a text is longer than the file)")
        return data[a:a + n].decode("utf-8", "surrogatepass")

    def put(d, k, v):
        if type(k) not in (str, int):               # a nested tuple as a key could take for ever to look up
            raise NotPlain(f"the pickle has a dictionary with a {type(k).__name__} as a key")
        d[k] = v

    def top(kind):
        if type(stack[-1]) is not kind or marks and marks[-1] >= len(stack):
            raise NotPlain("the pickle is damaged (it adds to something that isn't there)")
        return stack[-1]
    for _ in range(MOST_STEPS):
        op = data[at]
        at += 1
        if op == 0x68:                              # h BINGET
            push(memo[data[at]])
            at += 1
        elif op == 0x6A:                            # j LONG_BINGET
            push(memo[u4(data, at)[0]])
            at += 4
        elif op == 0x94:                            # MEMOIZE
            memo[len(memo)] = stack[-1]
        elif op == 0x71:                            # q BINPUT
            memo[data[at]] = stack[-1]
            at += 1
        elif op == 0x72:                            # r LONG_BINPUT
            memo[u4(data, at)[0]] = stack[-1]
            at += 4
        elif op == 0x4B:                            # K BININT1
            push(data[at])
            at += 1
        elif op == 0x4D:                            # M BININT2
            push(u2(data, at)[0])
            at += 2
        elif op == 0x4A:                            # J BININT
            push(i4(data, at)[0])
            at += 4
        elif op == 0x8A:                            # LONG1
            n = data[at]
            if n > MOST_DIGITS:
                raise NotPlain("the pickle holds a number that is too long")
            if at + 1 + n > end:
                raise NotPlain("the pickle is damaged (it ends early)")
            push(int.from_bytes(data[at + 1:at + 1 + n], "little", signed=True))
            at += 1 + n
        elif op == 0x8C:                            # SHORT_BINUNICODE
            n = data[at]
            push(text(at + 1, n))
            at += 1 + n
        elif op == 0x58:                            # X BINUNICODE
            n = u4(data, at)[0]
            push(text(at + 4, n))
            at += 4 + n
        elif op == 0x8D:                            # BINUNICODE8
            n = u8(data, at)[0]
            push(text(at + 8, n))
            at += 8 + n
        elif op == 0x28:                            # ( MARK
            marks.append(len(stack))
        elif op == 0x7D:                            # } EMPTY_DICT
            push({})
        elif op == 0x5D:                            # ] EMPTY_LIST
            push([])
        elif op == 0x29:                            # ) EMPTY_TUPLE
            push(())
        elif op == 0x75:                            # u SETITEMS
            got = since()
            d = top(dict)
            if len(got) % 2:
                raise NotPlain("the pickle is damaged (a key without a value)")
            for i in range(0, len(got), 2):
                put(d, got[i], got[i + 1])
        elif op == 0x73:                            # s SETITEM
            v, k = pop(), pop()
            put(top(dict), k, v)
        elif op == 0x65:                            # e APPENDS
            got = since()
            top(list).extend(got)
        elif op == 0x61:                            # a APPEND
            v = pop()
            top(list).append(v)
        elif op in (0x85, 0x86, 0x87):              # TUPLE1, 2, 3
            n = op - 0x84
            if len(stack) - (marks[-1] if marks else 0) < n:
                raise NotPlain("the pickle is damaged (a tuple without its parts)")
            got = tuple(stack[-n:])
            del stack[-n:]
            push(got)
        elif op == 0x74:                            # t TUPLE
            push(tuple(since()))
        elif op == 0x4E:                            # N NONE
            push(None)
        elif op == 0x88:                            # NEWTRUE
            push(True)
        elif op == 0x89:                            # NEWFALSE
            push(False)
        elif op == 0x47:                            # G BINFLOAT
            push(f8(data, at)[0])
            at += 8
        elif op == 0x95:                            # FRAME: a hint about sizes
            at += 8
        elif op == 0x80:                            # PROTO
            if data[at] > 5:
                raise NotPlain(f"the pickle is of protocol {data[at]}, and this reads up to 5")
            at += 1
        elif op == 0x2E:                            # . STOP
            if len(stack) != 1 or marks:
                raise NotPlain("the pickle is damaged (it doesn't end with one thing)")
            return stack[0]
        else:
            name = BAD.get(bytes((op,)))
            raise NotPlain(f"the pickle has the instruction {name}, which can run code. It was not carried out, and nothing after it was read" if name else f"the pickle has an instruction for something other than plain data (0x{op:02x})")
    raise NotPlain("the pickle is too long")
