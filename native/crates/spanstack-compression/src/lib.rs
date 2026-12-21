//! Spanstack compression utilities.
//!
//! Phase 1 ships a small, exact run-length encoding (RLE): the output is a
//! sequence of `(count: u8, byte)` pairs with `count` in `1..=255`. The
//! Python fallback in `spanstack_runtime` implements identical semantics, so
//! data compressed by one side decompresses on the other. General-purpose
//! codecs (zstd/gzip) are planned for later milestones.

use std::fmt;

#[derive(Debug, PartialEq, Eq)]
pub enum CompressionError {
    /// RLE data must have an even length.
    OddLength(usize),
}

impl fmt::Display for CompressionError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            CompressionError::OddLength(len) => {
                write!(f, "invalid RLE data: odd length {len}")
            }
        }
    }
}

impl std::error::Error for CompressionError {}

/// Compress `data` with run-length encoding.
pub fn compress_rle(data: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(data.len() / 2 + 2);
    let mut index = 0;
    while index < data.len() {
        let byte = data[index];
        let mut run: usize = 1;
        while index + run < data.len() && data[index + run] == byte && run < 255 {
            run += 1;
        }
        out.push(run as u8);
        out.push(byte);
        index += run;
    }
    out
}

/// Decompress data produced by [`compress_rle`].
pub fn decompress_rle(data: &[u8]) -> Result<Vec<u8>, CompressionError> {
    if !data.len().is_multiple_of(2) {
        return Err(CompressionError::OddLength(data.len()));
    }
    let mut out = Vec::new();
    for pair in data.as_chunks::<2>().0 {
        out.extend(std::iter::repeat_n(pair[1], pair[0] as usize));
    }
    Ok(out)
}

/// Ratio of compressed to original size (1.0 when input is empty).
pub fn compression_ratio(original: &[u8], compressed: &[u8]) -> f64 {
    if original.is_empty() {
        return 1.0;
    }
    compressed.len() as f64 / original.len() as f64
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip() {
        let data = b"aaaaabbbbbbbbbbbccccc";
        let compressed = compress_rle(data);
        assert_eq!(compressed, vec![5, b'a', 11, b'b', 5, b'c']);
        assert_eq!(decompress_rle(&compressed).unwrap(), data);
    }

    #[test]
    fn empty_and_long_runs() {
        assert!(compress_rle(b"").is_empty());
        let data = vec![7u8; 600];
        let compressed = compress_rle(&data);
        assert_eq!(compressed.len(), 6); // 255 + 255 + 90
        assert_eq!(decompress_rle(&compressed).unwrap(), data);
    }

    #[test]
    fn rejects_odd_length() {
        assert_eq!(decompress_rle(&[1]), Err(CompressionError::OddLength(1)));
    }

    #[test]
    fn ratio() {
        assert!(compression_ratio(b"aaaaaaaa", &[8, b'a']) < 0.5);
        assert_eq!(compression_ratio(b"", b""), 1.0);
    }
}

// ---------------------------------------------------------------------------
// LZ77 (Milestone 10): simple greedy hash-table compressor.
//
// Wire format, a token stream:
//   0x00 <len:u16le> <len literal bytes>          literal run
//   0x01 <offset:u16le> <len:u16le>               back-reference
//                                                 (offset 1..=65535, len 3..=258)
// The Python fallback in `spanstack_runtime` implements the identical greedy
// algorithm (last occurrence of each 3-byte sequence), so both sides emit
// byte-identical output for the same input.
// ---------------------------------------------------------------------------

use std::collections::HashMap;

pub const LZ_MAX_MATCH: usize = 258;
pub const LZ_MIN_MATCH: usize = 3;
pub const LZ_MAX_OFFSET: usize = 65535;

#[derive(Debug, PartialEq, Eq)]
pub enum LzError {
    Truncated,
    BadTag(u8),
    BadOffset(usize),
}

impl fmt::Display for LzError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            LzError::Truncated => write!(f, "invalid LZ data: truncated"),
            LzError::BadTag(tag) => write!(f, "invalid LZ data: bad tag {tag}"),
            LzError::BadOffset(off) => write!(f, "invalid LZ data: bad offset {off}"),
        }
    }
}

impl std::error::Error for LzError {}

fn flush_literals(out: &mut Vec<u8>, literals: &[u8]) {
    let mut rest = literals;
    while !rest.is_empty() {
        let take = rest.len().min(65535);
        out.push(0);
        out.extend_from_slice(&(take as u16).to_le_bytes());
        out.extend_from_slice(&rest[..take]);
        rest = &rest[take..];
    }
}

pub fn compress_lz(data: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut table: HashMap<[u8; 3], usize> = HashMap::new();
    let mut literal_start = 0usize;
    let mut i = 0usize;
    while i + LZ_MIN_MATCH <= data.len() {
        let key = [data[i], data[i + 1], data[i + 2]];
        let candidate = table.insert(key, i);
        if let Some(pos) = candidate {
            let offset = i - pos;
            if (1..=LZ_MAX_OFFSET).contains(&offset) {
                let mut len = LZ_MIN_MATCH;
                while len < LZ_MAX_MATCH && i + len < data.len() && data[pos + len] == data[i + len]
                {
                    len += 1;
                }
                flush_literals(&mut out, &data[literal_start..i]);
                out.push(1);
                out.extend_from_slice(&(offset as u16).to_le_bytes());
                out.extend_from_slice(&(len as u16).to_le_bytes());
                // Index the last position inside the match so following
                // matches can anchor near it (mirrors the Python fallback).
                let anchor = i + len - 1;
                if anchor + LZ_MIN_MATCH <= data.len() {
                    table.insert([data[anchor], data[anchor + 1], data[anchor + 2]], anchor);
                }
                i += len;
                literal_start = i;
                continue;
            }
        }
        i += 1;
    }
    flush_literals(&mut out, &data[literal_start..]);
    out
}

pub fn decompress_lz(data: &[u8]) -> Result<Vec<u8>, LzError> {
    let mut out: Vec<u8> = Vec::new();
    let mut i = 0usize;
    while i < data.len() {
        let tag = data[i];
        i += 1;
        match tag {
            0 => {
                if i + 2 > data.len() {
                    return Err(LzError::Truncated);
                }
                let len = u16::from_le_bytes([data[i], data[i + 1]]) as usize;
                i += 2;
                if i + len > data.len() {
                    return Err(LzError::Truncated);
                }
                out.extend_from_slice(&data[i..i + len]);
                i += len;
            }
            1 => {
                if i + 4 > data.len() {
                    return Err(LzError::Truncated);
                }
                let offset = u16::from_le_bytes([data[i], data[i + 1]]) as usize;
                let len = u16::from_le_bytes([data[i + 2], data[i + 3]]) as usize;
                i += 4;
                if offset == 0 || offset > out.len() {
                    return Err(LzError::BadOffset(offset));
                }
                let start = out.len() - offset;
                for k in 0..len {
                    let byte = out[start + k];
                    out.push(byte);
                }
            }
            other => return Err(LzError::BadTag(other)),
        }
    }
    Ok(out)
}

#[cfg(test)]
mod lz_tests {
    use super::*;

    #[test]
    fn lz_round_trip_and_ratio() {
        let data = b"the quick brown fox jumps over the lazy dog. the quick brown fox runs.";
        let compressed = compress_lz(data);
        assert!(compressed.len() < data.len());
        assert_eq!(decompress_lz(&compressed).unwrap(), data);
        assert_eq!(decompress_lz(&compress_lz(b"")).unwrap(), b"");
        let runs = vec![b'a'; 1000];
        assert!(compress_lz(&runs).len() < 40);
        assert_eq!(decompress_lz(&compress_lz(&runs)).unwrap(), runs);
        let randomish: Vec<u8> = (0..500u32).map(|n| (n * 37 % 251) as u8).collect();
        assert_eq!(decompress_lz(&compress_lz(&randomish)).unwrap(), randomish);
    }

    #[test]
    fn lz_rejects_corrupt() {
        assert_eq!(decompress_lz(&[9]), Err(LzError::BadTag(9)));
        assert_eq!(decompress_lz(&[0, 5]), Err(LzError::Truncated));
        assert_eq!(decompress_lz(&[1, 5, 0, 3, 0]), Err(LzError::BadOffset(5)));
    }
}
