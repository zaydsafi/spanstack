//! Spanstack serialization utilities (std-only, no external crates).
//!
//! Milestone 10 expands the Phase 1 JSON value type into the native
//! acceleration surface used by `spanstack_runtime`: JSON encoding with
//! Python-`json.dumps`-identical output for the supported subset
//! (dict/list/str/int/float/bool/None), JSON string escaping, CSV parsing,
//! HTML escaping, URL percent-encoding and base64. Every function has an
//! identical Python fallback; semantics here are defined to match the
//! Python standard library (`json`, `csv`, `html`, `urllib.parse`,
//! `base64`) for the documented subset.

use std::fmt;

#[derive(Debug, Clone, PartialEq)]
pub enum JsonValue {
    Null,
    Bool(bool),
    /// Integer preserved exactly (Python `int` within i64 range).
    Int(i64),
    Number(f64),
    String(String),
    Array(Vec<JsonValue>),
    /// Insertion-ordered pairs; encoding sorts when requested.
    Object(Vec<(String, JsonValue)>),
}

#[derive(Debug, PartialEq, Eq)]
pub struct ParseError {
    pub position: usize,
    pub message: String,
}

impl fmt::Display for ParseError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "JSON parse error at {}: {}", self.position, self.message)
    }
}

impl std::error::Error for ParseError {}

#[derive(Debug, Clone, Copy)]
pub struct EncodeOptions {
    pub ensure_ascii: bool,
    pub sort_keys: bool,
}

impl Default for EncodeOptions {
    fn default() -> Self {
        Self {
            ensure_ascii: false,
            sort_keys: true,
        }
    }
}

/// Escape a string for inclusion inside JSON double quotes.
/// With `ensure_ascii`, non-ASCII becomes `\uXXXX` (surrogate pairs above
/// U+FFFF), matching Python `json.dumps(..., ensure_ascii=True)`.
pub fn escape_json_string_with(value: &str, ensure_ascii: bool) -> String {
    let mut out = String::with_capacity(value.len() + 2);
    for ch in value.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c if ensure_ascii && !c.is_ascii() => {
                let code = c as u32;
                if code <= 0xFFFF {
                    out.push_str(&format!("\\u{code:04x}"));
                } else {
                    let v = code - 0x10000;
                    out.push_str(&format!(
                        "\\u{:04x}\\u{:04x}",
                        0xD800 + (v >> 10),
                        0xDC00 + (v & 0x3FF)
                    ));
                }
            }
            c => out.push(c),
        }
    }
    out
}

pub fn escape_json_string(value: &str) -> String {
    escape_json_string_with(value, false)
}

/// Format an f64 the way Python `repr`/`json.dumps` does: shortest
/// round-trip digits, `.0` for integral values in fixed notation, and
/// exponent notation (with sign and >=2 exponent digits) outside
/// [1e-4, 1e16). NaN/Infinity use the Python JSON tokens.
pub fn format_json_float(value: f64) -> String {
    if value.is_nan() {
        return "NaN".to_string();
    }
    if value.is_infinite() {
        return if value > 0.0 { "Infinity" } else { "-Infinity" }.to_string();
    }
    if value == 0.0 {
        return if value.is_sign_negative() {
            "-0.0"
        } else {
            "0.0"
        }
        .to_string();
    }
    // Shortest correctly-rounded digits, matching Python repr exactly
    // (including halfway cases, where Rust Display/LowerExp can differ in
    // the last digit but precision formatting is exact and half-even).
    // Shortcut: Display's digit count is almost always the shortest length,
    // so verify that precision and the one below before searching.
    let roundtrips = |prec: usize| -> Option<String> {
        let text = format!("{value:.prec$e}");
        match text.parse::<f64>() {
            Ok(parsed) if parsed == value => Some(text),
            _ => None,
        }
    };
    let display_digits = format!("{value}")
        .trim_start_matches('-')
        .trim_start_matches('0')
        .trim_end_matches('0')
        .replace('.', "")
        .trim_start_matches('0')
        .len()
        .max(1);
    let guess = display_digits - 1;
    let exp_form = if let Some(text) = roundtrips(guess) {
        if guess == 0 || roundtrips(guess - 1).is_none() {
            text
        } else {
            (0..=16).find_map(roundtrips).expect("17 digits round-trip")
        }
    } else {
        (guess + 1..=16)
            .find_map(roundtrips)
            .expect("17 digits round-trip")
    };
    let (mantissa, exp_text) = exp_form.split_once('e').expect("exp form has e");
    let exp: i32 = exp_text.parse().expect("exponent is an integer");
    let (sign, mantissa) = match mantissa.strip_prefix('-') {
        Some(rest) => ("-", rest),
        None => ("", mantissa),
    };
    let digits: String = mantissa.chars().filter(char::is_ascii_digit).collect();
    let digits = digits.trim_end_matches('0');
    let digits = if digits.is_empty() { "0" } else { digits };
    if (-4..16).contains(&exp) {
        let point = exp + 1;
        let body = if point <= 0 {
            format!("0.{}{}", "0".repeat((-point) as usize), digits)
        } else if (point as usize) >= digits.len() {
            format!("{}{}.0", digits, "0".repeat(point as usize - digits.len()))
        } else {
            format!(
                "{}.{}",
                &digits[..point as usize],
                &digits[point as usize..]
            )
        };
        format!("{sign}{body}")
    } else {
        let mantissa = if digits.len() == 1 {
            digits.to_string()
        } else {
            format!("{}.{}", &digits[..1], &digits[1..])
        };
        format!(
            "{sign}{mantissa}e{}{:02}",
            if exp < 0 { "-" } else { "+" },
            exp.abs()
        )
    }
}

impl JsonValue {
    /// Compact encoding with default options (sorted keys, UTF-8 output).
    pub fn encode(&self) -> String {
        self.encode_with(EncodeOptions::default())
    }

    pub fn encode_with(&self, options: EncodeOptions) -> String {
        let mut out = String::new();
        self.write_to(&mut out, options);
        out
    }

    fn write_to(&self, out: &mut String, options: EncodeOptions) {
        match self {
            JsonValue::Null => out.push_str("null"),
            JsonValue::Bool(true) => out.push_str("true"),
            JsonValue::Bool(false) => out.push_str("false"),
            JsonValue::Int(n) => out.push_str(&n.to_string()),
            JsonValue::Number(n) => out.push_str(&format_json_float(*n)),
            JsonValue::String(s) => {
                out.push('"');
                out.push_str(&escape_json_string_with(s, options.ensure_ascii));
                out.push('"');
            }
            JsonValue::Array(items) => {
                out.push('[');
                for (i, item) in items.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    item.write_to(out, options);
                }
                out.push(']');
            }
            JsonValue::Object(pairs) => {
                let mut ordered: Vec<&(String, JsonValue)> = pairs.iter().collect();
                if options.sort_keys {
                    ordered.sort_by(|a, b| a.0.cmp(&b.0));
                }
                out.push('{');
                for (i, (key, value)) in ordered.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    out.push('"');
                    out.push_str(&escape_json_string_with(key, options.ensure_ascii));
                    out.push_str("\":");
                    value.write_to(out, options);
                }
                out.push('}');
            }
        }
    }

    pub fn parse(input: &str) -> Result<JsonValue, ParseError> {
        let mut parser = Parser {
            chars: input.chars().collect(),
            pos: 0,
        };
        parser.skip_ws();
        let value = parser.value()?;
        parser.skip_ws();
        if parser.pos != parser.chars.len() {
            return Err(parser.error("trailing characters"));
        }
        Ok(value)
    }
}

struct Parser {
    chars: Vec<char>,
    pos: usize,
}

impl Parser {
    fn error(&self, message: &str) -> ParseError {
        ParseError {
            position: self.pos,
            message: message.to_string(),
        }
    }

    fn peek(&self) -> Option<char> {
        self.chars.get(self.pos).copied()
    }

    fn skip_ws(&mut self) {
        while matches!(self.peek(), Some(' ' | '\t' | '\n' | '\r')) {
            self.pos += 1;
        }
    }

    fn expect(&mut self, ch: char) -> Result<(), ParseError> {
        if self.peek() == Some(ch) {
            self.pos += 1;
            Ok(())
        } else {
            Err(self.error(&format!("expected '{ch}'")))
        }
    }

    fn literal(&mut self, word: &str, value: JsonValue) -> Result<JsonValue, ParseError> {
        for ch in word.chars() {
            self.expect(ch)?;
        }
        Ok(value)
    }

    fn value(&mut self) -> Result<JsonValue, ParseError> {
        match self.peek() {
            Some('{') => self.object(),
            Some('[') => self.array(),
            Some('"') => Ok(JsonValue::String(self.string()?)),
            Some('t') => self.literal("true", JsonValue::Bool(true)),
            Some('f') => self.literal("false", JsonValue::Bool(false)),
            Some('n') => self.literal("null", JsonValue::Null),
            Some(c) if c == '-' || c.is_ascii_digit() => self.number(),
            _ => Err(self.error("unexpected character")),
        }
    }

    fn object(&mut self) -> Result<JsonValue, ParseError> {
        self.expect('{')?;
        let mut pairs = Vec::new();
        self.skip_ws();
        if self.peek() == Some('}') {
            self.pos += 1;
            return Ok(JsonValue::Object(pairs));
        }
        loop {
            self.skip_ws();
            let key = self.string()?;
            self.skip_ws();
            self.expect(':')?;
            self.skip_ws();
            let value = self.value()?;
            pairs.push((key, value));
            self.skip_ws();
            match self.peek() {
                Some(',') => self.pos += 1,
                Some('}') => {
                    self.pos += 1;
                    return Ok(JsonValue::Object(pairs));
                }
                _ => return Err(self.error("expected ',' or '}'")),
            }
        }
    }

    fn array(&mut self) -> Result<JsonValue, ParseError> {
        self.expect('[')?;
        let mut items = Vec::new();
        self.skip_ws();
        if self.peek() == Some(']') {
            self.pos += 1;
            return Ok(JsonValue::Array(items));
        }
        loop {
            self.skip_ws();
            items.push(self.value()?);
            self.skip_ws();
            match self.peek() {
                Some(',') => self.pos += 1,
                Some(']') => {
                    self.pos += 1;
                    return Ok(JsonValue::Array(items));
                }
                _ => return Err(self.error("expected ',' or ']'")),
            }
        }
    }

    fn string(&mut self) -> Result<String, ParseError> {
        self.expect('"')?;
        let mut out = String::new();
        loop {
            let ch = self
                .peek()
                .ok_or_else(|| self.error("unterminated string"))?;
            self.pos += 1;
            match ch {
                '"' => return Ok(out),
                '\\' => {
                    let esc = self
                        .peek()
                        .ok_or_else(|| self.error("unterminated escape"))?;
                    self.pos += 1;
                    match esc {
                        '"' => out.push('"'),
                        '\\' => out.push('\\'),
                        '/' => out.push('/'),
                        'n' => out.push('\n'),
                        'r' => out.push('\r'),
                        't' => out.push('\t'),
                        'b' => out.push('\u{08}'),
                        'f' => out.push('\u{0c}'),
                        'u' => {
                            if self.pos + 4 > self.chars.len() {
                                return Err(self.error("invalid unicode escape"));
                            }
                            let hex: String = self.chars[self.pos..self.pos + 4].iter().collect();
                            let code = u32::from_str_radix(&hex, 16)
                                .map_err(|_| self.error("invalid unicode escape"))?;
                            self.pos += 4;
                            out.push(
                                char::from_u32(code)
                                    .ok_or_else(|| self.error("invalid unicode"))?,
                            );
                        }
                        _ => return Err(self.error("invalid escape")),
                    }
                }
                c => out.push(c),
            }
        }
    }

    fn number(&mut self) -> Result<JsonValue, ParseError> {
        let start = self.pos;
        while matches!(self.peek(), Some(c) if c.is_ascii_digit() || "-+.eE".contains(c)) {
            self.pos += 1;
        }
        let text: String = self.chars[start..self.pos].iter().collect();
        if let Ok(int) = text.parse::<i64>() {
            return Ok(JsonValue::Int(int));
        }
        text.parse::<f64>()
            .map(JsonValue::Number)
            .map_err(|_| self.error("invalid number"))
    }
}

// ---------------------------------------------------------------------------
// CSV parsing (Python `csv` module, default excel dialect)
// ---------------------------------------------------------------------------

/// Parse CSV text into rows of strings. Quoted fields may contain commas,
/// doubled quotes and newlines. Blank lines yield an empty row, matching
/// `csv.reader`. Line endings may be LF, CRLF or CR.
pub fn parse_csv(text: &str) -> Vec<Vec<String>> {
    let chars: Vec<char> = text.chars().collect();
    let mut rows: Vec<Vec<String>> = Vec::new();
    let mut row: Vec<String> = Vec::new();
    let mut field = String::new();
    let mut i = 0;
    let mut field_started = false; // any char/quote consumed for this field
    let mut row_started = false;
    while i < chars.len() {
        let ch = chars[i];
        if ch == '"' && !field_started {
            // Quoted field.
            field_started = true;
            row_started = true;
            i += 1;
            while i < chars.len() {
                if chars[i] == '"' {
                    if chars.get(i + 1) == Some(&'"') {
                        field.push('"');
                        i += 2;
                    } else {
                        i += 1;
                        break;
                    }
                } else {
                    field.push(chars[i]);
                    i += 1;
                }
            }
            // Characters after the closing quote are appended literally
            // until the delimiter (csv module behaviour).
            while i < chars.len() && chars[i] != ',' && chars[i] != '\n' && chars[i] != '\r' {
                field.push(chars[i]);
                i += 1;
            }
        } else if ch == ',' {
            row.push(std::mem::take(&mut field));
            field_started = false;
            row_started = true;
            i += 1;
        } else if ch == '\n' || ch == '\r' {
            if ch == '\r' && chars.get(i + 1) == Some(&'\n') {
                i += 1;
            }
            i += 1;
            if row_started || field_started || !row.is_empty() {
                row.push(std::mem::take(&mut field));
                rows.push(std::mem::take(&mut row));
            } else {
                rows.push(Vec::new());
            }
            field_started = false;
            row_started = false;
        } else {
            field.push(ch);
            field_started = true;
            row_started = true;
            i += 1;
        }
    }
    if row_started || field_started || !row.is_empty() {
        row.push(field);
        rows.push(row);
    }
    rows
}

// ---------------------------------------------------------------------------
// HTML escaping (Python `html.escape`)
// ---------------------------------------------------------------------------

pub fn html_escape(text: &str, quote: bool) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' if quote => out.push_str("&quot;"),
            '\'' if quote => out.push_str("&#x27;"),
            c => out.push(c),
        }
    }
    out
}

// ---------------------------------------------------------------------------
// URL percent-encoding (Python `urllib.parse.quote` / `unquote`)
// ---------------------------------------------------------------------------

pub fn url_encode(text: &str, safe: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for byte in text.bytes() {
        let ch = byte as char;
        if ch.is_ascii_alphanumeric() || matches!(ch, '_' | '.' | '-' | '~') || safe.contains(ch) {
            out.push(ch);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

pub fn url_decode(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out: Vec<u8> = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%'
            && i + 2 < bytes.len()
            && (bytes[i + 1] as char).is_ascii_hexdigit()
            && (bytes[i + 2] as char).is_ascii_hexdigit()
        {
            let hex = std::str::from_utf8(&bytes[i + 1..i + 3]).unwrap_or("0");
            out.push(u8::from_str_radix(hex, 16).unwrap_or(b'%'));
            i += 3;
        } else {
            out.push(bytes[i]);
            i += 1;
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}

// ---------------------------------------------------------------------------
// Base64 (Python `base64.b64encode` / `b64decode(validate=False)`)
// ---------------------------------------------------------------------------

const B64_ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

pub fn base64_encode(data: &[u8]) -> String {
    let mut out = String::with_capacity(data.len().div_ceil(3) * 4);
    for chunk in data.chunks(3) {
        let b = [
            chunk[0],
            *chunk.get(1).unwrap_or(&0),
            *chunk.get(2).unwrap_or(&0),
        ];
        let n = (u32::from(b[0]) << 16) | (u32::from(b[1]) << 8) | u32::from(b[2]);
        out.push(B64_ALPHABET[(n >> 18) as usize & 63] as char);
        out.push(B64_ALPHABET[(n >> 12) as usize & 63] as char);
        out.push(if chunk.len() > 1 {
            B64_ALPHABET[(n >> 6) as usize & 63] as char
        } else {
            '='
        });
        out.push(if chunk.len() > 2 {
            B64_ALPHABET[n as usize & 63] as char
        } else {
            '='
        });
    }
    out
}

pub fn base64_decode(text: &str) -> Result<Vec<u8>, String> {
    // validate=False: non-alphabet characters (except padding) are dropped.
    let cleaned: Vec<u8> = text
        .bytes()
        .filter(|b| B64_ALPHABET.contains(b) || *b == b'=')
        .collect();
    if cleaned.is_empty() {
        return Ok(Vec::new());
    }
    if !cleaned.len().is_multiple_of(4) {
        return Err("Invalid base64-encoded string: length is not a multiple of 4".to_string());
    }
    let value = |b: u8| -> u32 { B64_ALPHABET.iter().position(|&c| c == b).unwrap_or(0) as u32 };
    let mut out = Vec::with_capacity(cleaned.len() / 4 * 3);
    for (index, chunk) in cleaned.chunks(4).enumerate() {
        let last = index == cleaned.len() / 4 - 1;
        let padding = chunk.iter().filter(|&&b| b == b'=').count();
        if padding > 0 && (!last || padding > 2 || chunk[4 - padding..].iter().any(|&b| b != b'='))
        {
            return Err("Invalid base64-encoded string: bad padding".to_string());
        }
        let n = (value(chunk[0]) << 18)
            | (value(chunk[1]) << 12)
            | (value(chunk[2]) << 6)
            | value(chunk[3]);
        out.push((n >> 16) as u8);
        if padding < 2 {
            out.push((n >> 8) as u8);
        }
        if padding < 1 {
            out.push(n as u8);
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encodes_sorted_compact_object() {
        let value = JsonValue::Object(vec![
            ("b".to_string(), JsonValue::Int(1)),
            ("a".to_string(), JsonValue::String("x\"y".to_string())),
        ]);
        assert_eq!(value.encode(), r#"{"a":"x\"y","b":1}"#);
        let unsorted = value.encode_with(EncodeOptions {
            ensure_ascii: false,
            sort_keys: false,
        });
        assert_eq!(unsorted, r#"{"b":1,"a":"x\"y"}"#);
    }

    #[test]
    fn parses_and_round_trips() {
        let value = JsonValue::parse(r#"{"name":"spanstack","tags":[1,2.5,true,null]}"#).unwrap();
        assert_eq!(
            value.encode(),
            r#"{"name":"spanstack","tags":[1,2.5,true,null]}"#
        );
    }

    #[test]
    fn rejects_invalid_json() {
        assert!(JsonValue::parse("{not json}").is_err());
        assert!(JsonValue::parse("[1,]").is_err());
        assert!(JsonValue::parse("true extra").is_err());
    }

    #[test]
    fn escapes_control_characters() {
        assert_eq!(escape_json_string("a\nb\u{01}"), "a\\nb\\u0001");
        assert_eq!(escape_json_string_with("café", true), "caf\\u00e9");
        assert_eq!(escape_json_string_with("😀", true), "\\ud83d\\ude00");
        assert_eq!(escape_json_string_with("café", false), "café");
    }

    #[test]
    fn float_formatting_matches_python() {
        assert_eq!(format_json_float(1.0), "1.0");
        assert_eq!(format_json_float(2.5), "2.5");
        assert_eq!(format_json_float(0.1), "0.1");
        assert_eq!(format_json_float(-0.0), "-0.0");
        assert_eq!(format_json_float(1e15), "1000000000000000.0");
        assert_eq!(format_json_float(1e16), "1e+16");
        assert_eq!(format_json_float(1.5e-5), "1.5e-05");
        assert_eq!(format_json_float(0.0001), "0.0001");
        assert_eq!(format_json_float(f64::NAN), "NaN");
        assert_eq!(format_json_float(f64::INFINITY), "Infinity");
        assert_eq!(
            format_json_float(123_456_789.123_456_79),
            "123456789.12345679"
        );
    }

    #[test]
    fn csv_parsing() {
        assert_eq!(
            parse_csv("a,b,c\n1,\"x,y\",\"q\"\"z\"\n"),
            vec![vec!["a", "b", "c"], vec!["1", "x,y", "q\"z"],]
        );
        assert_eq!(parse_csv("a\r\n\r\nb").len(), 3);
        assert_eq!(parse_csv("a\r\n\r\nb")[1], Vec::<String>::new());
        assert_eq!(
            parse_csv("\"multi\nline\",2"),
            vec![vec!["multi\nline", "2"]]
        );
        assert_eq!(parse_csv(""), Vec::<Vec<String>>::new());
        assert_eq!(parse_csv("a,,c,"), vec![vec!["a", "", "c", ""]]);
        assert_eq!(parse_csv("x\"y,z"), vec![vec!["x\"y", "z"]]);
    }

    #[test]
    fn html_and_url() {
        assert_eq!(
            html_escape("<a href=\"x\">&'</a>", true),
            "&lt;a href=&quot;x&quot;&gt;&amp;&#x27;&lt;/a&gt;"
        );
        assert_eq!(html_escape("\"'", false), "\"'");
        assert_eq!(url_encode("a b/ç~", ""), "a%20b%2F%C3%A7~");
        assert_eq!(url_encode("a/b", "/"), "a/b");
        assert_eq!(url_decode("a%20b%2F%C3%A7"), "a b/ç");
        assert_eq!(url_decode("100%+sure%zz"), "100%+sure%zz");
    }

    #[test]
    fn base64_round_trip_and_errors() {
        for data in [
            &b""[..],
            b"f",
            b"fo",
            b"foo",
            b"hello world",
            &[0u8, 255, 128],
        ] {
            assert_eq!(base64_decode(&base64_encode(data)).unwrap(), data);
        }
        assert_eq!(base64_encode(b"foo"), "Zm9v");
        assert_eq!(base64_decode("Zm9v\n").unwrap(), b"foo");
        assert!(base64_decode("Zm9").is_err());
        assert!(base64_decode("Z===").is_err());
    }
}
