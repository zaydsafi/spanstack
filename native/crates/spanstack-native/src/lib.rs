//! Spanstack native extension: small, measurable Rust utilities exposed to
//! Python via PyO3. Every function has an identical Python fallback in
//! `spanstack_runtime`; the native module is an optional accelerator.
//!
//! Milestone 10 surface: FNV-1a + CRC32 checksums, transliterating
//! slugify, word count, sum of squares, RLE + LZ77 compression, fast JSON
//! encoding (Python-identical for the supported subset), JSON/HTML
//! escaping, CSV parsing, URL percent-encoding, base64, cosine similarity,
//! vector top-k and group-by aggregation. Std-only: no new crates.

use std::collections::HashMap;

use pyo3::exceptions::{PyOverflowError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList, PyTuple};

use spanstack_serialization::{EncodeOptions, JsonValue};

/// FNV-1a 64-bit checksum as 16 hex characters (matches the Python fallback).
pub fn fnv1a64(data: &[u8]) -> String {
    let mut value: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in data {
        value ^= u64::from(*byte);
        value = value.wrapping_mul(0x0000_0100_0000_01b3);
    }
    format!("{value:016x}")
}

const fn crc32_table() -> [u32; 256] {
    let mut table = [0u32; 256];
    let mut i = 0;
    while i < 256 {
        let mut crc = i as u32;
        let mut bit = 0;
        while bit < 8 {
            crc = if crc & 1 != 0 {
                0xEDB8_8320 ^ (crc >> 1)
            } else {
                crc >> 1
            };
            bit += 1;
        }
        table[i] = crc;
        i += 1;
    }
    table
}

static CRC32_TABLE: [u32; 256] = crc32_table();

/// CRC-32 (IEEE) identical to Python `binascii.crc32(data) & 0xffffffff`.
pub fn crc32(data: &[u8]) -> u32 {
    let mut crc: u32 = 0xFFFF_FFFF;
    for byte in data {
        crc = CRC32_TABLE[((crc ^ u32::from(*byte)) & 0xFF) as usize] ^ (crc >> 8);
    }
    crc ^ 0xFFFF_FFFF
}

/// Transliteration for Latin letters whose NFKD decomposition is an ASCII
/// letter plus combining marks (mirrors the Python fallback, which uses
/// `unicodedata.normalize("NFKD", ...)` + ASCII encode). Letters without
/// an ASCII decomposition (ø, æ, ß, đ, ł, ...) are dropped by both sides.
fn transliterate(ch: char) -> Option<char> {
    let base = match ch {
        'à'..='å' | 'À'..='Å' | 'ā' | 'Ā' | 'ă' | 'Ă' | 'ą' | 'Ą' => 'a',
        'ç' | 'Ç' | 'ć' | 'Ć' | 'ĉ' | 'Ĉ' | 'ċ' | 'Ċ' | 'č' | 'Č' => 'c',
        'ď' | 'Ď' => 'd',
        'è'..='ë' | 'È'..='Ë' | 'ē' | 'Ē' | 'ĕ' | 'Ĕ' | 'ė' | 'Ė' | 'ę' | 'Ę' | 'ě' | 'Ě' => {
            'e'
        }
        'ĝ' | 'Ĝ' | 'ğ' | 'Ğ' | 'ġ' | 'Ġ' | 'ģ' | 'Ģ' => 'g',
        'ĥ' | 'Ĥ' => 'h',
        'ì'..='ï' | 'Ì'..='Ï' | 'ĩ' | 'Ĩ' | 'ī' | 'Ī' | 'ĭ' | 'Ĭ' | 'į' | 'Į' | 'ı' => {
            'i'
        }
        'ĵ' | 'Ĵ' => 'j',
        'ķ' | 'Ķ' => 'k',
        'ĺ' | 'Ĺ' | 'ļ' | 'Ļ' | 'ľ' | 'Ľ' => 'l',
        'ñ' | 'Ñ' | 'ń' | 'Ń' | 'ņ' | 'Ņ' | 'ň' | 'Ň' => 'n',
        'ò'..='ö' | 'Ò'..='Ö' | 'ō' | 'Ō' | 'ŏ' | 'Ŏ' | 'ő' | 'Ő' => 'o',
        'ŕ' | 'Ŕ' | 'ŗ' | 'Ŗ' | 'ř' | 'Ř' => 'r',
        'ś' | 'Ś' | 'ŝ' | 'Ŝ' | 'ş' | 'Ş' | 'š' | 'Š' => 's',
        'ţ' | 'Ţ' | 'ť' | 'Ť' => 't',
        'ù'..='ü'
        | 'Ù'..='Ü'
        | 'ũ'
        | 'Ũ'
        | 'ū'
        | 'Ū'
        | 'ŭ'
        | 'Ŭ'
        | 'ů'
        | 'Ů'
        | 'ű'
        | 'Ű'
        | 'ų'
        | 'Ų' => 'u',
        'ý' | 'Ý' | 'ÿ' | 'Ÿ' | 'ŷ' | 'Ŷ' => 'y',
        'ź' | 'Ź' | 'ż' | 'Ż' | 'ž' | 'Ž' => 'z',
        _ => return None,
    };
    Some(base)
}

/// Slugify: transliterate, lowercase, non-alphanumeric runs become single
/// hyphens, hyphens trimmed. Matches the Python fallback.
pub fn slugify_text(text: &str) -> String {
    let mut slug = String::with_capacity(text.len());
    let mut last_was_hyphen = true; // also trims leading hyphens
    for ch in text.chars() {
        let mapped = if ch.is_ascii_alphanumeric() {
            Some(ch.to_ascii_lowercase())
        } else {
            transliterate(ch)
        };
        match mapped {
            Some(c) => {
                slug.push(c);
                last_was_hyphen = false;
            }
            None => {
                // Combining marks vanish under NFKD+ASCII in the fallback
                // (no separator); other characters are separators.
                let is_combining = ('\u{300}'..='\u{36f}').contains(&ch);
                if !is_combining && !last_was_hyphen {
                    slug.push('-');
                    last_was_hyphen = true;
                }
            }
        }
    }
    while slug.ends_with('-') {
        slug.pop();
    }
    slug
}

pub fn count_words(text: &str) -> usize {
    text.split_whitespace().count()
}

pub fn sum_of_squares(values: &[f64]) -> f64 {
    values.iter().map(|v| v * v).sum()
}

pub fn cosine(a: &[f64], b: &[f64]) -> Result<f64, String> {
    if a.len() != b.len() {
        return Err(format!(
            "cosine_similarity: dimension mismatch ({} != {})",
            a.len(),
            b.len()
        ));
    }
    let mut dot = 0.0;
    let mut norm_a = 0.0;
    let mut norm_b = 0.0;
    for (x, y) in a.iter().zip(b.iter()) {
        dot += x * y;
        norm_a += x * x;
        norm_b += y * y;
    }
    if norm_a == 0.0 || norm_b == 0.0 {
        return Ok(0.0);
    }
    Ok(dot / (norm_a.sqrt() * norm_b.sqrt()))
}

pub fn top_k(query: &[f64], vectors: &[Vec<f64>], k: usize) -> Result<Vec<(usize, f64)>, String> {
    let mut scored: Vec<(usize, f64)> = Vec::with_capacity(vectors.len());
    for (index, vector) in vectors.iter().enumerate() {
        scored.push((index, cosine(query, vector)?));
    }
    scored.sort_by(|a, b| {
        b.1.partial_cmp(&a.1)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then(a.0.cmp(&b.0))
    });
    scored.truncate(k);
    Ok(scored)
}

pub fn groupby(keys: &[String], values: &[f64], op: &str) -> Result<Vec<(String, f64)>, String> {
    if keys.len() != values.len() {
        return Err(format!(
            "groupby_aggregate: keys/values length mismatch ({} != {})",
            keys.len(),
            values.len()
        ));
    }
    if !matches!(op, "sum" | "count" | "mean" | "min" | "max") {
        return Err(format!("groupby_aggregate: unknown op {op:?}"));
    }
    let mut order: Vec<String> = Vec::new();
    let mut sums: HashMap<&str, f64> = HashMap::new();
    let mut counts: HashMap<&str, f64> = HashMap::new();
    let mut extremes: HashMap<&str, f64> = HashMap::new();
    for (key, value) in keys.iter().zip(values.iter()) {
        let key_ref = key.as_str();
        if !sums.contains_key(key_ref) {
            order.push(key.clone());
            sums.insert(key_ref, 0.0);
            counts.insert(key_ref, 0.0);
            extremes.insert(key_ref, *value);
        }
        *sums.get_mut(key_ref).expect("inserted") += value;
        *counts.get_mut(key_ref).expect("inserted") += 1.0;
        let extreme = extremes.get_mut(key_ref).expect("inserted");
        if op == "min" && *value < *extreme {
            *extreme = *value;
        }
        if op == "max" && *value > *extreme {
            *extreme = *value;
        }
    }
    Ok(order
        .into_iter()
        .map(|key| {
            let result = match op {
                "sum" => sums[key.as_str()],
                "count" => counts[key.as_str()],
                "mean" => sums[key.as_str()] / counts[key.as_str()],
                _ => extremes[key.as_str()],
            };
            (key, result)
        })
        .collect())
}

fn to_json_value(obj: &Bound<'_, PyAny>, depth: usize) -> PyResult<JsonValue> {
    if depth > 200 {
        return Err(PyValueError::new_err("dumps_json: nesting too deep"));
    }
    if obj.is_none() {
        return Ok(JsonValue::Null);
    }
    if let Ok(value) = obj.extract::<bool>() {
        // extract::<bool> only succeeds for actual bools in PyO3.
        if obj.is_instance_of::<pyo3::types::PyBool>() {
            return Ok(JsonValue::Bool(value));
        }
    }
    if obj.is_instance_of::<pyo3::types::PyInt>() {
        return obj
            .extract::<i64>()
            .map(JsonValue::Int)
            .map_err(|_| PyOverflowError::new_err("dumps_json: int out of i64 range"));
    }
    if obj.is_instance_of::<pyo3::types::PyFloat>() {
        return Ok(JsonValue::Number(obj.extract::<f64>()?));
    }
    if let Ok(text) = obj.extract::<String>() {
        if obj.is_instance_of::<pyo3::types::PyString>() {
            return Ok(JsonValue::String(text));
        }
    }
    if let Ok(list) = obj.downcast::<PyList>() {
        let mut items = Vec::with_capacity(list.len());
        for item in list.iter() {
            items.push(to_json_value(&item, depth + 1)?);
        }
        return Ok(JsonValue::Array(items));
    }
    if let Ok(tuple) = obj.downcast::<PyTuple>() {
        let mut items = Vec::with_capacity(tuple.len());
        for item in tuple.iter() {
            items.push(to_json_value(&item, depth + 1)?);
        }
        return Ok(JsonValue::Array(items));
    }
    if let Ok(dict) = obj.downcast::<PyDict>() {
        let mut pairs = Vec::with_capacity(dict.len());
        for (key, value) in dict.iter() {
            let key_text: String = key.extract().map_err(|_| {
                PyTypeError::new_err("dumps_json: dict keys must be str for native encoder")
            })?;
            if !key.is_instance_of::<pyo3::types::PyString>() {
                return Err(PyTypeError::new_err(
                    "dumps_json: dict keys must be str for native encoder",
                ));
            }
            pairs.push((key_text, to_json_value(&value, depth + 1)?));
        }
        return Ok(JsonValue::Object(pairs));
    }
    Err(PyTypeError::new_err(format!(
        "dumps_json: unsupported type {}",
        obj.get_type().name()?
    )))
}

#[pyfunction]
fn version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

#[pyfunction]
fn capabilities() -> Vec<&'static str> {
    vec![
        "checksum",
        "crc32",
        "slugify",
        "word_count",
        "sum_squares",
        "compress",
        "decompress",
        "compress_lz",
        "decompress_lz",
        "dumps_json",
        "escape_json_string",
        "parse_csv",
        "html_escape",
        "url_encode",
        "url_decode",
        "base64_encode",
        "base64_decode",
        "cosine_similarity",
        "vector_top_k",
        "groupby_aggregate",
    ]
}

#[pyfunction]
fn checksum(data: &[u8]) -> String {
    fnv1a64(data)
}

#[pyfunction]
#[pyo3(name = "crc32")]
fn crc32_py(data: &[u8]) -> u32 {
    crc32(data)
}

#[pyfunction]
fn slugify(text: &str) -> String {
    slugify_text(text)
}

#[pyfunction]
fn word_count(text: &str) -> usize {
    count_words(text)
}

#[pyfunction]
fn sum_squares(values: Vec<f64>) -> f64 {
    sum_of_squares(&values)
}

#[pyfunction]
fn compress<'py>(py: Python<'py>, data: &[u8]) -> Bound<'py, PyBytes> {
    PyBytes::new(py, &spanstack_compression::compress_rle(data))
}

#[pyfunction]
fn decompress<'py>(py: Python<'py>, data: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    spanstack_compression::decompress_rle(data)
        .map(|bytes| PyBytes::new(py, &bytes))
        .map_err(|err| PyValueError::new_err(err.to_string()))
}

#[pyfunction]
fn compress_lz<'py>(py: Python<'py>, data: &[u8]) -> Bound<'py, PyBytes> {
    PyBytes::new(py, &spanstack_compression::compress_lz(data))
}

#[pyfunction]
fn decompress_lz<'py>(py: Python<'py>, data: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    spanstack_compression::decompress_lz(data)
        .map(|bytes| PyBytes::new(py, &bytes))
        .map_err(|err| PyValueError::new_err(err.to_string()))
}

#[pyfunction]
#[pyo3(signature = (data, ensure_ascii=false, sort_keys=true))]
fn dumps_json(data: &Bound<'_, PyAny>, ensure_ascii: bool, sort_keys: bool) -> PyResult<String> {
    let value = to_json_value(data, 0)?;
    Ok(value.encode_with(EncodeOptions {
        ensure_ascii,
        sort_keys,
    }))
}

#[pyfunction]
#[pyo3(signature = (value, ensure_ascii=false))]
fn escape_json_string(value: &str, ensure_ascii: bool) -> String {
    spanstack_serialization::escape_json_string_with(value, ensure_ascii)
}

#[pyfunction]
fn parse_csv(text: &str) -> Vec<Vec<String>> {
    spanstack_serialization::parse_csv(text)
}

#[pyfunction]
#[pyo3(signature = (text, quote=true))]
fn html_escape(text: &str, quote: bool) -> String {
    spanstack_serialization::html_escape(text, quote)
}

#[pyfunction]
#[pyo3(signature = (text, safe=""))]
fn url_encode(text: &str, safe: &str) -> String {
    spanstack_serialization::url_encode(text, safe)
}

#[pyfunction]
fn url_decode(text: &str) -> String {
    spanstack_serialization::url_decode(text)
}

#[pyfunction]
fn base64_encode(data: &[u8]) -> String {
    spanstack_serialization::base64_encode(data)
}

#[pyfunction]
fn base64_decode<'py>(py: Python<'py>, text: &str) -> PyResult<Bound<'py, PyBytes>> {
    spanstack_serialization::base64_decode(text)
        .map(|bytes| PyBytes::new(py, &bytes))
        .map_err(PyValueError::new_err)
}

#[pyfunction]
fn cosine_similarity(a: Vec<f64>, b: Vec<f64>) -> PyResult<f64> {
    cosine(&a, &b).map_err(PyValueError::new_err)
}

#[pyfunction]
fn vector_top_k(query: Vec<f64>, vectors: Vec<Vec<f64>>, k: usize) -> PyResult<Vec<(usize, f64)>> {
    top_k(&query, &vectors, k).map_err(PyValueError::new_err)
}

#[pyfunction]
#[pyo3(signature = (keys, values, op="sum"))]
fn groupby_aggregate(
    keys: Vec<String>,
    values: Vec<f64>,
    op: &str,
) -> PyResult<Vec<(String, f64)>> {
    groupby(&keys, &values, op).map_err(PyValueError::new_err)
}

/// Watcher smoke surface: count files under a directory (snapshot size).
#[pyfunction]
fn snapshot_file_count(path: &str) -> usize {
    spanstack_watcher::snapshot_dir(std::path::Path::new(path)).len()
}

#[pymodule]
fn spanstack_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(version, module)?)?;
    module.add_function(wrap_pyfunction!(capabilities, module)?)?;
    module.add_function(wrap_pyfunction!(checksum, module)?)?;
    module.add_function(wrap_pyfunction!(crc32_py, module)?)?;
    module.add_function(wrap_pyfunction!(slugify, module)?)?;
    module.add_function(wrap_pyfunction!(word_count, module)?)?;
    module.add_function(wrap_pyfunction!(sum_squares, module)?)?;
    module.add_function(wrap_pyfunction!(compress, module)?)?;
    module.add_function(wrap_pyfunction!(decompress, module)?)?;
    module.add_function(wrap_pyfunction!(compress_lz, module)?)?;
    module.add_function(wrap_pyfunction!(decompress_lz, module)?)?;
    module.add_function(wrap_pyfunction!(dumps_json, module)?)?;
    module.add_function(wrap_pyfunction!(escape_json_string, module)?)?;
    module.add_function(wrap_pyfunction!(parse_csv, module)?)?;
    module.add_function(wrap_pyfunction!(html_escape, module)?)?;
    module.add_function(wrap_pyfunction!(url_encode, module)?)?;
    module.add_function(wrap_pyfunction!(url_decode, module)?)?;
    module.add_function(wrap_pyfunction!(base64_encode, module)?)?;
    module.add_function(wrap_pyfunction!(base64_decode, module)?)?;
    module.add_function(wrap_pyfunction!(cosine_similarity, module)?)?;
    module.add_function(wrap_pyfunction!(vector_top_k, module)?)?;
    module.add_function(wrap_pyfunction!(groupby_aggregate, module)?)?;
    module.add_function(wrap_pyfunction!(snapshot_file_count, module)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn checksum_matches_known_values() {
        assert_eq!(fnv1a64(b""), "cbf29ce484222325");
        assert_eq!(fnv1a64(b"spanstack"), fnv1a64(b"spanstack"));
        assert_ne!(fnv1a64(b"spanstack"), fnv1a64(b"Spanstack"));
    }

    #[test]
    fn crc32_known_values() {
        assert_eq!(crc32(b""), 0);
        assert_eq!(crc32(b"123456789"), 0xCBF4_3926);
        assert_eq!(crc32(b"spanstack"), crc32(b"spanstack"));
    }

    #[test]
    fn slugify_cases() {
        assert_eq!(
            slugify_text("Hello, Spanstack World!"),
            "hello-spanstack-world"
        );
        assert_eq!(slugify_text("  --Already--Slugged--  "), "already-slugged");
        assert_eq!(slugify_text(""), "");
        assert_eq!(slugify_text("Café au lait"), "cafe-au-lait");
        assert_eq!(slugify_text("Naïve façade señor"), "naive-facade-senor");
        assert_eq!(slugify_text("Zürich Ångström"), "zurich-angstrom");
        assert_eq!(slugify_text("e\u{301}clair"), "eclair");
    }

    #[test]
    fn words_and_squares() {
        assert_eq!(count_words("Build Anything. Connect Everything."), 4);
        assert_eq!(sum_of_squares(&[1.0, 2.0, 3.0]), 14.0);
    }

    #[test]
    fn cosine_and_top_k() {
        assert!((cosine(&[1.0, 0.0], &[1.0, 0.0]).unwrap() - 1.0).abs() < 1e-12);
        assert_eq!(cosine(&[0.0, 0.0], &[1.0, 1.0]).unwrap(), 0.0);
        assert!(cosine(&[1.0], &[1.0, 2.0]).is_err());
        let vectors = vec![vec![0.0, 1.0], vec![1.0, 0.0], vec![1.0, 1.0]];
        let top = top_k(&[1.0, 0.0], &vectors, 2).unwrap();
        assert_eq!(top[0].0, 1);
        assert_eq!(top[1].0, 2);
    }

    #[test]
    fn groupby_ops() {
        let keys = vec!["a".into(), "b".into(), "a".into()];
        let values = vec![1.0, 10.0, 3.0];
        assert_eq!(
            groupby(&keys, &values, "sum").unwrap(),
            vec![("a".to_string(), 4.0), ("b".to_string(), 10.0)]
        );
        assert_eq!(groupby(&keys, &values, "mean").unwrap()[0].1, 2.0);
        assert_eq!(groupby(&keys, &values, "count").unwrap()[0].1, 2.0);
        assert_eq!(groupby(&keys, &values, "max").unwrap()[0].1, 3.0);
        assert!(groupby(&keys, &values, "median").is_err());
        assert!(groupby(&keys, &[1.0], "sum").is_err());
    }
}
