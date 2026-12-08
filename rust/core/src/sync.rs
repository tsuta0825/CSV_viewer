//! 鍵（Mutex・RwLock）を開ける。
//!
//! 鍵をかけたまま想定外のエラー（panic）が起きると、std の鍵には「壊れた」印がつき、
//! 以後 `lock().unwrap()` がすべて失敗して、アプリ全体が動かなくなる。
//! ここでは印を無視して中身をそのまま使う（エラーの起きた操作の途中までの変更は残る）。

use std::sync::{Mutex, MutexGuard, PoisonError, RwLock, RwLockReadGuard, RwLockWriteGuard};

pub trait Locked<T: ?Sized> {
    /// 鍵をかける。壊れた印がついていても中身を返す。
    fn locked(&self) -> MutexGuard<'_, T>;
}

impl<T: ?Sized> Locked<T> for Mutex<T> {
    fn locked(&self) -> MutexGuard<'_, T> {
        self.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

pub trait ReadWrite<T: ?Sized> {
    /// 読むための鍵をかける。壊れた印がついていても中身を返す。
    fn reading(&self) -> RwLockReadGuard<'_, T>;
    /// 書くための鍵をかける。壊れた印がついていても中身を返す。
    fn writing(&self) -> RwLockWriteGuard<'_, T>;
}

impl<T: ?Sized> ReadWrite<T> for RwLock<T> {
    fn reading(&self) -> RwLockReadGuard<'_, T> {
        self.read().unwrap_or_else(PoisonError::into_inner)
    }

    fn writing(&self) -> RwLockWriteGuard<'_, T> {
        self.write().unwrap_or_else(PoisonError::into_inner)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;

    #[test]
    fn broken_locks_still_open() {
        let mutex = Arc::new(Mutex::new(1));
        let rw = Arc::new(RwLock::new(1));
        let (m, r) = (mutex.clone(), rw.clone());
        let _ = std::thread::spawn(move || {
            let _m = m.lock().unwrap();
            let _r = r.write().unwrap();
            panic!("鍵をかけたままのエラー");
        })
        .join();
        assert!(mutex.is_poisoned() && rw.is_poisoned());
        *mutex.locked() += 1;
        *rw.writing() += 1;
        assert_eq!((*mutex.locked(), *rw.reading()), (2, 2));
    }
}
