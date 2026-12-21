//! Spanstack file-watching utilities.
//!
//! Phase 1 provides polling-friendly directory snapshots and diffs, which
//! the future unified dev server (Milestone 5) will use for reloads. An
//! OS-event backend (inotify/FSEvents/ReadDirectoryChanges) is planned; the
//! snapshot/diff API here is the stable surface it will feed.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::time::SystemTime;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FileState {
    pub size: u64,
    pub modified: Option<SystemTime>,
}

pub type Snapshot = BTreeMap<PathBuf, FileState>;

#[derive(Debug, Default, PartialEq, Eq)]
pub struct Changes {
    pub created: Vec<PathBuf>,
    pub modified: Vec<PathBuf>,
    pub deleted: Vec<PathBuf>,
}

impl Changes {
    pub fn is_empty(&self) -> bool {
        self.created.is_empty() && self.modified.is_empty() && self.deleted.is_empty()
    }
}

/// Recursively snapshot a directory (files only). Unreadable entries are
/// skipped rather than failing the whole snapshot.
pub fn snapshot_dir(root: &Path) -> Snapshot {
    let mut snapshot = Snapshot::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let Ok(entries) = std::fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            let Ok(metadata) = entry.metadata() else {
                continue;
            };
            if metadata.is_dir() {
                stack.push(path);
            } else if metadata.is_file() {
                snapshot.insert(
                    path,
                    FileState {
                        size: metadata.len(),
                        modified: metadata.modified().ok(),
                    },
                );
            }
        }
    }
    snapshot
}

/// Diff two snapshots into created / modified / deleted path lists.
pub fn diff_snapshots(before: &Snapshot, after: &Snapshot) -> Changes {
    let mut changes = Changes::default();
    for (path, state) in after {
        match before.get(path) {
            None => changes.created.push(path.clone()),
            Some(old) if old != state => changes.modified.push(path.clone()),
            Some(_) => {}
        }
    }
    for path in before.keys() {
        if !after.contains_key(path) {
            changes.deleted.push(path.clone());
        }
    }
    changes
}

#[cfg(test)]
mod tests {
    use super::*;

    fn state(size: u64) -> FileState {
        FileState {
            size,
            modified: None,
        }
    }

    #[test]
    fn diff_detects_created_modified_deleted() {
        let mut before = Snapshot::new();
        before.insert(PathBuf::from("a.txt"), state(1));
        before.insert(PathBuf::from("b.txt"), state(2));
        let mut after = Snapshot::new();
        after.insert(PathBuf::from("a.txt"), state(10));
        after.insert(PathBuf::from("c.txt"), state(3));

        let changes = diff_snapshots(&before, &after);
        assert_eq!(changes.created, vec![PathBuf::from("c.txt")]);
        assert_eq!(changes.modified, vec![PathBuf::from("a.txt")]);
        assert_eq!(changes.deleted, vec![PathBuf::from("b.txt")]);
        assert!(!changes.is_empty());
        assert!(diff_snapshots(&after, &after).is_empty());
    }

    #[test]
    fn snapshot_reads_real_directory() {
        let dir =
            std::env::temp_dir().join(format!("spanstack-watcher-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("sub")).unwrap();
        std::fs::write(dir.join("one.txt"), b"hello").unwrap();
        std::fs::write(dir.join("sub/two.txt"), b"world!").unwrap();

        let snapshot = snapshot_dir(&dir);
        assert_eq!(snapshot.len(), 2);
        assert_eq!(snapshot[&dir.join("one.txt")].size, 5);
        assert_eq!(snapshot[&dir.join("sub/two.txt")].size, 6);

        std::fs::remove_dir_all(&dir).unwrap();
    }
}
