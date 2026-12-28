use rustfs_fuse::{
    executor::{Executor, Failure},
    store::{Result, StoreError},
};
use std::{
    future::pending,
    sync::{
        Arc,
        atomic::{AtomicUsize, Ordering},
    },
    time::Duration,
};
use tokio::{
    runtime::Handle,
    sync::{mpsc, oneshot},
    time::Instant,
};

fn deadline() -> Instant {
    Instant::now() + Duration::from_secs(10)
}

#[tokio::test(start_paused = true)]
async fn queue_deadline_rejection_and_reuse() {
    let ex = Executor::new(Handle::current(), 1, 1);
    let (tx, mut rx) = mpsc::unbounded_channel();
    let reply = || {
        let tx = tx.clone();
        move |v| tx.send(v).unwrap()
    };
    let token = ex.submit(deadline(), pending::<Result<()>>, reply());
    tokio::task::yield_now().await;
    ex.submit(
        Instant::now() + Duration::from_secs(1),
        || async { panic!("expired queued task ran") },
        reply(),
    );
    ex.submit(deadline(), || async { Ok(()) }, reply());
    assert_eq!(rx.try_recv(), Ok(Err(Failure::Busy)));
    assert_eq!(
        rx.recv().await,
        Some(Err(Failure::Store(StoreError::Timeout)))
    );
    token.cancel();
    assert_eq!(rx.recv().await, Some(Err(Failure::Cancelled)));
    ex.submit(deadline(), || async { Ok(()) }, reply());
    assert_eq!(rx.recv().await, Some(Ok(())));
    ex.shutdown().await;
    drop(tx);
    assert!(rx.recv().await.is_none());
}

#[tokio::test(start_paused = true)]
async fn retry_budget() {
    let ex = Executor::new(Handle::current(), 1, 0);
    for (error, attempts) in [
        (StoreError::Service(503), 2),
        (StoreError::Throttled, 2),
        (StoreError::Transport, 2),
        (StoreError::Forbidden, 1),
        (StoreError::PreconditionFailed, 1),
    ] {
        let count = Arc::new(AtomicUsize::new(0));
        let calls = count.clone();
        let (tx, rx) = oneshot::channel();
        ex.submit(
            deadline(),
            move || {
                calls.fetch_add(1, Ordering::Relaxed);
                async move { Err::<(), _>(error) }
            },
            move |out| tx.send(out).unwrap(),
        );
        assert_eq!(rx.await.unwrap(), Err(Failure::Store(error)));
        assert_eq!(count.load(Ordering::Relaxed), attempts);
    }
    let (tx, rx) = oneshot::channel();
    ex.submit(
        Instant::now() + Duration::from_millis(5),
        || async { Err::<(), _>(StoreError::Transport) },
        move |v| tx.send(v).unwrap(),
    );
    assert_eq!(rx.await.unwrap(), Err(Failure::Store(StoreError::Timeout)));
    ex.shutdown().await;
}

#[tokio::test]
async fn panic_and_shutdown_reply_exactly_once() {
    let ex = Executor::new(Handle::current(), 1, 1);
    let (tx, mut rx) = mpsc::unbounded_channel();
    let reply = || {
        let tx = tx.clone();
        move |v| tx.send(v).unwrap()
    };
    ex.submit(
        deadline(),
        || async { panic!("injected task failure") },
        reply(),
    );
    assert_eq!(rx.recv().await, Some(Err(Failure::Aborted)));
    ex.submit(deadline(), pending::<Result<()>>, reply());
    tokio::task::yield_now().await;
    ex.submit(
        deadline(),
        || async { panic!("queued task started during shutdown") },
        reply(),
    );
    ex.shutdown().await;
    drop(tx);
    for _ in 0..2 {
        assert_eq!(rx.recv().await, Some(Err(Failure::Cancelled)))
    }
    assert!(rx.recv().await.is_none());
}

#[tokio::test]
async fn stalled_socket_times_out_and_closes() {
    use tokio::{
        io::AsyncReadExt,
        net::{TcpListener, TcpStream},
    };
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let ex = Executor::new(Handle::current(), 1, 0);
    let (tx, rx) = oneshot::channel();
    ex.submit(
        Instant::now() + Duration::from_millis(500),
        move || async move {
            let mut client = TcpStream::connect(addr).await.unwrap();
            client.read_u8().await.map_err(|_| StoreError::Transport)
        },
        move |v| tx.send(v).unwrap(),
    );
    let (mut peer, _) = tokio::time::timeout(Duration::from_secs(2), listener.accept())
        .await
        .unwrap()
        .unwrap();
    assert_eq!(rx.await.unwrap(), Err(Failure::Store(StoreError::Timeout)));
    ex.shutdown().await;
    let eof = tokio::time::timeout(Duration::from_secs(1), peer.read(&mut [0]))
        .await
        .unwrap()
        .unwrap();
    assert_eq!(eof, 0);
}
