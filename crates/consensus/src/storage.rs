//! RAFT storage using GuardianStore

pub use crate::guardian_state::GuardianStore;
pub use crate::types::TypeConfig;

pub type Store = GuardianStore;

pub fn new_store() -> Store {
    GuardianStore::default()
}
