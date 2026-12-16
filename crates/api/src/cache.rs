use bytes::Bytes;
use std::{
    collections::HashMap,
    sync::RwLock,
    time::{Duration, Instant},
};

struct Entry {
    bytes: Bytes,
    expires: Instant,
}

pub struct TtlCache {
    entries: RwLock<HashMap<String, Entry>>,
    max_entries: usize,
}

impl TtlCache {
    pub fn new(max_entries: usize) -> Self {
        Self {
            entries: RwLock::new(HashMap::new()),
            max_entries,
        }
    }

    pub fn get(&self, key: &str) -> Option<Bytes> {
        let now = Instant::now();
        let guard = self.entries.read().ok()?;
        let entry = guard.get(key)?;
        if entry.expires > now {
            Some(entry.bytes.clone())
        } else {
            None
        }
    }

    pub fn insert(&self, key: String, bytes: Bytes, ttl: Duration) {
        let now = Instant::now();
        if let Ok(mut guard) = self.entries.write() {
            if guard.len() >= self.max_entries {
                guard.retain(|_, v| v.expires > now);
                if guard.len() >= self.max_entries {
                    let remove_n = guard.len() / 3 + 1;
                    let keys: Vec<String> = guard.keys().take(remove_n).cloned().collect();
                    for k in keys {
                        guard.remove(&k);
                    }
                }
            }
            guard.insert(
                key,
                Entry {
                    bytes,
                    expires: now + ttl,
                },
            );
        }
    }
}
