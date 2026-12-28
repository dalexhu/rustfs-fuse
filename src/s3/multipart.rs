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

impl S3Store {
    pub(crate) fn lab_copy_enabled(&self, key: &str) -> bool {
        self.endpoint.trim_end_matches('/') == "http://127.0.0.1:9080"
            && self.bucket.starts_with("rff-")
            && std::env::var("RUSTFS_FUSE_LAB_COPY").as_deref() == Ok("w17")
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
            for (i, chunk) in bytes.chunks(PART).enumerate() {
                let number = (i + 1) as i32;
                let etag = if changes.0 & (1 << i) != 0 {
                    valid(
                        self.client
                            .upload_part()
                            .bucket(&self.bucket)
                            .key(key)
                            .upload_id(&uid)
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
                            .upload_id(&uid)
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
                completed.push(
                    CompletedPart::builder()
                        .part_number(number)
                        .e_tag(&etag)
                        .build(),
                );
                state.parts.push(etag);
                checkpoint(&state)?;
            }
            self.plain_version(key, base, bytes.len() as u64).await?;
            state.step = Step::Completing;
            checkpoint(&state)?;
            attempted = true;
            valid(
                self.client
                    .complete_multipart_upload()
                    .bucket(&self.bucket)
                    .key(key)
                    .upload_id(&uid)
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
