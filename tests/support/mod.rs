use rustfs_fuse::store::*;
use std::{collections::VecDeque, sync::Mutex, time::Duration};

#[derive(Debug, PartialEq)]
pub enum Request {
    List(List),
    Head(String),
    Range(Range),
}
pub enum Reply {
    List(Result<Page>),
    Head(Result<Meta>),
    Range(Result<RangeReply>),
}
#[derive(Default)]
pub struct Script {
    steps: Mutex<VecDeque<(Duration, Reply)>>,
    pub requests: Mutex<Vec<Request>>,
}
impl Script {
    pub fn push(&self, delay: Duration, reply: Reply) {
        self.steps.lock().unwrap().push_back((delay, reply));
    }
    async fn next(&self, req: Request) -> Reply {
        self.requests.lock().unwrap().push(req);
        let (delay, reply) = self
            .steps
            .lock()
            .unwrap()
            .pop_front()
            .expect("unexpected request");
        if !delay.is_zero() {
            tokio::time::sleep(delay).await
        }
        reply
    }
}
impl ReadStore for Script {
    async fn list(&self, request: List) -> Result<Page> {
        let Reply::List(result) = self.next(Request::List(request)).await else {
            panic!("expected LIST")
        };
        result
    }
    async fn head(&self, key: &str) -> Result<Meta> {
        let Reply::Head(result) = self.next(Request::Head(key.to_owned())).await else {
            panic!("expected HEAD")
        };
        result
    }
    async fn range(&self, request: Range) -> Result<RangeReply> {
        let Reply::Range(result) = self.next(Request::Range(request)).await else {
            panic!("expected GET")
        };
        result
    }
}
