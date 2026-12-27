//! Exclusion for the experimental publisher on a cooperating local filesystem.
//! One reservation per canonical root lives as long as the process's graph
//! handles and their read pins. The chain keeps its existing admission rules.

#[cfg(any(test, feature = "dst"))]
use crate::catalog_format::requires_exclusion;
use crate::error::Result;
use std::future::Future;

#[derive(Default)]
pub struct CollectionAccess {
    #[cfg(any(test, feature = "dst"))]
    local: std::sync::OnceLock<std::sync::Arc<local::Reservation>>,
}

impl CollectionAccess {
    /// Bind before opening a graph, and before returning a newly created one.
    pub fn admit(&self, root: &str) -> Result<()> {
        #[cfg(any(test, feature = "dst"))]
        if requires_exclusion(root) {
            let identity = crate::storage::write_queue_root_identity(root)?;
            let path = std::path::Path::new(&identity);
            if path.is_absolute() && self.local.get().is_none() {
                // Concurrent opens can share the winner's reservation.
                let _ = self
                    .local
                    .set(std::sync::Arc::new(local::Reservation::new(path)?));
            }
        }
        let _ = root;
        Ok(())
    }

    #[cfg(any(test, feature = "dst"))]
    pub(crate) fn require_local(&self, root: &str) -> Result<()> {
        let identity = crate::storage::write_queue_root_identity(root)?;
        if self
            .local
            .get()
            .is_none_or(|reservation| !reservation.is_for(&identity))
        {
            return Err(crate::error::OmniError::manifest_conflict(
                "cleanup waits for the graph log's retention guard on a cooperating local filesystem",
            ));
        }
        Ok(())
    }

    /// Own all the process gates until the complete sweep has settled.
    pub async fn sweep<T>(
        &self,
        root: &str,
        gates: impl Send + 'static,
        work: impl Future<Output = Result<T>>,
    ) -> Result<T> {
        #[cfg(any(test, feature = "dst"))]
        if requires_exclusion(root) {
            self.require_local(root)?;
            let reservation = self.local.get().expect("local reservation checked");
            return reservation.exclusive()?.run(gates, work).await;
        }
        let _ = root;
        let _gates = gates;
        work.await
    }
}

#[cfg(any(test, feature = "dst"))]
mod local {
    use std::fs::{File, TryLockError};
    use std::path::{Path, PathBuf};
    use std::sync::{Arc, Mutex};

    use crate::error::{OmniError, Result};

    fn lock_error(error: TryLockError) -> OmniError {
        match error {
            TryLockError::WouldBlock => OmniError::manifest_conflict(
                "graph cleanup requires exclusive access across processes",
            ),
            TryLockError::Error(error) => error.into(),
        }
    }

    pub(super) struct Reservation {
        root: PathBuf,
        directory: File,
        recovery: Mutex<Option<File>>,
    }

    pub(super) struct Exclusive {
        reservation: Arc<Reservation>,
        collector: Option<File>,
        promoted: bool,
    }

    impl Reservation {
        pub(super) fn new(root: &Path) -> Result<Self> {
            let directory = File::open(root)?;
            directory.try_lock_shared().map_err(lock_error)?;
            Ok(Self {
                root: root.to_owned(),
                directory,
                recovery: Mutex::new(None),
            })
        }

        pub(super) fn is_for(&self, identity: &str) -> bool {
            self.root == Path::new(identity)
        }

        pub(super) fn exclusive(self: &Arc<Self>) -> Result<Exclusive> {
            // Only one process may withdraw its readers at a time. If
            // restoration failed, reuse the lock that still protects them.
            let mut recovery = self.recovery.lock().expect("reservation poisoned");
            let collector = match recovery.take() {
                Some(held) => held,
                None => {
                    let file = File::open(self.root.join("__manifest"))?;
                    file.try_lock().map_err(lock_error)?;
                    file
                }
            };
            // A fork can keep the descriptor alive through exec. Closing our
            // copy would leave the old lock held during the transition.
            if let Err(error) = self.directory.unlock() {
                *recovery = Some(collector);
                return Err(error.into());
            }
            drop(recovery);
            let mut window = Exclusive {
                reservation: Arc::clone(self),
                collector: Some(collector),
                promoted: false,
            };
            self.directory.try_lock().map_err(lock_error)?;
            window.promoted = true;
            Ok(window)
        }
    }

    impl Exclusive {
        // Dropping a local delete future does not cancel the blocking unlink
        // it submitted. Give this sweep its own blocking pool. Its owner
        // holds both sets of gates through pool shutdown, even on cancellation
        // or an error partway through a buffered delete stream.
        pub(super) async fn run<T>(
            self,
            gates: impl Send + 'static,
            work: impl std::future::Future<Output = Result<T>>,
        ) -> Result<T> {
            let (ready, started) = tokio::sync::oneshot::channel();
            let (finish, finished) = tokio::sync::oneshot::channel::<()>();
            let owner = tokio::task::spawn_blocking(move || -> Result<()> {
                let _held = (self, gates);
                let io = tokio::runtime::Builder::new_current_thread()
                    .enable_all()
                    .build()?;
                if ready.send(io.handle().clone()).is_ok() {
                    let _ = io.block_on(finished);
                }
                Ok(())
            });
            let result = if let Ok(handle) = started.await {
                // Poll on the caller so its task-local state and borrowed
                // graph view remain in scope. Route spawned I/O to the pool.
                let mut work = std::pin::pin!(work);
                std::future::poll_fn(|cx| {
                    let _entered = handle.enter();
                    work.as_mut().poll(cx)
                })
                .await
            } else {
                Err(OmniError::manifest_internal(
                    "cleanup I/O owner did not start",
                ))
            };
            drop(finish);
            owner.await.map_err(|error| {
                OmniError::manifest_internal(format!("cleanup I/O owner failed: {error}"))
            })??;
            result
        }
    }

    impl Drop for Exclusive {
        fn drop(&mut self) {
            let directory = &self.reservation.directory;
            let collector = self.collector.take().expect("collector lock held");
            if (self.promoted && directory.unlock().is_err())
                || directory.try_lock_shared().is_err()
            {
                // No other collector may start until a retry restores the
                // shared lock or the last user of this reservation leaves.
                *self
                    .reservation
                    .recovery
                    .lock()
                    .expect("reservation poisoned") = Some(collector);
            } else {
                let _ = collector.unlock();
            }
        }
    }
    #[cfg(all(test, unix))]
    #[test]
    fn inherited_descriptors_do_not_extend_a_sweep() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::create_dir(dir.path().join("__manifest")).unwrap();
        let owner = Arc::new(Reservation::new(dir.path()).unwrap());
        let window = owner.exclusive().unwrap();
        let _root = owner.directory.try_clone().unwrap();
        let _collector = window.collector.as_ref().unwrap().try_clone().unwrap();
        drop(window);
        let peer = Reservation::new(dir.path()).unwrap();
        assert!(owner.exclusive().is_err());
        drop(peer);
        owner.exclusive().unwrap();
    }
}

#[cfg(all(test, unix))]
#[tokio::test]
async fn cancellation_keeps_both_gates_through_the_last_unlink() {
    use std::time::Duration;
    use tokio::sync::oneshot;
    use tokio::time::timeout;

    let dir = tempfile::tempdir().unwrap();
    std::fs::create_dir(dir.path().join("__manifest")).unwrap();
    let path = dir.path().join("unreachable");
    std::fs::write(&path, b"").unwrap();
    let access = std::sync::Arc::new(local::Reservation::new(dir.path()).unwrap());
    let (gates, mut released) = oneshot::channel::<()>();
    let (started, submitted) = oneshot::channel();
    let (resume, paused) = std::sync::mpsc::channel();
    let file = path.clone();
    let bound = Duration::from_secs(20);
    {
        let sweep = access.exclusive().unwrap().run(gates, async move {
            tokio::task::spawn_blocking(move || {
                started.send(()).unwrap();
                paused.recv_timeout(bound).unwrap();
                std::fs::remove_file(file).unwrap();
            })
            .await
            .unwrap();
            Ok(())
        });
        tokio::select! {
            result = sweep => panic!("sweep returned with an outstanding unlink: {result:?}"),
            ready = timeout(bound, submitted) => ready.unwrap().unwrap(),
        }
    }
    assert!(path.exists());
    assert!(local::Reservation::new(dir.path()).is_err());
    assert_eq!(
        released.try_recv(),
        Err(oneshot::error::TryRecvError::Empty)
    );
    resume.send(()).unwrap();
    timeout(bound, released).await.unwrap().unwrap_err();
    assert!(!path.exists());
    local::Reservation::new(dir.path()).unwrap();
}
