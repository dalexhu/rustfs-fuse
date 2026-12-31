//! Lab-only multipart replacement. Never retry an uncertain completion.
use super::{S3Store, error};
use crate::{file::strong_tag, store::StoreError};
use aws_sdk_s3::types::{CompletedMultipartUpload, CompletedPart};
use serde::{Deserialize, Serialize};

pub(crate) const PART: usize = 8 << 20;

#[derive(Default, Clone, Copy)]
pub(crate) struct Changes(u8, Option<(usize, usize)>);

impl Changes {
    pub(crate) fn mark(&mut self, start: usize, len: usize) {
        if len != 0 {
            let (lo, hi) = self.1.unwrap_or((start, start + len));
            self.1 = Some((lo.min(start), hi.max(start + len)));
            for index in start / PART..=(start + len - 1) / PART {
                self.0 |= 1 << index;
            }
        }
    }
    pub(crate) fn invalidate(&mut self) {
        self.0 = u8::MAX;
    }
    // Keep the original dirty mask for recovery. Only reuse source bytes
    // outside the complete interval of every accepted write.
    pub(crate) fn ranges(
        self,
        size: usize,
        compact: bool,
        minimal: bool,
    ) -> Vec<(usize, usize, bool)> {
        self.plan(size, compact, minimal, 5 << 20)
    }
    pub(crate) fn transfer(
        self,
        size: usize,
        compact: bool,
        minimal: bool,
    ) -> Vec<(usize, usize, bool)> {
        if compact
            && minimal
            && std::env::var("RFF_ALIGN_PART").as_deref() == Ok("tail")
            && let Some(plan) = self.tail_plan(size)
        {
            return plan;
        }
        if compact
            && minimal
            && std::env::var("RFF_ALIGN_PART").as_deref() == Ok("interior")
            && let Some(plan) = self.interior_plan(size)
        {
            return plan;
        }
        if minimal && std::env::var("RFF_ALIGN_PART").as_deref() == Ok("8") {
            self.plan(size, compact, minimal, PART)
        } else {
            self.ranges(size, compact, minimal)
        }
    }
    // The shifted 5 MiB window normally ends at the final dirty byte.
    // Round both copy boundaries to MiB without widening the upload.
    fn interior_plan(self, size: usize) -> Option<Vec<(usize, usize, bool)>> {
        const UNIT: usize = 1 << 20;
        const WIDTH: usize = 5 * UNIT;
        let (lo, hi) = self.1?;
        if !(4 * PART..=8 * PART).contains(&size)
            || self.0.count_ones() != 1
            || lo >= hi
            || hi > size
            || hi <= lo / PART * PART + WIDTH
        {
            return None;
        }
        let end = hi.div_ceil(UNIT) * UNIT;
        let start = end - WIDTH;
        (start >= WIDTH && start <= lo && end <= size - WIDTH)
            .then(|| vec![(0, start, false), (start, end, true), (end, size, false)])
    }

    // End-anchor only when it removes a suffix without enlarging the upload.
    // Truncation and disjoint dirty blocks invalidate the single-block mask.
    fn tail_plan(self, size: usize) -> Option<Vec<(usize, usize, bool)>> {
        if !(4 * PART..=8 * PART).contains(&size)
            || !size.is_multiple_of(PART)
            || self.0.count_ones() != 1
        {
            return None;
        }
        let (lo, hi) = self.1?;
        let start = size - (5 << 20);
        (lo >= start && lo < hi && hi <= size).then(|| vec![(0, start, false), (start, size, true)])
    }
    fn plan(
        self,
        size: usize,
        compact: bool,
        minimal: bool,
        window: usize,
    ) -> Vec<(usize, usize, bool)> {
        let max_copy = if minimal { 64 << 20 } else { 24 << 20 };
        let mut ranges = Vec::new();
        if compact
            && size >= 4 * PART
            && self.0.count_ones() == 1
            && let Some((lo, hi)) = self.1
        {
            let grid = lo / PART * PART;
            let start = if hi > grid + window {
                (hi - window).max(window)
            } else {
                grid
            };
            let end = (start + window).min(size);
            if start <= lo && hi <= end {
                let clean = |a: usize, b: usize| {
                    let count = (b - a).div_ceil(max_copy);
                    (0..count).map(move |i| {
                        (
                            a + (b - a) * i / count,
                            a + (b - a) * (i + 1) / count,
                            false,
                        )
                    })
                };
                ranges.extend(clean(0, start));
                ranges.push((start, end, true));
                ranges.extend(clean(end, size));
                return ranges;
            }
        }
        (0..size.div_ceil(PART))
            .map(|i| (i * PART, ((i + 1) * PART).min(size), self.0 & (1 << i) != 0))
            .collect()
    }
    pub(crate) fn eligible(self, size: usize) -> bool {
        let count = size.div_ceil(PART);
        count > 1 && count <= 8 && self.0 != 0 && u32::from(self.0) < (1 << count) - 1
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Step {
    Starting,
    Parts,
    Completing,
    Aborting,
    Aborted,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub(crate) struct Progress {
    pub step: Step,
    upload_id: Option<String>,
    parts: Vec<String>,
    dirty_mask: u8,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    ranges: Option<Vec<(usize, usize, bool)>>,
}

type Result<T> = std::result::Result<T, StoreError>;

fn valid(value: Option<String>) -> Result<String> {
    value
        .filter(|v| strong_tag(v))
        .ok_or(StoreError::InvalidResponse)
}

#[derive(Default)]
pub(crate) struct Policy(std::collections::BTreeMap<(usize, u32), History>);

#[derive(Default)]
struct History {
    recent: [std::collections::VecDeque<u128>; 2],
    saves: usize,
}

pub(crate) struct Decision {
    class: (usize, u32),
    pub(crate) copy: bool,
    start: std::time::Instant,
}

impl Policy {
    pub(crate) fn choose(&self, size: usize, changes: Changes) -> Option<Decision> {
        if size < 4 * PART || !changes.eligible(size) {
            return None;
        }
        let parts = size.div_ceil(PART);
        let dirty: usize = (0..parts)
            .filter(|i| changes.0 & (1 << i) != 0)
            .map(|i| PART.min(size - i * PART))
            .sum();
        if dirty * 4 > size {
            return None;
        }
        let class = (parts, changes.0.count_ones());
        let copy = self.0.get(&class).is_some_and(History::prefer_copy);
        Some(Decision {
            class,
            copy,
            start: std::time::Instant::now(),
        })
    }

    pub(crate) fn record(&mut self, decision: Decision) {
        let ns = decision.start.elapsed().as_nanos();
        self.0
            .entry(decision.class)
            .or_default()
            .record(decision.copy, ns);
        if std::env::var("RFF_SMART_TRACE").as_deref() == Ok("1") {
            eprintln!("smart {} {}", decision.copy, ns);
        }
    }
}

impl History {
    fn record(&mut self, copy: bool, ns: u128) {
        let samples = &mut self.recent[usize::from(copy)];
        if samples.len() == 5 {
            samples.pop_front();
        }
        samples.push_back(ns);
        self.saves += 1;
    }
    fn prefer_copy(&self) -> bool {
        if self.saves < 6 {
            return self.saves % 2 == 1;
        }
        fn median(samples: &std::collections::VecDeque<u128>) -> u128 {
            let mut sorted: Vec<_> = samples.iter().copied().collect();
            sorted.sort_unstable();
            sorted[sorted.len() / 2]
        }
        // Re-evaluate on every save. Avoid periodic probes on the fsync path.
        median(&self.recent[1]) * 100 < median(&self.recent[0]) * 95
    }
}

#[test]
fn policy_bounds_and_latency_shift() {
    let mut policy = Policy::default();
    assert!(policy.choose(3 * PART, Changes(1, None)).is_none());
    assert!(policy.choose(4 * PART, Changes(3, None)).is_none());
    assert!(policy.choose(4 * PART + 1, Changes(17, None)).is_none());
    assert!(policy.choose(6 * PART + 1, Changes(65, None)).is_some());
    for i in 0..6 {
        let d = policy.choose(8 * PART, Changes(1, None)).unwrap();
        assert_eq!(d.copy, i % 2 == 1);
        policy
            .0
            .entry(d.class)
            .or_default()
            .record(d.copy, if d.copy { 95 } else { 100 });
    }
    assert!(!policy.choose(8 * PART, Changes(1, None)).unwrap().copy);
    let h = policy.0.get_mut(&(8, 1)).unwrap();
    for _ in 0..10 {
        h.record(false, 100);
        assert!(!h.prefer_copy());
    }
    h.record(false, 150);
    assert!(!h.prefer_copy());
    h.record(false, 150);
    assert!(!h.prefer_copy());
    h.record(false, 150);
    assert!(h.prefer_copy());
    for _ in 0..5 {
        h.record(true, 200);
    }
    assert!(!h.prefer_copy());
    assert_eq!(h.recent[0].len(), 5);
}

#[derive(Clone, Copy)]
enum Schedule {
    Fixed(usize),
    CopyFirst,
    Adaptive(u8),
}

// One controller per upload. Never train on dirty uploads or reuse a
// different object's timings. A reduction limits admission, not live work.
struct Window {
    limit: usize,
    best_us: u64,
}

impl Window {
    fn new() -> Self {
        Self {
            limit: 4,
            best_us: u64::MAX,
        }
    }

    fn observe(&mut self, us: u64) {
        self.best_us = self.best_us.min(us);
        if us > 120_000 || us > self.best_us.saturating_mul(2) {
            self.limit = (self.limit / 2).max(1);
        } else if us <= 80_000 && us <= self.best_us.saturating_add(self.best_us / 2) {
            self.limit = (self.limit + 1).min(6);
        }
    }
}

async fn adaptive<F: Future<Output = Result<String>>>(
    count: usize,
    dirty: u8,
    send: impl Fn(usize) -> F,
    mut record: impl FnMut(usize, String) -> Result<()>,
) -> Result<()> {
    use futures_util::{StreamExt, stream::FuturesUnordered};
    let mut active = FuturesUnordered::new();
    let mut window = Window::new();
    // After a decrease, only requests admitted under the smaller limit
    // may adjust it. Older responses still drain and checkpoint normally.
    let mut feedback_from = 0;
    let mut ready = vec![None; count];
    let (mut next, mut saved, mut uploads) = (0, 0, 0);
    let mut trace = Vec::with_capacity(count);
    let mut failure = None;
    let mut journal_ok = true;
    let is_upload = |i: usize| dirty & (1 << i) != 0;
    loop {
        while failure.is_none() && next < count && active.len() < window.limit {
            let i = next;
            if is_upload(i) {
                if uploads == 4 {
                    break;
                }
                uploads += 1;
            }
            let request = send(i);
            active.push(async move {
                let start = tokio::time::Instant::now();
                let result = request.await;
                (i, result, start.elapsed().as_micros() as u64)
            });
            next += 1;
        }
        let Some((i, result, us)) = active.next().await else {
            break;
        };
        if is_upload(i) {
            uploads -= 1;
        }
        match result {
            Ok(tag) => {
                if !is_upload(i) && i >= feedback_from {
                    let before = window.limit;
                    window.observe(us);
                    if window.limit < before {
                        feedback_from = next;
                    }
                }
                ready[i] = Some(tag);
            }
            Err(e) => {
                failure.get_or_insert(e);
            }
        }
        trace.push((i, us, window.limit, active.len() + 1));
        // After a failure drain already admitted requests. Persist only a
        // contiguous prefix and never attempt a failed local checkpoint twice.
        while journal_ok && saved < count {
            let Some(tag) = ready[saved].take() else {
                break;
            };
            if let Err(e) = record(saved, tag) {
                journal_ok = false;
                failure.get_or_insert(e);
                break;
            }
            saved += 1;
        }
    }
    if let Some(e) = failure {
        return Err(e);
    }
    if saved != count {
        return Err(StoreError::InvalidResponse);
    }
    if std::env::var("RFF_WINDOW_TRACE").as_deref() == Ok("1") {
        eprintln!(
            "window {}",
            serde_json::to_string(&trace).map_err(|_| StoreError::InvalidResponse)?
        );
    }
    Ok(())
}

// Drain the complete batch before checking errors. Aborting an upload with
// outstanding requests can race the server. Preserve the journal's ordered
// prefix even when responses arrive out of order. Never submit a later batch
// after a failed part or local checkpoint.
async fn send_batches<F: Future<Output = Result<String>>>(
    count: usize,
    schedule: Schedule,
    send: impl Fn(usize) -> F,
    mut record: impl FnMut(usize, String) -> Result<()>,
) -> Result<()> {
    let width = match schedule {
        Schedule::Fixed(width) => width,
        Schedule::CopyFirst => {
            // Compact prefix, dirty window, suffix. Admit the upload when
            // either copy frees a slot. Always drain before aborting.
            if count != 3 {
                return Err(StoreError::InvalidResponse);
            }
            let mut prefix = std::pin::pin!(send(0));
            let mut suffix = std::pin::pin!(send(2));
            let (first, done, other) = tokio::select! {
                value=&mut prefix => (0,value,suffix),
                value=&mut suffix => (2,value,prefix),
            };
            let tag = match done {
                Ok(tag) => tag,
                Err(err) => {
                    let _ = other.await;
                    return Err(err);
                }
            };
            let (remaining, dirty) = tokio::join!(other, send(1));
            let second = remaining?;
            let (left, right) = if first == 0 {
                (tag, second)
            } else {
                (second, tag)
            };
            record(0, left)?;
            record(1, dirty?)?;
            return record(2, right);
        }
        Schedule::Adaptive(dirty) => return adaptive(count, dirty, send, record).await,
    };
    for first in (0..count).step_by(width) {
        let pending = (first..count.min(first + width)).map(&send);
        let results = futures_util::future::join_all(pending).await;
        for (offset, result) in results.into_iter().enumerate() {
            record(first + offset, result?)?;
        }
    }
    Ok(())
}

pub(crate) struct Payload<'a> {
    pub bytes: &'a [u8],
    pub offset: usize,
    pub size: usize,
}

impl Payload<'_> {
    fn part(&self, start: usize, end: usize) -> Result<&[u8]> {
        let lo = start
            .checked_sub(self.offset)
            .ok_or(StoreError::InvalidResponse)?;
        let hi = end
            .checked_sub(self.offset)
            .ok_or(StoreError::InvalidResponse)?;
        self.bytes.get(lo..hi).ok_or(StoreError::InvalidResponse)
    }
}

impl S3Store {
    pub(crate) fn lab_copy_enabled(&self, key: &str) -> bool {
        self.endpoint.trim_end_matches('/') == "http://127.0.0.1:9080"
            && self.bucket.starts_with("rff-")
            && matches!(
                std::env::var("RUSTFS_FUSE_LAB_COPY").as_deref(),
                Ok("w17"
                    | "w17-parallel"
                    | "w17-adaptive"
                    | "w17-smart"
                    | "w17-compact"
                    | "w17-minimal"
                    | "w17-wave"
                    | "w17-dsync")
            )
            && !key.is_empty()
            && key
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b))
    }

    pub(crate) async fn replace_parts(
        &self,
        key: &str,
        base: &str,
        source: Payload<'_>,
        changes: Changes,
        mut checkpoint: impl FnMut(&Progress) -> Result<()>,
    ) -> Result<String> {
        if !self.lab_copy_enabled(key) || !strong_tag(base) || !changes.eligible(source.size) {
            return Err(StoreError::InvalidResponse);
        }
        let mode = std::env::var("RUSTFS_FUSE_LAB_COPY");
        let wave = matches!(mode.as_deref(), Ok("w17-wave" | "w17-dsync"));
        let minimal = wave || mode.as_deref() == Ok("w17-minimal");
        let compact = minimal || mode.as_deref() == Ok("w17-compact");
        let ranges = changes.transfer(source.size, compact, minimal);
        // Validate every upload window before starting any multipart mutation.
        for &(lo, hi, dirty) in &ranges {
            if dirty {
                source.part(lo, hi)?;
            }
        }
        let mut state = Progress {
            ranges: compact.then(|| ranges.clone()),
            step: Step::Starting,
            upload_id: None,
            parts: vec![],
            dirty_mask: changes.0,
        };
        checkpoint(&state)?;
        let uid = self
            .client
            .create_multipart_upload()
            .content_type("application/octet-stream")
            .bucket(&self.bucket)
            .key(key)
            .send()
            .await
            .map_err(error)?
            .upload_id
            .filter(|v| !v.is_empty())
            .ok_or(StoreError::InvalidResponse)?;
        state.upload_id = Some(uid.clone());
        state.step = Step::Parts;
        let mut attempted = false;
        let result = async {
            checkpoint(&state)?;
            let mut completed = Vec::new();
            let schedule = match std::env::var("RUSTFS_FUSE_LAB_COPY").as_deref() {
                Ok("w17-dsync") if std::env::var("RFF_COPY_FIRST").as_deref()==Ok("1")
                && matches!(ranges.as_slice(), [(_,_,false), (lo, hi,true), (_,_,false)] if hi-lo==5<<20)
                => Schedule::CopyFirst,
                Ok("w17-adaptive") => Schedule::Adaptive(changes.0),
                Ok(
                    "w17-parallel" | "w17-smart" | "w17-compact" | "w17-minimal" | "w17-wave"
                    | "w17-dsync",
                ) => Schedule::Fixed(4),
                _ => Schedule::Fixed(1),
            };
            let uid = &uid;
            let ranges = &ranges;
            let source = &source;
            send_batches(
                ranges.len(),
                schedule,
                |i| async move {
                    let (start, stop, upload) = ranges[i];

                    let number = (i + 1) as i32;
                    let etag = if upload {
                        valid(
                            self.client
                                .upload_part()
                                .bucket(&self.bucket)
                                .key(key)
                                .upload_id(uid)
                                .part_number(number)
                                .body(source.part(start, stop)?.to_vec().into())
                                .send()
                                .await
                                .map_err(error)?
                                .e_tag,
                        )?
                    } else {
                        let end = stop - 1;
                        valid(
                            self.client
                                .upload_part_copy()
                                .bucket(&self.bucket)
                                .key(key)
                                .upload_id(uid)
                                .part_number(number)
                                .copy_source(format!("{}/{key}", self.bucket))
                                .copy_source_if_match(base)
                                .copy_source_range(format!("bytes={start}-{end}"))
                                .send()
                                .await
                                .map_err(error)?
                                .copy_part_result
                                .and_then(|r| r.e_tag),
                        )?
                    };
                    Ok(etag)
                },
                |i, etag| {
                    let number = (i + 1) as i32;
                    completed.push(
                        CompletedPart::builder()
                            .part_number(number)
                            .e_tag(&etag)
                            .build(),
                    );
                    state.parts.push(etag);
                    // All requests in this batch have drained. Publish one ordered
                    // checkpoint before the next batch or the completion guard.
                    if !wave || (i + 1) % 4 == 0 || i + 1 == ranges.len() {
                        checkpoint(&state)?;
                    }
                    Ok(())
                },
            )
            .await?;
            self.plain_version(key, base, source.size as u64).await?;
            state.step = Step::Completing;
            checkpoint(&state)?;
            attempted = true;
            valid(
                self.client
                    .complete_multipart_upload()
                    .bucket(&self.bucket)
                    .key(key)
                    .upload_id(uid)
                    .if_match(base)
                    .multipart_upload(
                        CompletedMultipartUpload::builder()
                            .set_parts(Some(completed))
                            .build(),
                    )
                    .send()
                    .await
                    .map_err(error)?
                    .e_tag,
            )
        }
        .await;
        // This upload belongs to us. Only abort before Complete or on a definitive 412.
        if result.is_err() && (!attempted || result == Err(StoreError::PreconditionFailed)) {
            state.step = Step::Aborting;
            let _ = checkpoint(&state);
            if self
                .client
                .abort_multipart_upload()
                .bucket(&self.bucket)
                .key(key)
                .upload_id(&uid)
                .send()
                .await
                .is_ok()
            {
                state.step = Step::Aborted;
                let _ = checkpoint(&state);
            }
        }
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test(start_paused = true)]
    async fn drains_in_order_and_stops_on_failure() {
        use std::{cell::Cell, time::Duration};
        for failure in ["none", "remote", "checkpoint"] {
            let active = Cell::new(0);
            let peak = Cell::new(0);
            let done = Cell::new(0);
            let mut order = vec![];
            let result = send_batches(
                7,
                Schedule::Fixed(4),
                |i| {
                    let (active, peak, done) = (&active, &peak, &done);
                    async move {
                        active.set(active.get() + 1);
                        peak.set(peak.get().max(active.get()));
                        tokio::time::sleep(Duration::from_millis(10 - i as u64)).await;
                        active.set(active.get() - 1);
                        done.set(done.get() + 1);
                        if i == 1 && failure == "remote" {
                            return Err(StoreError::PreconditionFailed);
                        }
                        Ok(i.to_string())
                    }
                },
                |i, tag| {
                    assert_eq!(active.get(), 0);
                    assert_eq!(tag, i.to_string());
                    if i == 1 && failure == "checkpoint" {
                        return Err(StoreError::InvalidResponse);
                    }
                    order.push(i);
                    Ok(())
                },
            )
            .await;
            assert_eq!(peak.get(), 4);
            assert_eq!(active.get(), 0);
            assert_eq!(result.is_ok(), failure == "none");
            assert_eq!(done.get(), if failure == "none" { 7 } else { 4 });
            assert_eq!(
                order,
                if failure == "none" {
                    (0..7).collect::<Vec<_>>()
                } else {
                    vec![0]
                }
            );
        }
    }

    #[tokio::test(start_paused = true)]
    async fn slow_copies_stop_admission_without_cancelling_active_parts() {
        use std::{cell::Cell, time::Duration};
        let started = Cell::new(0);
        let ended = Cell::new(0);
        adaptive(
            8,
            128,
            |i| {
                if i >= 4 {
                    assert!(ended.get() >= i - 1);
                    if i >= 6 {
                        assert_eq!(ended.get(), i);
                    }
                }
                started.set(started.get() + 1);
                let ended = &ended;
                async move {
                    tokio::time::sleep(Duration::from_millis(150)).await;
                    ended.set(ended.get() + 1);
                    Ok(i.to_string())
                }
            },
            |_, _| Ok(()),
        )
        .await
        .unwrap();
        assert_eq!((started.get(), ended.get()), (8, 8));
    }

    #[test]
    fn cap_and_backoff() {
        let mut w = Window::new();
        for (us, limit) in [
            (40000, 5),
            (60000, 6),
            (40000, 6),
            (80000, 6),
            (80001, 3),
            (120001, 1),
            (40000, 2),
        ] {
            w.observe(us);
            assert_eq!(w.limit, limit);
        }
    }

    #[tokio::test(start_paused = true)]
    async fn adaptive_orders_drains_and_limits_buffers() {
        use std::{cell::Cell, time::Duration};
        for failure in ["remote", "checkpoint", "none", "dirty"] {
            let active = Cell::new(0);
            let peak = Cell::new(0);
            let sent = Cell::new(0);
            let mut order = vec![];
            let dirty = if failure == "dirty" { 254 } else { 1 };
            let result = adaptive(
                8,
                dirty,
                |i| {
                    let (active, peak, sent) = (&active, &peak, &sent);
                    sent.set(sent.get() + 1);
                    async move {
                        active.set(active.get() + 1);
                        peak.set(peak.get().max(active.get()));
                        tokio::time::sleep(Duration::from_millis(if i == 1 {
                            1
                        } else {
                            20 - i as u64
                        }))
                        .await;
                        active.set(active.get() - 1);
                        if failure == "remote" && i == 1 {
                            return Err(StoreError::PreconditionFailed);
                        }
                        Ok(i.to_string())
                    }
                },
                |i, tag| {
                    if failure == "checkpoint" && i == 1 {
                        return Err(StoreError::InvalidResponse);
                    }
                    assert_eq!(tag, i.to_string());
                    order.push(i);
                    Ok(())
                },
            )
            .await;
            assert_eq!(active.get(), 0);
            if failure == "remote" || failure == "checkpoint" {
                assert!(result.is_err());
                assert_eq!(order, vec![0]);
                if failure == "remote" {
                    assert_eq!(sent.get(), 4);
                }
            } else {
                result.unwrap();
                assert_eq!(order, (0..8).collect::<Vec<_>>());
                assert!(peak.get() <= if failure == "dirty" { 5 } else { 6 });
                if failure == "none" {
                    assert!(peak.get() > 4);
                }
            }
        }
    }

    #[tokio::test(start_paused = true)]
    async fn two_slots_drain_and_record_in_order() {
        use std::cell::RefCell;
        for fast in [0, 2] {
            for fail in [None, Some(fast), Some(2 - fast), Some(1)] {
                let events = RefCell::new(Vec::new());
                let mut saved = Vec::new();
                let result =
                    send_batches(
                        3,
                        Schedule::CopyFirst,
                        |i| {
                            let events = &events;
                            async move {
                                events.borrow_mut().push(i);
                                tokio::time::sleep(std::time::Duration::from_millis(
                                    if i == fast { 1 } else { 10 },
                                ))
                                .await;
                                events.borrow_mut().push(10 + i);
                                if Some(i) == fail {
                                    Err(StoreError::InvalidResponse)
                                } else {
                                    Ok(i.to_string())
                                }
                            }
                        },
                        |i, tag| {
                            assert_eq!(tag, i.to_string());
                            saved.push(i);
                            Ok(())
                        },
                    )
                    .await;
                let history = events.into_inner();
                assert_eq!(history[2], 10 + fast);
                assert!(history.contains(&10) && history.contains(&12));
                assert_eq!(history.contains(&1), fail != Some(fast));
                assert_eq!(result.is_ok(), fail.is_none());
                if fail.is_none() {
                    assert_eq!(saved, [0, 1, 2]);
                }
            }
        }
    }

    #[test]
    fn upload_window_never_substitutes_missing_bytes() {
        let data = Payload {
            bytes: b"abc",
            offset: 10,
            size: 30,
        };
        assert_eq!(data.part(10, 13).unwrap(), b"abc");
        assert!(data.part(9, 11).is_err());
        assert!(data.part(12, 14).is_err());
    }

    #[test]
    fn interior_window_never_misses_a_dirty_byte() {
        let m = 1 << 20;
        let size = 8 * PART;
        for part in 1..7 {
            for delta in [5 * m, 5 * m + 1, 6 * m - 1, PART - 1] {
                let pos = part * PART + delta;
                let mut changes = Changes::default();
                changes.mark(pos, 1);
                let plan = changes.interior_plan(size).unwrap();
                let (start, end, dirty) = plan[1];
                assert!(dirty && start <= pos && pos < end);
                assert_eq!((start % m, end % m, end - start), (0, 0, 5 * m));
                assert_eq!(plan[0], (0, start, false));
                assert_eq!(plan[2], (end, size, false));
                changes.mark(part * PART, 1);
                assert!(changes.interior_plan(size).is_none());
            }
        }
        for offset in [0, PART + 1, size - 1] {
            let mut changes = Changes::default();
            changes.mark(offset, 1);
            assert!(changes.interior_plan(size).is_none());
        }
    }

    #[test]
    fn tail_window_covers_only_safe_edits() {
        for size in [4 * PART, 8 * PART] {
            let start = size - (5 << 20);
            let mut edits = Changes::default();
            edits.mark(start, 1);
            edits.mark(size - 1, 1);
            assert_eq!(
                edits.tail_plan(size),
                Some(vec![(0, start, false), (start, size, true)])
            );
            assert!(edits.tail_plan(size - 1).is_none());
            edits.mark(start - 1, 1);
            assert!(edits.tail_plan(size).is_none());
            let mut changed = Changes::default();
            changed.mark(size - 10, 1);
            changed.invalidate();
            assert!(changed.tail_plan(size).is_none());
        }
    }

    #[test]
    fn aligned_window_covers_dirty_edges() {
        for block in 0..8 {
            for byte in [0, PART - 1] {
                let mut changes = Changes::default();
                changes.mark(block * PART + byte, 1);
                let plan = changes.plan(8 * PART, true, true, PART);
                assert_eq!(plan.len(), 2 + usize::from(block > 0 && block < 7));
                assert!(plan.contains(&(block * PART, (block + 1) * PART, true)));
                assert_eq!(plan.iter().map(|p| p.1 - p.0).sum::<usize>(), 8 * PART);
            }
        }
    }
    #[test]
    fn compact_ranges_preserve_all_changes() {
        for size in [4 * PART, 5 * PART + 1, 8 * PART] {
            for pos in [0, (5 << 20) - 1, 5 << 20, PART - 1, PART, size - 1] {
                let mut changes = Changes::default();
                changes.mark(pos, 1);
                let plan = changes.ranges(size, true, false);
                let uploaded: usize = plan.iter().filter(|x| x.2).map(|x| x.1 - x.0).sum();
                assert!(uploaded <= 5 << 20);
                let minimal = changes.ranges(size, true, true);
                assert!(minimal.len() <= 3);
                assert_eq!(minimal.iter().find(|x| x.2), plan.iter().find(|x| x.2));
                assert_eq!(minimal.iter().map(|x| x.1 - x.0).sum::<usize>(), size);
                let mut touched = vec![pos];
                for extra in [pos, 0, size - 1] {
                    touched.push(extra);
                    changes.mark(extra, 1);
                    let plan = changes.ranges(size, true, false);
                    let mut next = 0;
                    for &(lo, hi, upload) in &plan {
                        assert_eq!(next, lo);
                        assert!(hi > lo && hi <= size && (hi == size || hi - lo >= 5 << 20));
                        if !upload {
                            assert!(touched.iter().all(|i| !(lo..hi).contains(i)));
                        }
                        next = hi;
                    }
                    assert_eq!(next, size);
                }
            }
        }
    }

    #[test]
    fn dirty_boundaries() {
        let mut c = Changes::default();
        assert!(!c.eligible(2 * PART));
        c.mark(PART - 1, 2);
        assert_eq!(c.0, 3);
        assert!(!c.eligible(2 * PART));
        assert!(c.eligible(2 * PART + 1));
        c.mark(8 * PART - 1, 1);
        assert_eq!(c.0, 131);
        assert!(c.eligible(8 * PART));
        c.invalidate();
        assert!(!c.eligible(8 * PART));
    }
}
