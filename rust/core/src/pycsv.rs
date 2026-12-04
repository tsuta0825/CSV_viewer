//! Python の csv.reader（既定の excel 方言、strict=False、io.StringIO(text, newline="")）と同じ解析。
//!
//! Python の _csv.c の状態遷移をそのまま移した。区切り文字・引用符・改行はすべて ASCII なので、
//! UTF-8 のバイト列のまま処理しても文字の途中で切れることはない。

#[derive(Clone, Copy, PartialEq, Eq)]
enum State {
    StartRecord,
    StartField,
    InField,
    InQuotedField,
    QuoteInQuotedField,
    EatCrnl,
}

/// 行の終わり（Python の EOL の印）か、1 バイト。
#[derive(Clone, Copy, PartialEq, Eq)]
enum Input {
    Byte(u8),
    Eol,
}

/// 解析した結果を受け取る。フィールドの中身は field_bytes で少しずつ届き、save_field で 1 つ分が終わる。
/// 届くバイト列は UTF-8 の文字の途中で切れていることがある（つなげれば正しい UTF-8 になる）。
pub trait Sink {
    fn field_bytes(&mut self, bytes: &[u8]);
    fn save_field(&mut self);
    /// 1 レコードが終わった。field_count はその行のフィールドの数（0 なら空行）。
    /// false を返すと、そこで解析をやめる。
    fn end_record(&mut self, field_count: usize) -> bool;
}

struct Parser<'s, S: Sink> {
    sink: &'s mut S,
    delimiter: u8,
    state: State,
    field_len: usize,
    field_count: usize,
}

impl<S: Sink> Parser<'_, S> {
    fn save_field(&mut self) {
        self.sink.save_field();
        self.field_count += 1;
        self.field_len = 0;
    }

    fn add(&mut self, byte: u8) {
        self.sink.field_bytes(std::slice::from_ref(&byte));
        self.field_len += 1;
    }

    fn process(&mut self, input: Input) {
        let quote = b'"';
        let is_newline = |i: Input| matches!(i, Input::Byte(b'\n') | Input::Byte(b'\r'));
        let mut state = self.state;
        if state == State::StartRecord {
            match input {
                Input::Eol => return, // 空行
                _ if is_newline(input) => {
                    self.state = State::EatCrnl;
                    return;
                }
                _ => state = State::StartField,
            }
        }
        match state {
            State::StartRecord => unreachable!(),
            State::StartField => {
                if input == Input::Eol || is_newline(input) {
                    self.save_field();
                    self.state = if input == Input::Eol { State::StartRecord } else { State::EatCrnl };
                } else if input == Input::Byte(quote) {
                    self.state = State::InQuotedField;
                } else if input == Input::Byte(self.delimiter) {
                    self.save_field();
                    self.state = State::StartField;
                } else if let Input::Byte(b) = input {
                    self.add(b);
                    self.state = State::InField;
                }
            }
            State::InField => {
                if input == Input::Eol || is_newline(input) {
                    self.save_field();
                    self.state = if input == Input::Eol { State::StartRecord } else { State::EatCrnl };
                } else if input == Input::Byte(self.delimiter) {
                    self.save_field();
                    self.state = State::StartField;
                } else if let Input::Byte(b) = input {
                    self.add(b);
                    self.state = State::InField;
                }
            }
            State::InQuotedField => match input {
                Input::Eol => {}
                Input::Byte(b) if b == quote => self.state = State::QuoteInQuotedField,
                Input::Byte(b) => self.add(b),
            },
            State::QuoteInQuotedField => {
                if input == Input::Byte(quote) {
                    self.add(quote); // "" は " 1 つ
                    self.state = State::InQuotedField;
                } else if input == Input::Byte(self.delimiter) {
                    self.save_field();
                    self.state = State::StartField;
                } else if input == Input::Eol || is_newline(input) {
                    self.save_field();
                    self.state = if input == Input::Eol { State::StartRecord } else { State::EatCrnl };
                } else if let Input::Byte(b) = input {
                    self.add(b); // strict=False: 閉じた引用符の後ろの文字もそのまま足す
                    self.state = State::InField;
                }
            }
            State::EatCrnl => {
                if input == Input::Eol {
                    self.state = State::StartRecord;
                }
                // 改行の後にほかの文字が来ることはない（newline="" の行は改行で終わる）
            }
        }
    }
}

/// text を Python の csv.reader と同じように解析する。
///
/// Python は改行（\r\n・\r・\n）で区切った 1 行ずつを読み、行の終わりごとに EOL を処理する。
/// 引用符の中の改行で行が終わらなければ、次の行に続けて読む。
pub fn parse<S: Sink>(text: &str, delimiter: u8, sink: &mut S) {
    let mut parser =
        Parser { sink, delimiter, state: State::StartRecord, field_len: 0, field_count: 0 };
    let bytes = text.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        // 行を 1 つ処理する
        loop {
            if i >= bytes.len() {
                // 最後の行に改行がない
                parser.process(Input::Eol);
                break;
            }
            let b = bytes[i];
            // ふつうの文字が続く間は、状態が InField / InQuotedField ならまとめて足す（速さのため）
            if matches!(parser.state, State::InField | State::InQuotedField)
                && b != b'"'
                && b != b'\r'
                && b != b'\n'
                && b != delimiter
            {
                let run_start = i;
                while i < bytes.len() {
                    let c = bytes[i];
                    if c == b'"' || c == b'\r' || c == b'\n' || (c == delimiter && parser.state == State::InField) {
                        break;
                    }
                    i += 1;
                }
                parser.sink.field_bytes(&bytes[run_start..i]);
                parser.field_len += i - run_start;
                continue;
            }
            i += 1;
            parser.process(Input::Byte(b));
            if b == b'\n' || (b == b'\r' && bytes.get(i) != Some(&b'\n')) {
                parser.process(Input::Eol);
                break;
            }
        }
        if parser.state == State::StartRecord {
            let count = parser.field_count;
            parser.field_count = 0;
            if !parser.sink.end_record(count) {
                return;
            }
        }
    }
    // 入力の終わり: 引用符の中か、フィールドの途中なら、そこまでを 1 つのフィールドとして返す（strict=False）
    if parser.field_len != 0 || parser.state == State::InQuotedField {
        parser.save_field();
        let count = parser.field_count;
        parser.sink.end_record(count);
    }
}

/// Python の csv.writer（カンマ区切り、QUOTE_MINIMAL、改行 \r\n）で 1 行を書いた文字列。
/// カンマ・引用符・改行を含むフィールドだけを引用符で囲む。フィールドが空 1 つだけの行は "" と書く。
pub fn write_row<S: AsRef<str>>(fields: &[S]) -> String {
    let mut out = String::new();
    if fields.len() == 1 && fields[0].as_ref().is_empty() {
        out.push_str("\"\"");
    }
    for (i, field) in fields.iter().enumerate() {
        let field = field.as_ref();
        if i > 0 {
            out.push(',');
        }
        if field.contains([',', '"', '\r', '\n']) {
            out.push('"');
            out.push_str(&field.replace('"', "\"\""));
            out.push('"');
        } else {
            out.push_str(field);
        }
    }
    out.push_str("\r\n");
    out
}
