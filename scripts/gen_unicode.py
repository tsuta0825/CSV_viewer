"""Python の str.isspace / str.isdigit / 10 進の数字（float() が読む数字）の表を Rust に書き出す。

    uv run scripts/gen_unicode.py rust/core/src/pyunicode.rs
"""
import sys
import unicodedata
from pathlib import Path


def ranges(pred):
    out, start = [], None
    for c in range(0x110000):
        ok = pred(chr(c))
        if ok and start is None:
            start = c
        if not ok and start is not None:
            out.append((start, c - 1))
            start = None
    if start is not None:
        out.append((start, 0x10FFFF))
    return out


space = [c for c in range(0x110000) if chr(c).isspace()]
digit = ranges(str.isdigit)
zeros = []
for c in range(0x110000):
    if unicodedata.decimal(chr(c), -1) == 0:
        assert all(unicodedata.decimal(chr(c + i), -1) == i for i in range(10)), hex(c)
        zeros.append(c)
# float() が数字として扱う文字（_PyUnicode_ToDecimalDigit）と unicodedata.decimal が同じか確かめる
for c in range(0x110000):
    d = unicodedata.decimal(chr(c), -1)
    if d >= 0:
        assert float(chr(c)) == d, hex(c)

lines = [
    f"//! Python {sys.version.split()[0]}（Unicode {unicodedata.unidata_version}）の文字の分類。",
    "//! scripts/gen_unicode.py で作った。手で直さない。",
    "",
    "/// str.isspace() が真の文字。",
    "pub const SPACE: &[char] = &[" + ", ".join("'\\u{" + f"{c:x}" + "}'" for c in space) + "];",
    "",
    "/// str.isdigit() が真の文字の範囲（両端を含む）。",
    "pub const DIGIT_RANGES: &[(u32, u32)] = &[",
]
lines += [f"    (0x{a:x}, 0x{b:x})," for a, b in digit]
lines += [
    "];",
    "",
    "/// 10 進の数字（float() が読める数字）の 0 の文字。そこから 10 文字が 0〜9。",
    "pub const DECIMAL_ZEROS: &[u32] = &[",
]
lines += ["    " + ", ".join(f"0x{z:x}" for z in zeros[i : i + 8]) + "," for i in range(0, len(zeros), 8)]
lines += ["];", ""]

# str.casefold() で変わる文字（変わったあとの文字列）
fold = [(c, chr(c).casefold()) for c in range(0x110000) if chr(c).casefold() != chr(c)]
lines += [
    "/// str.casefold() で変わる文字と、変わったあとの文字列（文字の順）。",
    "pub const CASEFOLD: &[(char, &str)] = &[",
]
for c, folded in fold:
    escaped = "".join("\\u{" + f"{ord(ch):x}" + "}" for ch in folded)
    lines.append("    ('\\u{" + f"{c:x}" + "}', \"" + escaped + "\"),")
lines += ["];", ""]
Path(sys.argv[1]).write_text("\n".join(lines), encoding="utf-8")
print(len(space), len(digit), len(zeros), len(fold))
