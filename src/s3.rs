//! Path-style, single-bucket S3 transport. Retry ownership belongs to the executor.
use crate::store::*;
use aws_sdk_s3::{
    Client,
    config::{
        ConfigBag, Intercept, Region, RuntimeComponents,
        interceptors::BeforeDeserializationInterceptorContextRef, retry::RetryConfig,
    },
    error::{BoxError, SdkError},
};
use std::{
    sync::{
        Arc,
        atomic::{AtomicU16, Ordering},
    },
    time::Duration,
};

pub const MAX_READ: u64 = 1 << 20;
#[derive(Clone)]
pub struct S3Store {
    client: Client,
    #[cfg(target_os = "linux")]
    endpoint: String,
    bucket: String,
}

impl S3Store {
    pub async fn connect(bucket: String, region: String, endpoint: &url::Url) -> Self {
        let shared = aws_config::defaults(aws_config::BehaviorVersion::latest())
            .region(Region::new(region))
            .load()
            .await;
        let config = aws_sdk_s3::config::Builder::from(&shared)
            .endpoint_url(endpoint.as_str())
            .force_path_style(true)
            .retry_config(RetryConfig::disabled())
            .timeout_config(
                aws_sdk_s3::config::timeout::TimeoutConfig::builder()
                    .operation_timeout(Duration::from_secs(10))
                    .build(),
            )
            .build();
        Self {
            client: Client::from_conf(config),
            #[cfg(target_os = "linux")]
            endpoint: endpoint.to_string(),
            bucket,
        }
    }
    pub async fn preflight(&self) -> Result<()> {
        self.list(List {
            prefix: String::new(),
            delimiter: None,
            limit: 1,
            token: None,
        })
        .await
        .map(|_| ())
    }
}

fn error<E>(e: SdkError<E>) -> StoreError {
    use StoreError::*;
    match e.raw_response().map(|r| r.status().as_u16()) {
        Some(401 | 403) => Forbidden,
        Some(404) => NotFound,
        Some(412) => PreconditionFailed,
        Some(416) => InvalidRange,
        Some(429) => Throttled,
        Some(200..=299) => InvalidResponse,
        Some(status) => Service(status),
        None if matches!(e, SdkError::TimeoutError(_)) => Timeout,
        None => Transport,
    }
}

// GetObjectOutput omits the wire status. Never infer 206 from Content-Range.
#[derive(Clone, Default, Debug)]
struct Status(Arc<AtomicU16>);
impl Intercept for Status {
    fn name(&self) -> &'static str {
        "RangeStatus"
    }
    fn read_before_deserialization(
        &self,
        ctx: &BeforeDeserializationInterceptorContextRef<'_>,
        _: &RuntimeComponents,
        _: &mut ConfigBag,
    ) -> std::result::Result<(), BoxError> {
        self.0
            .store(ctx.response().status().as_u16(), Ordering::Relaxed);
        Ok(())
    }
}

fn length(value: Option<i64>) -> Result<u64> {
    value
        .and_then(|n| n.try_into().ok())
        .ok_or(StoreError::InvalidResponse)
}
impl ReadStore for S3Store {
    async fn list(&self, req: List) -> Result<Page> {
        let invalid = StoreError::InvalidResponse;
        if !(1..=1000).contains(&req.limit) {
            return Err(invalid);
        }
        crate::lab_event("LIST");
        let out = self
            .client
            .list_objects_v2()
            .bucket(&self.bucket)
            .prefix(req.prefix)
            .set_delimiter(req.delimiter)
            .set_continuation_token(req.token.clone())
            .max_keys(req.limit as i32)
            .send()
            .await
            .map_err(error)?;
        let truncated = out.is_truncated().ok_or(invalid)?;
        let next_token = out.next_continuation_token().map(str::to_owned);
        if truncated && (next_token.as_deref().is_none_or(str::is_empty) || next_token == req.token)
        {
            return Err(invalid);
        }
        let objects = out
            .contents()
            .iter()
            .map(|o| {
                Ok(Meta {
                    key: o.key().ok_or(invalid)?.to_owned(),
                    length: length(o.size())?,
                    etag: o.e_tag().map(str::to_owned),
                    modified: o
                        .last_modified()
                        .copied()
                        .map(TryInto::try_into)
                        .transpose()
                        .map_err(|_| invalid)?,
                })
            })
            .collect::<Result<_>>()?;
        let prefixes = out
            .common_prefixes()
            .iter()
            .map(|p| p.prefix().map(str::to_owned).ok_or(invalid))
            .collect::<Result<_>>()?;
        Ok(Page {
            objects,
            prefixes,
            truncated,
            next_token,
        })
    }
    async fn head(&self, key: &str) -> Result<Meta> {
        crate::lab_event("HEAD");
        let out = self
            .client
            .head_object()
            .bucket(&self.bucket)
            .key(key)
            .send()
            .await
            .map_err(error)?;
        Ok(Meta {
            key: key.to_owned(),
            length: length(out.content_length())?,
            etag: out.e_tag().map(str::to_owned),
            modified: out
                .last_modified()
                .copied()
                .map(TryInto::try_into)
                .transpose()
                .map_err(|_| StoreError::InvalidResponse)?,
        })
    }
    async fn range(&self, req: Range) -> Result<RangeReply> {
        self.bounded_range(req, MAX_READ).await
    }
}

impl S3Store {
    pub(crate) async fn bounded_range(&self, req: Range, limit: u64) -> Result<RangeReply> {
        let Range {
            key,
            start,
            end_inclusive: end,
            if_match,
        } = req;
        let size = end
            .checked_sub(start)
            .filter(|&n| n < limit)
            .ok_or(StoreError::InvalidRange)?
            + 1;
        if !crate::file::strong_tag(&if_match) {
            return Err(StoreError::InvalidRange);
        }
        let status = Status::default();
        crate::lab_event("GET");
        let mut out = self
            .client
            .get_object()
            .bucket(&self.bucket)
            .key(key)
            .if_match(&if_match)
            .range(format!("bytes={start}-{end}"))
            .customize()
            .interceptor(status.clone())
            .send()
            .await
            .map_err(error)?;
        let status = status.0.load(Ordering::Relaxed);
        let total = out
            .content_range()
            .and_then(|v| v.strip_prefix(&format!("bytes {start}-{end}/")))
            .and_then(|v| v.parse::<u64>().ok());
        if status != 206 || total.is_none_or(|n| n <= end) || length(out.content_length())? != size
        {
            return Err(StoreError::InvalidResponse);
        }
        if out.e_tag() != Some(if_match.as_str()) {
            return Err(StoreError::PreconditionFailed);
        }
        let mut body = Vec::with_capacity(size as usize);
        while let Some(chunk) = out.body.next().await {
            let chunk = chunk.map_err(|_| StoreError::Transport)?;
            if chunk.len() > size as usize - body.len() {
                return Err(StoreError::InvalidResponse);
            }
            body.extend_from_slice(&chunk)
        }
        if body.len() != size as usize {
            return Err(StoreError::InvalidResponse);
        }
        Ok(RangeReply {
            status,
            etag: out.e_tag,
            content_range: out.content_range,
            content_length: Some(size),
            body,
        })
    }
}

// Keep mutations outside ReadStore. All destinations require an explicit precondition.
#[cfg(target_os = "linux")]
fn put_deadline(bytes: usize) -> Duration {
    Duration::from_secs(10 + (bytes as u64).div_ceil(1 << 20))
}

#[cfg(all(test, target_os = "linux"))]
#[test]
fn put_deadline_rounds_up_each_started_mib() {
    for (size, seconds) in [
        (0, 10),
        (1, 11),
        (1 << 20, 11),
        ((1 << 20) + 1, 12),
        (64 << 20, 74),
    ] {
        assert_eq!(put_deadline(size), Duration::from_secs(seconds));
    }
}

#[cfg(target_os = "linux")]
impl S3Store {
    pub(crate) fn identity(&self) -> (&str, &str) {
        (&self.endpoint, &self.bucket)
    }
    // The alpha only supports unversioned buckets. Never probe by writing data.
    pub(crate) async fn check_unversioned(&self) -> Result<()> {
        let state = self
            .client
            .get_bucket_versioning()
            .bucket(&self.bucket)
            .send()
            .await
            .map_err(error)?;
        if state.status().is_some() {
            return Err(StoreError::Service(501));
        }
        Ok(())
    }
    // Retain a GET authorization check on truncation. A matching validator
    // yields no body. If the endpoint ignores it, use normal conditional staging.
    pub(crate) async fn can_skip_body(&self, key: &str, tag: &str) -> Result<bool> {
        if !crate::file::strong_tag(tag) {
            return Err(StoreError::InvalidResponse);
        }
        match self
            .client
            .get_object()
            .bucket(&self.bucket)
            .key(key)
            .if_none_match(tag)
            .range("bytes=0-0")
            .send()
            .await
        {
            Err(e) if e.raw_response().is_some_and(|r| r.status().as_u16() == 304) => Ok(true),
            Err(e) => Err(error(e)),
            Ok(_) => Ok(false),
        }
    }
    pub(crate) async fn put_version(
        &self,
        key: &str,
        tag: Option<&str>,
        data: Vec<u8>,
        #[cfg(feature = "lab-timing")] checksum: Option<String>,
    ) -> Result<String> {
        // Reserve the usual request allowance plus one second per started
        // MiB. Only this conditional PUT gets the larger deadline.
        let deadline = put_deadline(data.len());
        let request = self
            .client
            .put_object()
            .bucket(&self.bucket)
            .key(key)
            .body(data.into());
        let request = match tag {
            Some(t) if crate::file::strong_tag(t) => request.if_match(t),
            None => request.if_none_match("*"),
            _ => return Err(StoreError::InvalidResponse),
        };
        #[cfg(feature = "lab-timing")]
        let request = if self.endpoint.trim_end_matches('/') == "http://127.0.0.1:9080"
            && self.bucket.starts_with("rff-")
        {
            if checksum.is_some() {
                eprintln!("reuse PUT checksum");
            }
            request.set_checksum_sha256(checksum)
        } else {
            request
        };
        crate::lab_event("PUT");
        request
            .customize()
            .config_override(
                aws_sdk_s3::config::Builder::new().timeout_config(
                    aws_sdk_s3::config::timeout::TimeoutConfig::builder()
                        .operation_timeout(deadline)
                        .build(),
                ),
            )
            .send()
            .await
            .map_err(error)?
            .e_tag
            .filter(|t| crate::file::strong_tag(t))
            .ok_or(StoreError::InvalidResponse)
    }
    pub(crate) async fn delete_version(&self, key: &str, tag: &str) -> Result<()> {
        if !crate::file::strong_tag(tag) {
            return Err(StoreError::InvalidResponse);
        }
        self.client
            .delete_object()
            .bucket(&self.bucket)
            .key(key)
            .if_match(tag)
            .send()
            .await
            .map_err(error)?;
        Ok(())
    }
    pub(crate) async fn plain_version(&self, key: &str, tag: &str, len: u64) -> Result<()> {
        // Both operations are read-only. Drain both and keep HEAD error precedence.
        let (head, tags) = tokio::join!(self.check_head(key, tag, len), self.check_tags(key));
        head.and(tags)
    }
    async fn check_head(&self, key: &str, tag: &str, len: u64) -> Result<()> {
        let head = self
            .client
            .head_object()
            .bucket(&self.bucket)
            .key(key)
            .if_match(tag)
            .send()
            .await
            .map_err(error)?;
        if head.e_tag() != Some(tag) || length(head.content_length())? != len {
            return Err(StoreError::PreconditionFailed);
        }
        if head.metadata().is_some_and(|v| !v.is_empty())
            || head.version_id().is_some()
            || head.missing_meta().unwrap_or_default() != 0
            || head.content_language().is_some()
            || head.website_redirect_location().is_some()
            || head.expires_string().is_some()
            || head.object_lock_mode().is_some()
            || head.object_lock_retain_until_date().is_some()
            || head.object_lock_legal_hold_status().is_some()
            || head
                .storage_class()
                .is_some_and(|s| s.as_str() != "STANDARD")
            || head.sse_customer_algorithm().is_some()
            || head.replication_status().is_some()
            || head.restore().is_some()
            || head.archive_status().is_some()
            || head.content_encoding().is_some()
            || head.content_disposition().is_some()
            || head.cache_control().is_some()
            || head.server_side_encryption().is_some()
            || head
                .content_type()
                .is_some_and(|v| v != "application/octet-stream")
        {
            return Err(StoreError::Service(501));
        }
        Ok(())
    }
    async fn check_tags(&self, key: &str) -> Result<()> {
        let tags = self
            .client
            .get_object_tagging()
            .bucket(&self.bucket)
            .key(key)
            .send()
            .await
            .map_err(error)?;
        if !tags.tag_set().is_empty() {
            return Err(StoreError::Service(501));
        }
        Ok(())
    }
}

#[cfg(all(target_os = "linux", feature = "lab-multipart"))]
pub(crate) mod multipart;

#[cfg(all(test, target_os = "linux"))]
impl S3Store {
    pub(crate) fn fixture(addr: std::net::SocketAddr) -> Self {
        use aws_sdk_s3::config::{BehaviorVersion, Credentials};
        let endpoint = format!("http://{addr}");
        let config = aws_sdk_s3::config::Builder::new()
            .behavior_version(BehaviorVersion::latest())
            .credentials_provider(Credentials::new("test", "fixture", None, None, "loopback"))
            .region(Region::new("us-east-1"))
            .endpoint_url(&endpoint)
            .force_path_style(true)
            .retry_config(RetryConfig::disabled())
            .build();
        Self {
            client: Client::from_conf(config),
            endpoint,
            bucket: "fixture".into(),
        }
    }
}
