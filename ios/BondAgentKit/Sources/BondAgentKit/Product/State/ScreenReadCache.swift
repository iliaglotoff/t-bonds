import Foundation

/// In-memory results for read-only screens. One request per key survives a view disappearing.
@MainActor
final class ScreenReadCache<Key: Hashable, Value> {
    private let lifetime: TimeInterval
    private let capacity: Int
    private let now: () -> TimeInterval
    private let cacheable: (Value) -> Bool
    private var entries: [Key: (value: Value, expires: TimeInterval)] = [:]
    private var pending: [Key: Task<Value, Error>] = [:]
    private var generation = UUID()

    init(lifetime: TimeInterval, capacity: Int, now: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime },
         cacheable: @escaping (Value) -> Bool = { _ in true }) {
        self.lifetime = lifetime
        self.capacity = capacity
        self.now = now
        self.cacheable = cacheable
    }

    func value(for key: Key, force: Bool = false,
               load: @escaping @MainActor () async throws -> Value) async throws -> Value {
        try Task.checkCancellation()
        let version = generation
        let task: Task<Value, Error>
        if let existing = pending[key] {
            task = existing
        } else if !force, let entry = entries[key], entry.expires > now() {
            return entry.value
        } else {
            entries[key] = nil
            task = Task {
                defer { if self.generation == version { self.pending[key] = nil } }
                try Task.checkCancellation()
                let result = try await load()
                try Task.checkCancellation()
                guard self.generation == version else { throw CancellationError() }
                guard self.cacheable(result) else { return result }
                if self.entries.count >= self.capacity,
                   let oldest = self.entries.min(by: { $0.value.expires < $1.value.expires })?.key {
                    self.entries[oldest] = nil
                }
                self.entries[key] = (result, self.now() + self.lifetime)
                return result
            }
            pending[key] = task
        }
        let result = try await task.value
        try Task.checkCancellation()
        guard generation == version else { throw CancellationError() }
        return result
    }

    func invalidate() {
        generation = UUID()
        for task in pending.values { task.cancel() }
        pending.removeAll()
        entries.removeAll()
    }
}
