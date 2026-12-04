//! 文字列の決まり。Python 版（str.strip・str.isdigit・float()）と同じ結果になるようにする。

use crate::pyunicode::{DECIMAL_ZEROS, DIGIT_RANGES, SPACE};

/// Python の str.isspace() と同じ。
pub fn is_py_space(ch: char) -> bool {
    SPACE.contains(&ch)
}

/// Python の str.strip() と同じ（Python の空白文字を前後から取る）。
pub fn py_strip(text: &str) -> &str {
    text.trim_matches(is_py_space)
}

/// 空欄か（空白だけも空欄）。Python 版の is_blank。
pub fn is_blank(text: &str) -> bool {
    py_strip(text).is_empty()
}

fn in_ranges(code: u32, ranges: &[(u32, u32)]) -> bool {
    ranges
        .binary_search_by(|&(start, end)| {
            if end < code {
                std::cmp::Ordering::Less
            } else if start > code {
                std::cmp::Ordering::Greater
            } else {
                std::cmp::Ordering::Equal
            }
        })
        .is_ok()
}

/// 1 文字が Python の str.isdigit() で数字か。
pub fn is_py_digit(ch: char) -> bool {
    if ch.is_ascii() {
        return ch.is_ascii_digit();
    }
    in_ranges(ch as u32, DIGIT_RANGES)
}

/// Python の str.isdigit()（空なら false）。
pub fn is_py_digit_str(text: &str) -> bool {
    !text.is_empty() && text.chars().all(is_py_digit)
}

/// float() が読む 10 進の数字なら、その値（全角数字なども）。
pub(crate) fn decimal_value(ch: char) -> Option<u32> {
    if ch.is_ascii_digit() {
        return Some(ch as u32 - '0' as u32);
    }
    let code = ch as u32;
    let index = DECIMAL_ZEROS.partition_point(|&zero| zero <= code);
    if index == 0 {
        return None;
    }
    let zero = DECIMAL_ZEROS[index - 1];
    (code - zero < 10).then_some(code - zero)
}

/// Python の float(text) と同じ結果（読めなければ None）。前後の空白は取ってから読む。
pub fn py_float(text: &str) -> Option<f64> {
    let text = py_strip(text);
    let mut ascii = String::with_capacity(text.len());
    for ch in text.chars() {
        if ch.is_ascii() {
            ascii.push(ch);
        } else if let Some(digit) = decimal_value(ch) {
            ascii.push(char::from(b'0' + digit as u8));
        } else {
            return None; // 空白は前後から取ったので、中に残る空白も読めない
        }
    }
    if ascii.is_empty() || ascii.contains('_') || ascii.bytes().any(|b| b.is_ascii_whitespace()) {
        // _ は float() では読めるが、呼ぶ側（to_number）が先に除いている。ここでは読めないものとする。
        return None;
    }
    parse_python_float(&ascii)
}

/// ASCII の数値の文字列を読む（Python の float と同じ書き方だけを受け付ける）。
fn parse_python_float(text: &str) -> Option<f64> {
    let body = text.strip_prefix(['+', '-']).unwrap_or(text);
    let lower = body.to_ascii_lowercase();
    if matches!(lower.as_str(), "inf" | "infinity" | "nan") {
        return text.parse::<f64>().ok();
    }
    // 数字・小数点・指数だけ（Rust の parse は Python と同じ書き方を受け付けるが、念のため形を確かめる）
    let bytes = body.as_bytes();
    let mut i = 0;
    let mut digits = 0;
    while i < bytes.len() && bytes[i].is_ascii_digit() {
        i += 1;
        digits += 1;
    }
    if i < bytes.len() && bytes[i] == b'.' {
        i += 1;
        while i < bytes.len() && bytes[i].is_ascii_digit() {
            i += 1;
            digits += 1;
        }
    }
    if digits == 0 {
        return None;
    }
    if i < bytes.len() && (bytes[i] == b'e' || bytes[i] == b'E') {
        i += 1;
        if i < bytes.len() && (bytes[i] == b'+' || bytes[i] == b'-') {
            i += 1;
        }
        let start = i;
        while i < bytes.len() && bytes[i].is_ascii_digit() {
            i += 1;
        }
        if i == start {
            return None;
        }
    }
    if i != bytes.len() {
        return None;
    }
    text.parse::<f64>().ok()
}

/// 数値として読めれば f64。'1,234' のような桁区切りも数値として扱う。Python 版の to_number。
pub fn to_number(text: &str) -> Option<f64> {
    let stripped = py_strip(text);
    let value: std::borrow::Cow<str> =
        if stripped.contains(',') { stripped.replace(',', "").into() } else { stripped.into() };
    if value.is_empty() || value.contains('_') || !value.chars().any(is_py_digit) {
        return None;
    }
    py_float(&value)
}

/// 変化フィルタで「同じ値」とみなすか。文字列が同じか、どちらも数値として読めて等しい。Python 版の same_value。
pub fn same_value(a: &str, b: &str) -> bool {
    if a == b {
        return true;
    }
    // よくある「0 で始まらない整数どうし」は、文字列が違えば数値も違う（Python 版と同じ近道。全角数字もここで違うとする）。
    if is_py_digit_str(a) && is_py_digit_str(b) && !a.starts_with('0') && !b.starts_with('0') {
        return false;
    }
    match to_number(a) {
        Some(number) => to_number(b) == Some(number),
        None => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn to_number_like_python() {
        // Python 版 test_to_number と同じ例
        assert_eq!(to_number("1,234"), Some(1234.0));
        assert_eq!(to_number(" 3.5 "), Some(3.5));
        assert_eq!(to_number("abc"), None);
        assert_eq!(to_number(""), None);
        assert_eq!(to_number("nan"), None);
        assert_eq!(to_number("inf"), None);
        assert_eq!(to_number("1_0"), None);
        assert_eq!(to_number("１２"), Some(12.0));
        assert_eq!(to_number("１.５"), Some(1.5));
        assert_eq!(to_number("\u{3000}3"), Some(3.0));
        assert_eq!(to_number("1e999"), Some(f64::INFINITY));
        assert_eq!(to_number("²"), None); // isdigit だが float() では読めない
        assert_eq!(to_number("1.e5"), Some(1e5));
        assert_eq!(to_number(".5"), Some(0.5));
        assert_eq!(to_number("."), None);
        assert_eq!(to_number("-"), None);
        assert_eq!(to_number(",,1"), Some(1.0));
        assert_eq!(to_number("1 2"), None);
        assert_eq!(to_number("٣"), Some(3.0)); // アラビア・インド数字
    }

    #[test]
    fn same_value_like_python() {
        assert!(same_value("1,000", "1000"));
        assert!(same_value("1.0", "1"));
        assert!(!same_value("12", "21"));
        assert!(!same_value("", "0"));
        assert!(!same_value("ON", "on"));
        assert!(!same_value("", "x"));
        assert!(!same_value("１", "1")); // 全角どうし・半角は近道で違うとする
        assert!(same_value("01", "1"));
        assert!(same_value("-0", "0"));
    }
}

/// 文字がすべて 10 進の数字（全角なども）なら、その数（Python の int(re の \d+)）。空や大きすぎれば None。
pub fn decimal_digits_value(chars: &[char]) -> Option<u128> {
    if chars.is_empty() {
        return None;
    }
    let mut value: u128 = 0;
    for &ch in chars {
        let digit = decimal_value(ch)?;
        value = value.checked_mul(10)?.checked_add(digit as u128)?;
    }
    Some(value)
}

/// Python の str.casefold() と同じ（大文字小文字を区別しない比較に使う）。
pub fn casefold(text: &str) -> String {
    use crate::pyunicode::CASEFOLD;
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        if ch.is_ascii() {
            out.push(ch.to_ascii_lowercase());
            continue;
        }
        match CASEFOLD.binary_search_by_key(&ch, |&(c, _)| c) {
            Ok(index) => out.push_str(CASEFOLD[index].1),
            Err(_) => out.push(ch),
        }
    }
    out
}

/// Python の repr(float) と同じ文字列（1.0、0.1、1e+16、1e-05、inf、nan）。
pub fn py_repr_float(value: f64) -> String {
    if value.is_nan() {
        return "nan".into();
    }
    let sign = if value.is_sign_negative() { "-" } else { "" };
    if value.is_infinite() {
        return format!("{sign}inf");
    }
    // いちばん短く元の値に戻る数字の並びと、小数点の位置（0.d1d2... × 10^point）
    let scientific = format!("{:e}", value.abs());
    let (mantissa, exponent) = scientific.split_once('e').expect("{:e} には e がある");
    let digits: String = mantissa.chars().filter(|&c| c != '.').collect();
    let point = exponent.parse::<i32>().expect("指数") + 1;
    if -4 < point && point <= 16 {
        let body = if point <= 0 {
            format!("0.{}{digits}", "0".repeat((-point) as usize))
        } else if point as usize >= digits.len() {
            format!("{digits}{}.0", "0".repeat(point as usize - digits.len()))
        } else {
            format!("{}.{}", &digits[..point as usize], &digits[point as usize..])
        };
        return format!("{sign}{body}");
    }
    let (first, rest) = digits.split_at(1);
    let mantissa = if rest.is_empty() { first.to_owned() } else { format!("{first}.{rest}") };
    let exponent = point - 1;
    format!("{sign}{mantissa}e{}{:02}", if exponent < 0 { '-' } else { '+' }, exponent.abs())
}

#[cfg(test)]
mod repr_tests {
    use super::py_repr_float;

    #[test]
    fn repr_like_python() {
        let cases = [
            (0.0, "0.0"),
            (-0.0, "-0.0"),
            (1.0, "1.0"),
            (0.5, "0.5"),
            (0.1, "0.1"),
            (1e16, "1e+16"),
            (1234567890123456.0, "1234567890123456.0"),
            (0.0001, "0.0001"),
            (0.00001, "1e-05"),
            (1.5e-7, "1.5e-07"),
            (123.456, "123.456"),
            (1e300, "1e+300"),
            (-2.5e20, "-2.5e+20"),
            (f64::INFINITY, "inf"),
        ];
        for (value, expected) in cases {
            assert_eq!(py_repr_float(value), expected);
        }
    }
}
