"""Python の cp932 の 2 バイト文字の表を、Rust（rust/core/src/cp932.bin）に書き出す。

    uv run python scripts/gen_cp932.py

表は 1 バイト目（0x81〜0x9F・0xE0〜0xFC）ごとに 256 個の 2 バイト目の、変換後の文字（UTF-16 の 1 単位、
読めなければ 0）。1 バイト目の並び順に、リトルエンディアンの u16 で並べる。
"""

from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "rust" / "core" / "src" / "cp932.bin"
LEADS = list(range(0x81, 0xA0)) + list(range(0xE0, 0xFD))

data = bytearray()
count = 0
for lead in LEADS:
    for trail in range(256):
        try:
            text = bytes([lead, trail]).decode("cp932")
        except UnicodeDecodeError:
            text = ""
        if len(text) == 1:
            code = ord(text)
            assert 0 < code < 0x10000
            count += 1
        else:
            code = 0
        data += code.to_bytes(2, "little")
OUT.write_bytes(bytes(data))
print(OUT.name, len(data), "bytes,", count, "chars")
