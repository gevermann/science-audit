use axum::http::HeaderMap;
use std::{
    collections::HashMap,
    hash::{DefaultHasher, Hash, Hasher},
    sync::Mutex,
    time::Instant,
};

const SHARDS: usize = 16;
const MAX_KEYS_PER_SHARD: usize = 2048;

struct Bucket {
    tokens: f64,
    last_refill: Instant,
}

pub struct RateLimiter {
    shards: [Mutex<HashMap<String, Bucket>>; SHARDS],
    burst: f64,
    refill_per_sec: f64,
    enabled: bool,
}

impl RateLimiter {
    pub fn new(burst: f64, refill_per_sec: f64, enabled: bool) -> Self {
        Self {
            shards: std::array::from_fn(|_| Mutex::new(HashMap::new())),
            burst,
            refill_per_sec,
            enabled,
        }
    }

    /// Returns `Ok(())` if allowed, or `Err(retry_after_secs)` if rate-limited.
    pub fn check(&self, key: &str, cost: f64) -> Result<(), u64> {
        if !self.enabled {
            return Ok(());
        }
        let mut hasher = DefaultHasher::new();
        key.hash(&mut hasher);
        let idx = (hasher.finish() as usize) % SHARDS;
        let now = Instant::now();
        let mut shard = self.shards[idx].lock().unwrap_or_else(|e| e.into_inner());

        if shard.len() >= MAX_KEYS_PER_SHARD && !shard.contains_key(key) {
            // Drop entries idle for > 60s first.
            shard.retain(|_, b| now.duration_since(b.last_refill).as_secs() < 60);
            if shard.len() >= MAX_KEYS_PER_SHARD {
                let drop_n = shard.len() / 3 + 1;
                let keys: Vec<String> = shard.keys().take(drop_n).cloned().collect();
                for k in keys {
                    shard.remove(&k);
                }
            }
        }

        let entry = shard.entry(key.to_owned()).or_insert_with(|| Bucket {
            tokens: self.burst,
            last_refill: now,
        });
        let elapsed = now.duration_since(entry.last_refill).as_secs_f64();
        if elapsed > 0.0 {
            entry.tokens = (entry.tokens + elapsed * self.refill_per_sec).min(self.burst);
            entry.last_refill = now;
        }
        if entry.tokens >= cost {
            entry.tokens -= cost;
            Ok(())
        } else {
            let needed = (cost - entry.tokens) / self.refill_per_sec.max(0.1);
            Err(needed.ceil().max(1.0) as u64)
        }
    }
}

/// Extract the real client IP from trusted proxy headers.
/// - Direct Cloud Run (GFE): `X-Forwarded-For` appends `<client_ip>` -> `trusted_hops = 1`
/// - Global External ALB -> Cloud Run: ALB appends `<client_ip>, <lb_ip>` -> `trusted_hops = 2`
/// - Cloudflare -> origin: `CF-Connecting-IP` is authoritative if present.
pub fn extract_client_ip(headers: &HeaderMap, trusted_hops: usize) -> String {
    if let Some(cf) = headers
        .get("cf-connecting-ip")
        .and_then(|v| v.to_str().ok())
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        return cf.to_owned();
    }
    if let Some(xff) = headers.get("x-forwarded-for").and_then(|v| v.to_str().ok()) {
        let parts: Vec<&str> = xff
            .split(',')
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .collect();
        if !parts.is_empty() {
            let hops = trusted_hops.max(1);
            let idx = parts.len().saturating_sub(hops);
            return parts[idx].to_owned();
        }
    }
    "unknown".to_owned()
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::HeaderValue;

    #[test]
    fn enforces_burst_and_allows_when_disabled() {
        let rl = RateLimiter::new(3.0, 0.5, true);
        assert!(rl.check("1.2.3.4", 1.0).is_ok());
        assert!(rl.check("1.2.3.4", 1.0).is_ok());
        assert!(rl.check("1.2.3.4", 1.0).is_ok());
        assert!(rl.check("1.2.3.4", 1.0).is_err());
        // Different IP is unaffected.
        assert!(rl.check("5.6.7.8", 1.0).is_ok());

        let disabled = RateLimiter::new(1.0, 0.1, false);
        for _ in 0..10 {
            assert!(disabled.check("1.2.3.4", 1.0).is_ok());
        }
    }

    #[test]
    fn extracts_client_ip_for_direct_and_alb_hops() {
        let mut h = HeaderMap::new();
        h.insert(
            "x-forwarded-for",
            HeaderValue::from_static("9.9.9.9, 203.0.113.5, 34.111.1.1"),
        );
        // Behind Global ALB (2 hops appended: client + LB):
        assert_eq!(extract_client_ip(&h, 2), "203.0.113.5");
        // Direct Cloud Run (1 hop appended):
        let mut h2 = HeaderMap::new();
        h2.insert(
            "x-forwarded-for",
            HeaderValue::from_static("9.9.9.9, 203.0.113.5"),
        );
        assert_eq!(extract_client_ip(&h2, 1), "203.0.113.5");
    }
}
