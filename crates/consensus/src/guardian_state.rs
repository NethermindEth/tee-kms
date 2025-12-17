//! Guardian cluster state storage
//!
//! Provides in-memory RAFT storage implementation for the Guardian cluster.

use std::collections::BTreeMap;
use std::fmt::Debug;
use std::io::Cursor;
use std::ops::RangeBounds;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;

use openraft::storage::{LogFlushed, RaftLogStorage, RaftStateMachine, Snapshot};
use openraft::{
    Entry, EntryPayload, LogId, LogState, RaftLogId, RaftLogReader, RaftSnapshotBuilder,
    RaftTypeConfig, SnapshotMeta, StorageError, StorageIOError, StoredMembership, Vote,
};
use serde::{Deserialize, Serialize};
use tokio::sync::{Mutex, RwLock};

use crate::types::TypeConfig;
use crate::NodeId;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClusterRequest {
    pub client: String,
    pub serial: u64,
    pub status: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ClusterResponse(pub Option<String>);

#[derive(Clone, Debug)]
pub struct GuardianStore {
    log: Arc<Mutex<LogStoreInner>>,
    state_machine: Arc<StateMachineStore>,
}

impl Default for GuardianStore {
    fn default() -> Self {
        Self {
            log: Arc::new(Mutex::new(LogStoreInner::default())),
            state_machine: Arc::new(StateMachineStore::default()),
        }
    }
}

#[derive(Debug, Default)]
struct LogStoreInner {
    last_purged_log_id: Option<LogId<NodeId>>,
    log: BTreeMap<u64, Entry<TypeConfig>>,
    committed: Option<LogId<NodeId>>,
    vote: Option<Vote<NodeId>>,
}

impl LogStoreInner {
    async fn try_get_log_entries<RB: RangeBounds<u64> + Clone + Debug>(
        &mut self,
        range: RB,
    ) -> Result<Vec<Entry<TypeConfig>>, StorageError<NodeId>> {
        Ok(self.log.range(range).map(|(_, val)| val.clone()).collect())
    }

    async fn get_log_state(&mut self) -> Result<LogState<TypeConfig>, StorageError<NodeId>> {
        let last = self.log.iter().next_back().map(|(_, ent)| ent.get_log_id().clone());
        let last_purged = self.last_purged_log_id.clone();
        let last = last.or(last_purged.clone());

        Ok(LogState {
            last_purged_log_id: last_purged,
            last_log_id: last,
        })
    }

    async fn save_committed(&mut self, committed: Option<LogId<NodeId>>) -> Result<(), StorageError<NodeId>> {
        self.committed = committed;
        Ok(())
    }

    async fn read_committed(&mut self) -> Result<Option<LogId<NodeId>>, StorageError<NodeId>> {
        Ok(self.committed.clone())
    }

    async fn save_vote(&mut self, vote: &Vote<NodeId>) -> Result<(), StorageError<NodeId>> {
        self.vote = Some(vote.clone());
        Ok(())
    }

    async fn read_vote(&mut self) -> Result<Option<Vote<NodeId>>, StorageError<NodeId>> {
        Ok(self.vote.clone())
    }

    async fn append<I>(&mut self, entries: I, callback: LogFlushed<TypeConfig>) -> Result<(), StorageError<NodeId>>
    where I: IntoIterator<Item = Entry<TypeConfig>> {
        for entry in entries {
            self.log.insert(entry.get_log_id().index, entry);
        }
        callback.log_io_completed(Ok(()));
        Ok(())
    }

    async fn truncate(&mut self, log_id: LogId<NodeId>) -> Result<(), StorageError<NodeId>> {
        let keys: Vec<u64> = self.log.range(log_id.index..).map(|(k, _)| *k).collect();
        for key in keys {
            self.log.remove(&key);
        }
        Ok(())
    }

    async fn purge(&mut self, log_id: LogId<NodeId>) -> Result<(), StorageError<NodeId>> {
        assert!(self.last_purged_log_id.as_ref() <= Some(&log_id));
        self.last_purged_log_id = Some(log_id.clone());

        let keys: Vec<u64> = self.log.range(..=log_id.index).map(|(k, _)| *k).collect();
        for key in keys {
            self.log.remove(&key);
        }

        Ok(())
    }
}

impl RaftLogReader<TypeConfig> for GuardianStore {
    async fn try_get_log_entries<RB: RangeBounds<u64> + Clone + Debug + Send>(
        &mut self,
        range: RB,
    ) -> Result<Vec<Entry<TypeConfig>>, StorageError<NodeId>> {
        self.log.lock().await.try_get_log_entries(range).await
    }
}

impl RaftLogStorage<TypeConfig> for GuardianStore {
    type LogReader = Self;

    async fn get_log_state(&mut self) -> Result<LogState<TypeConfig>, StorageError<NodeId>> {
        self.log.lock().await.get_log_state().await
    }

    async fn save_committed(&mut self, committed: Option<LogId<NodeId>>) -> Result<(), StorageError<NodeId>> {
        self.log.lock().await.save_committed(committed).await
    }

    async fn read_committed(&mut self) -> Result<Option<LogId<NodeId>>, StorageError<NodeId>> {
        self.log.lock().await.read_committed().await
    }

    async fn save_vote(&mut self, vote: &Vote<NodeId>) -> Result<(), StorageError<NodeId>> {
        self.log.lock().await.save_vote(vote).await
    }

    async fn read_vote(&mut self) -> Result<Option<Vote<NodeId>>, StorageError<NodeId>> {
        self.log.lock().await.read_vote().await
    }

    async fn append<I>(&mut self, entries: I, callback: LogFlushed<TypeConfig>) -> Result<(), StorageError<NodeId>>
    where I: IntoIterator<Item = Entry<TypeConfig>> {
        self.log.lock().await.append(entries, callback).await
    }

    async fn truncate(&mut self, log_id: LogId<NodeId>) -> Result<(), StorageError<NodeId>> {
        self.log.lock().await.truncate(log_id).await
    }

    async fn purge(&mut self, log_id: LogId<NodeId>) -> Result<(), StorageError<NodeId>> {
        self.log.lock().await.purge(log_id).await
    }

    async fn get_log_reader(&mut self) -> Self::LogReader {
        self.clone()
    }
}

#[derive(Debug)]
pub struct StoredSnapshot {
    pub meta: SnapshotMeta<NodeId, openraft::BasicNode>,
    pub data: Vec<u8>,
}

#[derive(Serialize, Deserialize, Debug, Default, Clone)]
pub struct StateMachineData {
    pub last_applied_log: Option<LogId<NodeId>>,
    pub last_membership: StoredMembership<NodeId, openraft::BasicNode>,
    pub data: BTreeMap<String, String>,
}

#[derive(Debug, Default)]
pub struct StateMachineStore {
    pub state_machine: RwLock<StateMachineData>,
    snapshot_idx: AtomicU64,
    current_snapshot: RwLock<Option<StoredSnapshot>>,
}

impl RaftSnapshotBuilder<TypeConfig> for Arc<StateMachineStore> {
    async fn build_snapshot(&mut self) -> Result<Snapshot<TypeConfig>, StorageError<NodeId>> {
        let state_machine = self.state_machine.read().await;
        let data = serde_json::to_vec(&state_machine.data)
            .map_err(|e| StorageIOError::read_state_machine(&e))?;

        let last_applied_log = state_machine.last_applied_log;
        let last_membership = state_machine.last_membership.clone();
        drop(state_machine);

        let snapshot_idx = self.snapshot_idx.fetch_add(1, Ordering::Relaxed) + 1;
        let snapshot_id = if let Some(last) = last_applied_log {
            format!("{}-{}-{}", last.leader_id, last.index, snapshot_idx)
        } else {
            format!("--{}", snapshot_idx)
        };

        let meta = SnapshotMeta {
            last_log_id: last_applied_log,
            last_membership,
            snapshot_id,
        };

        let snapshot = StoredSnapshot {
            meta: meta.clone(),
            data: data.clone(),
        };

        *self.current_snapshot.write().await = Some(snapshot);

        Ok(Snapshot {
            meta,
            snapshot: Box::new(Cursor::new(data)),
        })
    }
}

impl RaftStateMachine<TypeConfig> for Arc<StateMachineStore> {
    type SnapshotBuilder = Self;

    async fn applied_state(
        &mut self,
    ) -> Result<(Option<LogId<NodeId>>, StoredMembership<NodeId, openraft::BasicNode>), StorageError<NodeId>> {
        let state_machine = self.state_machine.read().await;
        Ok((state_machine.last_applied_log, state_machine.last_membership.clone()))
    }

    async fn apply<I>(&mut self, entries: I) -> Result<Vec<ClusterResponse>, StorageError<NodeId>>
    where I: IntoIterator<Item = Entry<TypeConfig>> + Send {
        let mut res = Vec::new();
        let mut sm = self.state_machine.write().await;

        for entry in entries {
            sm.last_applied_log = Some(entry.log_id);

            match entry.payload {
                EntryPayload::Blank => res.push(ClusterResponse::default()),
                EntryPayload::Normal(_) => res.push(ClusterResponse::default()),
                EntryPayload::Membership(ref mem) => {
                    sm.last_membership = StoredMembership::new(Some(entry.log_id), mem.clone());
                    res.push(ClusterResponse::default())
                }
            }
        }
        Ok(res)
    }

    async fn begin_receiving_snapshot(
        &mut self,
    ) -> Result<Box<<TypeConfig as RaftTypeConfig>::SnapshotData>, StorageError<NodeId>> {
        Ok(Box::new(Cursor::new(Vec::new())))
    }

    async fn install_snapshot(
        &mut self,
        meta: &SnapshotMeta<NodeId, openraft::BasicNode>,
        snapshot: Box<<TypeConfig as RaftTypeConfig>::SnapshotData>,
    ) -> Result<(), StorageError<NodeId>> {
        let data = snapshot.into_inner();
        let updated_data: BTreeMap<String, String> = serde_json::from_slice(&data)
            .map_err(|e| StorageIOError::read_snapshot(Some(meta.signature()), &e))?;
        
        let updated_state_machine = StateMachineData {
            last_applied_log: meta.last_log_id,
            last_membership: meta.last_membership.clone(),
            data: updated_data,
        };
        
        *self.state_machine.write().await = updated_state_machine;

        let new_snapshot = StoredSnapshot {
            meta: meta.clone(),
            data,
        };
        *self.current_snapshot.write().await = Some(new_snapshot);

        Ok(())
    }

    async fn get_current_snapshot(&mut self) -> Result<Option<Snapshot<TypeConfig>>, StorageError<NodeId>> {
        match &*self.current_snapshot.read().await {
            Some(snapshot) => {
                let data = snapshot.data.clone();
                Ok(Some(Snapshot {
                    meta: snapshot.meta.clone(),
                    snapshot: Box::new(Cursor::new(data)),
                }))
            }
            None => Ok(None),
        }
    }

    async fn get_snapshot_builder(&mut self) -> Self::SnapshotBuilder {
        self.clone()
    }
}

impl RaftStateMachine<TypeConfig> for GuardianStore {
    type SnapshotBuilder = Arc<StateMachineStore>;

    async fn applied_state(
        &mut self,
    ) -> Result<(Option<LogId<NodeId>>, StoredMembership<NodeId, openraft::BasicNode>), StorageError<NodeId>> {
        Arc::clone(&self.state_machine).applied_state().await
    }

    async fn apply<I>(&mut self, entries: I) -> Result<Vec<ClusterResponse>, StorageError<NodeId>>
    where
        I: IntoIterator<Item = Entry<TypeConfig>> + Send,
        I::IntoIter: Send,
    {
        Arc::clone(&self.state_machine).apply(entries).await
    }

    async fn begin_receiving_snapshot(
        &mut self,
    ) -> Result<Box<<TypeConfig as RaftTypeConfig>::SnapshotData>, StorageError<NodeId>> {
        Arc::clone(&self.state_machine).begin_receiving_snapshot().await
    }

    async fn install_snapshot(
        &mut self,
        meta: &SnapshotMeta<NodeId, openraft::BasicNode>,
        snapshot: Box<<TypeConfig as RaftTypeConfig>::SnapshotData>,
    ) -> Result<(), StorageError<NodeId>> {
        Arc::clone(&self.state_machine).install_snapshot(meta, snapshot).await
    }

    async fn get_current_snapshot(&mut self) -> Result<Option<Snapshot<TypeConfig>>, StorageError<NodeId>> {
        Arc::clone(&self.state_machine).get_current_snapshot().await
    }

    async fn get_snapshot_builder(&mut self) -> Self::SnapshotBuilder {
        Arc::clone(&self.state_machine)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use openraft::CommittedLeaderId;
    use openraft::Entry;
    use openraft::EntryPayload;
    use openraft::LogId;
    use openraft::Membership;
    use openraft::Vote;

    /// Create a blank log entry for testing
    fn blank_entry(term: u64, index: u64) -> Entry<TypeConfig> {
        Entry {
            log_id: LogId::new(CommittedLeaderId::new(term, 1), index),
            payload: EntryPayload::Blank,
        }
    }

    /// Create a membership log entry for testing
    fn membership_entry(term: u64, index: u64, members: Vec<NodeId>) -> Entry<TypeConfig> {
        let membership = Membership::new(vec![members.into_iter().collect()], None);
        Entry {
            log_id: LogId::new(CommittedLeaderId::new(term, 1), index),
            payload: EntryPayload::Membership(membership),
        }
    }

    #[tokio::test]
    async fn test_storage_default() {
        let store = GuardianStore::default();
        assert!(store.log.lock().await.log.is_empty());
    }

    #[tokio::test]
    async fn test_vote_save_and_read() {
        let mut store = GuardianStore::default();
        
        // Initially no vote
        let vote = store.read_vote().await.unwrap();
        assert!(vote.is_none());

        // Save a vote - create manually since Vote::new is private
        let test_vote = Vote::new_committed(5, 1);
        store.save_vote(&test_vote).await.unwrap();

        // Read it back
        let loaded_vote = store.read_vote().await.unwrap();
        assert!(loaded_vote.is_some());
    }

    #[tokio::test]
    async fn test_committed_save_and_read() {
        let mut store = GuardianStore::default();
        
        // Initially no committed
        let committed = store.read_committed().await.unwrap();
        assert!(committed.is_none());

        // Save committed log id
        let log_id = LogId::new(CommittedLeaderId::new(1, 1), 42);
        store.save_committed(Some(log_id.clone())).await.unwrap();

        // Read it back
        let loaded = store.read_committed().await.unwrap();
        assert_eq!(loaded, Some(log_id));
    }

    #[tokio::test]
    async fn test_log_state_initial() {
        let mut store = GuardianStore::default();
        
        let log_state = store.get_log_state().await.unwrap();
        assert_eq!(log_state.last_log_id, None);
        assert_eq!(log_state.last_purged_log_id, None);
    }

    #[tokio::test]
    async fn test_get_log_entries_empty() {
        let mut store = GuardianStore::default();
        
        // Get entries from empty log
        let retrieved = store.try_get_log_entries(1..=3).await.unwrap();
        assert_eq!(retrieved.len(), 0);
    }

    #[tokio::test]
    async fn test_committed_log_id() {
        let mut store = GuardianStore::default();
        
        // Initially None
        let committed = store.read_committed().await.unwrap();
        assert!(committed.is_none());
        
        // Can save and retrieve
        let test_id = LogId::new(CommittedLeaderId::new(2, 1), 10);
        store.save_committed(Some(test_id.clone())).await.unwrap();
        
        let loaded = store.read_committed().await.unwrap();
        assert_eq!(loaded, Some(test_id));
    }

    #[tokio::test]
    async fn test_state_machine_initial() {
        let mut store = GuardianStore::default();
        
        let (last_applied, membership) = store.applied_state().await.unwrap();
        assert_eq!(last_applied, None);
        // Check membership has no voters initially
        assert_eq!(membership.voter_ids().count(), 0);
    }

    #[tokio::test]
    async fn test_state_machine_apply_blank() {
        let mut store = GuardianStore::default();
        
        // Apply blank entry
        let entries = vec![blank_entry(1, 1)];
        
        let responses = store.apply(entries).await.unwrap();
        assert_eq!(responses.len(), 1);

        // Check applied state updated
        let (last_applied, _) = store.applied_state().await.unwrap();
        assert!(last_applied.is_some());
        assert_eq!(last_applied.unwrap().index, 1);
    }

    #[tokio::test]
    async fn test_snapshot_build() {
        let mut store = GuardianStore::default();
        
        // Apply some state
        let entries = vec![blank_entry(1, 1)];
        store.apply(entries).await.unwrap();

        // Build snapshot
        let mut builder = store.get_snapshot_builder().await;
        let snapshot = builder.build_snapshot().await.unwrap();
        
        // Verify snapshot has the correct last_log_id
        assert!(snapshot.meta.last_log_id.is_some());
        assert_eq!(snapshot.meta.last_log_id.unwrap().index, 1);
    }

    #[tokio::test]
    async fn test_get_current_snapshot_initially_none() {
        let mut store = GuardianStore::default();
        
        // Initially no snapshot
        let snapshot = store.get_current_snapshot().await.unwrap();
        assert!(snapshot.is_none());
    }

    #[tokio::test]
    async fn test_membership_apply() {
        let mut store = GuardianStore::default();
        
        // Apply a membership entry
        let entries = vec![membership_entry(1, 1, vec![5, 6, 7])];
        store.apply(entries).await.unwrap();

        // Verify membership was stored
        let (last_applied, membership) = store.applied_state().await.unwrap();
        assert!(last_applied.is_some());
        // Check membership has voters
        assert!(membership.voter_ids().count() > 0);
    }
}



