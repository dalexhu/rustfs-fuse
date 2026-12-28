//! Lab-only multipart replacement. Never retry an uncertain completion.
use super::{S3Store, error};
use crate::{file::strong_tag, store::StoreError};
use aws_sdk_s3::types::{CompletedMultipartUpload, CompletedPart};
use serde::{Deserialize, Serialize};

pub(crate) const PART: usize = 8 << 20;

#[derive(Default, Clone, Copy)]
pub(crate) struct Changes(u8);

impl Changes {
    pub(crate) fn mark(&mut self, start: usize, len: usize) {
        if len != 0 {
            for index in start / PART..=(start + len - 1) / PART {
                self.0 |= 1 << index;
            }
        }
    }
    pub(crate) fn invalidate(&mut self) {
        self.0 = u8::MAX;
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

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Progress {
    pub step: Step,
    upload_id: Option<String>,
    parts: Vec<String>,
    dirty_mask: u8,
}

type Result<T> = std::result::Result<T, StoreError>;

fn valid(value: Option<String>) -> Result<String> {
    value
        .filter(|v| strong_tag(v))
        .ok_or(StoreError::InvalidResponse)
}

// Drain the complete batch before checking errors. Aborting an upload with
// outstanding requests can race the server. Preserve the journal's ordered
// prefix even when responses arrive out of order. Never submit a later batch
// after a failed part or local checkpoint.
async fn send_batches<F: Future<Output = Result<String>>>(
    count: usize,
    width: usize,
    send: impl Fn(usize) -> F,
    mut record: impl FnMut(usize, String) -> Result<()>,
) -> Result<()> {
    for first in (0..count).step_by(width) {
        let pending = (first..count.min(first + width)).map(&send);
        let results = futures_util::future::join_all(pending).await;
        for (offset, result) in results.into_iter().enumerate() {
            record(first + offset, result?)?;
        }
    }
    Ok(())
}

impl S3Store {
    pub(crate) fn lab_copy_enabled(&self, key: &str) -> bool {
        self.endpoint.trim_end_matches('/') == "http://127.0.0.1:9080"
            && self.bucket.starts_with("rff-")
            && matches!(
                std::env::var("RUSTFS_FUSE_LAB_COPY").as_deref(),
                Ok("w17" | "w17-parallel")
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
        bytes: &[u8],
        changes: Changes,
        mut checkpoint: impl FnMut(&Progress) -> Result<()>,
    ) -> Result<String> {
        if !self.lab_copy_enabled(key) || !strong_tag(base) || !changes.eligible(bytes.len()) {
            return Err(StoreError::InvalidResponse);
        }
        let mut state = Progress {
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
            let width = if std::env::var("RUSTFS_FUSE_LAB_COPY").as_deref() == Ok("w17-parallel") {
                4
            } else {
                1
            };
            let uid = &uid;
            send_batches(
                bytes.len().div_ceil(PART),
                width,
                |i| async move {
                    let chunk = &bytes[i * PART..bytes.len().min((i + 1) * PART)];
                    let number = (i + 1) as i32;
                    let etag = if changes.0 & (1 << i) != 0 {
                        valid(
                            self.client
                                .upload_part()
                                .bucket(&self.bucket)
                                .key(key)
                                .upload_id(uid)
                                .part_number(number)
                                .body(chunk.to_vec().into())
                                .send()
                                .await
                                .map_err(error)?
                                .e_tag,
                        )?
                    } else {
                        let start = i * PART;
                        let end = start + chunk.len() - 1;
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
                    checkpoint(&state)
                },
            )
            .await?;
            self.plain_version(key, base, bytes.len() as u64).await?;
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
                4,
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
