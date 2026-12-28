//! Bounded admission for synchronous FUSE callbacks. No locks across network I/O.
use crate::store::{Result, StoreError};
use std::{future::Future, sync::Arc, time::Duration};
use tokio::{
    runtime::Handle,
    sync::Semaphore,
    time::{Instant, sleep, timeout_at},
};
use tokio_util::{sync::CancellationToken, task::TaskTracker};

#[derive(Debug, PartialEq, Eq)]
pub enum Failure {
    Busy,
    Cancelled,
    Aborted,
    Store(StoreError),
}

pub type Outcome<T> = std::result::Result<T, Failure>;
type Callback<T> = Box<dyn FnOnce(Outcome<T>) + Send>;

struct Reply<T>(Option<Callback<T>>);
impl<T> Reply<T> {
    fn finish(mut self, outcome: Outcome<T>) {
        if let Some(send) = self.0.take() {
            send(outcome)
        }
    }
}
impl<T> Drop for Reply<T> {
    fn drop(&mut self) {
        if let Some(send) = self.0.take() {
            send(Err(Failure::Aborted))
        }
    }
}

pub struct Executor {
    runtime: Handle,
    admission: Arc<Semaphore>,
    running: Arc<Semaphore>,
    stop: CancellationToken,
    tasks: TaskTracker,
}

impl Executor {
    pub fn new(runtime: Handle, workers: usize, queue: usize) -> Self {
        assert!(workers > 0 && queue <= Semaphore::MAX_PERMITS - workers);
        Self {
            runtime,
            admission: Arc::new(Semaphore::new(workers + queue)),
            running: Arc::new(Semaphore::new(workers)),
            stop: CancellationToken::new(),
            tasks: TaskTracker::new(),
        }
    }

    /// Submit one idempotent store operation. Dropping the token does not cancel it.
    /// Callbacks may run inline on rejection and must never block.
    pub fn submit<T, F, Fut>(
        &self,
        deadline: Instant,
        mut operation: F,
        send: impl FnOnce(Outcome<T>) + Send + 'static,
    ) -> CancellationToken
    where
        F: FnMut() -> Fut + Send + 'static,
        Fut: Future<Output = Result<T>> + Send + 'static,
        T: Send + 'static,
    {
        let cancel = self.stop.child_token();
        let reply = Reply(Some(Box::new(send)));
        let Ok(slot) = self.admission.clone().try_acquire_owned() else {
            reply.finish(Err(Failure::Busy));
            return cancel;
        };
        let running = self.running.clone();
        let token = cancel.clone();
        let work = async move {
            let run = async {
                let _permit = running.acquire().await.map_err(|_| Failure::Cancelled)?;
                if Instant::now() >= deadline {
                    return Err(Failure::Store(StoreError::Timeout));
                }
                match operation().await {
                    Err(
                        StoreError::Transport
                        | StoreError::Throttled
                        | StoreError::Timeout
                        | StoreError::Service(500 | 502 | 503 | 504),
                    ) => {
                        sleep(Duration::from_millis(50)).await;
                        if Instant::now() >= deadline {
                            return Err(Failure::Store(StoreError::Timeout));
                        }
                        operation().await.map_err(Failure::Store)
                    }
                    other => other.map_err(Failure::Store),
                }
            };
            let result = tokio::select! {
                biased;
                _ = token.cancelled() => Err(Failure::Cancelled),
                out = timeout_at(deadline, run) => out.unwrap_or(Err(Failure::Store(StoreError::Timeout))),
            };
            drop(slot);
            reply.finish(result);
        };
        self.tasks.spawn_on(work, &self.runtime);
        cancel
    }

    #[cfg(target_os = "linux")]
    pub(crate) fn active_count(&self) -> usize {
        self.tasks.len()
    }
    /// Consuming self prevents admission racing with the drain.
    pub async fn shutdown(self) {
        self.stop.cancel();
        self.tasks.close();
        self.tasks.wait().await;
    }
}
impl Drop for Executor {
    fn drop(&mut self) {
        self.stop.cancel()
    }
}
