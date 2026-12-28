//! Read-only storage boundary. Backends retain wire metadata for validation.
use std::{future::Future, time::SystemTime};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct List {
    pub prefix: String,
    pub delimiter: Option<String>,
    pub token: Option<String>,
    pub limit: u16,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Meta {
    pub key: String,
    pub length: u64,
    pub etag: Option<String>,
    pub modified: Option<SystemTime>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Page {
    pub objects: Vec<Meta>,
    pub prefixes: Vec<String>,
    pub truncated: bool,
    pub next_token: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Range {
    pub key: String,
    pub start: u64,
    pub end_inclusive: u64,
    /// Quoted strong entity tag obtained at open time.
    pub if_match: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RangeReply {
    pub status: u16,
    pub etag: Option<String>,
    pub content_range: Option<String>,
    pub content_length: Option<u64>,
    pub body: Vec<u8>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StoreError {
    NotFound,
    Forbidden,
    PreconditionFailed,
    InvalidRange,
    Timeout,
    Throttled,
    Transport,
    InvalidResponse,
    Service(u16),
}
pub type Result<T> = std::result::Result<T, StoreError>;

/// One store is bound to one bucket. Transport implementations must bound response sizes.
pub trait ReadStore: Send + Sync {
    fn list(&self, request: List) -> impl Future<Output = Result<Page>> + Send;
    fn head(&self, key: &str) -> impl Future<Output = Result<Meta>> + Send;
    fn range(&self, request: Range) -> impl Future<Output = Result<RangeReply>> + Send;
}
