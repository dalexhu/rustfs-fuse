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
        let Range {
            key,
            start,
            end_inclusive: end,
            if_match,
        } = req;
        let size = end
            .checked_sub(start)
            .filter(|&n| n < MAX_READ)
            .ok_or(StoreError::InvalidRange)?
            + 1;
        if if_match.len() < 3
            || !if_match.starts_with('"')
            || !if_match.ends_with('"')
            || !if_match[1..if_match.len() - 1]
                .bytes()
                .all(|c| c.is_ascii_graphic() && c != b'"')
        {
            return Err(StoreError::InvalidRange);
        }
        let status = Status::default();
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
