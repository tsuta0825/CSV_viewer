//! Shift_JIS（Python の cp932）の読み方。Python と同じ結果になるようにする。
//!
//! - 0x80 以下は そのまま、0xA0 は U+F8F0、0xA1〜0xDF は半角カナ、0xFD〜0xFF は U+F8F1〜U+F8F3。
//! - 2 バイト文字は表（scripts/gen_cp932.py で Python から作った cp932.bin）で引く。
//! - 読めない 2 バイトの組は、1 バイト目だけを「�」にして、2 バイト目から読み直す（Python の errors="replace"）。

static TABLE: &[u8] = include_bytes!("cp932.bin");

fn lead_index(lead: u8) -> Option<usize> {
    match lead {
        0x81..=0x9F => Some((lead - 0x81) as usize),
        0xE0..=0xFC => Some((lead - 0xE0) as usize + 31),
        _ => None,
    }
}

fn pair(lead: u8, trail: u8) -> Option<char> {
    let index = (lead_index(lead)? * 256 + trail as usize) * 2;
    let code = u16::from_le_bytes([TABLE[index], TABLE[index + 1]]);
    if code == 0 {
        None
    } else {
        char::from_u32(code as u32)
    }
}

/// cp932 として読む。戻り値は (文字列, 読めないバイトがあったか)。読めないバイトは「�」にする。
pub fn decode(data: &[u8]) -> (String, bool) {
    let mut out = String::with_capacity(data.len() * 3 / 2);
    let mut errors = false;
    let mut i = 0;
    while i < data.len() {
        let c = data[i];
        let single = match c {
            0x00..=0x80 => Some(c as char),
            0xA0 => Some('\u{F8F0}'),
            0xA1..=0xDF => char::from_u32(0xFEC0 + c as u32),
            0xFD..=0xFF => char::from_u32(0xF8F1 + (c - 0xFD) as u32),
            _ => None,
        };
        if let Some(ch) = single {
            out.push(ch);
            i += 1;
            continue;
        }
        match data.get(i + 1).and_then(|&trail| pair(c, trail)) {
            Some(ch) => {
                out.push(ch);
                i += 2;
            }
            None => {
                out.push('\u{FFFD}');
                errors = true;
                i += 1;
            }
        }
    }
    (out, errors)
}

#[cfg(test)]
mod tests {
    use super::decode;

    #[test]
    fn decodes_like_python() {
        assert_eq!(decode(b"\x96\xbc\x91\x4f"), ("名前".to_string(), false));
        assert_eq!(decode(b"\x81\x39"), ("\u{FFFD}9".to_string(), true));
        assert_eq!(decode(b"\xf0\x40"), ("\u{E000}".to_string(), false));
        assert_eq!(decode(b"\x81"), ("\u{FFFD}".to_string(), true));
        assert_eq!(decode(b"\x80\xa0\xfd\xfe\xff"), ("\u{80}\u{F8F0}\u{F8F1}\u{F8F2}\u{F8F3}".to_string(), false));
    }
}
