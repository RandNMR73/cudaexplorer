// std::atomic<std::shared_ptr<T>>, which is C++20 and which Clang's own library doesn't have yet. A lock per object, as other libraries do it.
#pragma once
#include <atomic>
#include <memory>
#ifndef __cpp_lib_atomic_shared_ptr
#include <mutex>
namespace std {
template <class T> struct atomic<shared_ptr<T>> {
  using value_type = shared_ptr<T>;
  static constexpr bool is_always_lock_free = false;
  constexpr atomic() noexcept = default;
  constexpr atomic(nullptr_t) noexcept {}
  atomic(value_type v) noexcept : v_(std::move(v)) {}
  atomic(const atomic &) = delete;
  void operator=(const atomic &) = delete;
  bool is_lock_free() const noexcept { return false; }
  value_type load(memory_order = memory_order_seq_cst) const noexcept { lock_guard g(m_); return v_; }
  void store(value_type v, memory_order = memory_order_seq_cst) noexcept {
    { lock_guard g(m_); v_.swap(v); }     // the old value goes after the lock, as its destructor may come back here
  }
  value_type exchange(value_type v, memory_order = memory_order_seq_cst) noexcept { lock_guard g(m_); v_.swap(v); return v; }
  bool compare_exchange_strong(value_type &want, value_type v, memory_order = memory_order_seq_cst, memory_order = memory_order_seq_cst) noexcept {
    lock_guard g(m_);
    if (v_ == want && !v_.owner_before(want) && !want.owner_before(v_)) { v_.swap(v); return true; }
    want = v_;
    return false;
  }
  bool compare_exchange_weak(value_type &want, value_type v, memory_order a = memory_order_seq_cst, memory_order b = memory_order_seq_cst) noexcept {
    return compare_exchange_strong(want, std::move(v), a, b);
  }
  operator value_type() const noexcept { return load(); }
  void operator=(value_type v) noexcept { store(std::move(v)); }

private:
  mutable mutex m_;
  value_type v_;
};
} // namespace std
#endif
