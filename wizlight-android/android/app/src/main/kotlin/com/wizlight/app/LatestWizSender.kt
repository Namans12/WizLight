package com.wizlight.app

/** One pending payload per device; network work never blocks frame analysis. */
internal class LatestWizSender(
    private val transmit: (String, ByteArray) -> Unit,
    private val onResult: (Exception?) -> Unit,
    private val retryGapMs: Long = 3L,
    private val link: LinkObserver? = null,
) : AutoCloseable {
    private val lock = Object()
    private val transmitLock = Any()
    private val pending = LinkedHashMap<String, ByteArray>()
    private val lastSent = mutableMapOf<String, ByteArray>()
    // Guarded by transmitLock: the update a link may repeat. A hold empties it.
    private val repeatable = mutableMapOf<String, ByteArray>()
    private var closed = false
    private var generation = 0L
    private val worker = Thread({ run() }, "WizLatestSender").apply {
        isDaemon = true
        start()
    }

    fun offerBatch(updates: Map<String, ByteArray>): Boolean = synchronized(lock) {
        if (closed) return false
        for ((ip, payload) in updates) pending[ip] = payload.copyOf()
        lock.notifyAll()
        true
    }

    fun offer(ip: String, payload: ByteArray): Boolean = offerBatch(mapOf(ip to payload))

    /** Drop queued packets and finish any transmission that already started. */
    fun invalidate() = synchronized(transmitLock) {
        synchronized(lock) {
            generation++
            pending.clear()
        }
        repeatable.clear()
        link?.invalidate()
        Unit
    }

    /** Any thread: one more copy of [payload], unless something newer, a hold or a stop replaced it. */
    fun resendIfLatest(ip: String, payload: ByteArray): Boolean = synchronized(transmitLock) {
        val obsolete = synchronized(lock) { closed || pending.containsKey(ip) }
        !obsolete && repeatable[ip]?.contentEquals(payload) == true && send(ip, payload)
    }

    /** Drop everything queued, then queue [updates] so nothing stale can follow them. */
    fun invalidateThenOffer(updates: Map<String, ByteArray>): Boolean {
        invalidate()
        return offerBatch(updates)
    }

    private fun run() {
        try {
            while (true) {
                val (batch, version) = synchronized(lock) {
                    while (!closed && pending.isEmpty()) lock.wait()
                    if (closed) return
                    LinkedHashMap(pending).also { pending.clear() } to generation
                }
                val retries = mutableListOf<Triple<String, ByteArray, Int>>()
                // Deliver first packets to every light before retrying any one.
                for ((ip, payload) in batch) {
                    val changed = lastSent[ip]?.contentEquals(payload) != true
                    // The lamp has just reported this exact state: a refresh adds nothing.
                    if (!changed && link?.shows(ip, payload) == true) continue
                    val copies = link?.copies(ip) ?: MAX_COPIES
                    if (sendCurrent(ip, payload, version, first = true)) {
                        lastSent[ip] = payload
                        if (changed && copies > 1) retries.add(Triple(ip, payload, copies))
                    }
                }
                for (copy in 2..MAX_COPIES) {
                    val due = retries.filter { it.third >= copy }
                    if (due.isEmpty()) break
                    Thread.sleep(retryGapMs)
                    for ((ip, payload) in due) sendCurrent(ip, payload, version)
                }
            }
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        }
    }

    private fun sendCurrent(
        ip: String, payload: ByteArray, version: Long, first: Boolean = false,
    ): Boolean = synchronized(transmitLock) {
        val obsolete = synchronized(lock) { closed || generation != version || pending.containsKey(ip) }
        if (obsolete) return false
        if (first) {
            // Register before sending, under the same lock as invalidate().
            repeatable[ip] = payload
            link?.expect(ip, payload)
        }
        try {
            send(ip, payload)
        } finally {
            if (first) link?.onFirstWrite(ip, payload)
        }
    }

    private fun send(ip: String, payload: ByteArray): Boolean {
        val error = try {
            transmit(ip, payload)
            null
        } catch (failure: Exception) {
            failure
        }
        // A diagnostic callback must never kill the sender worker.
        try { onResult(error) } catch (_: Exception) { }
        return error == null
    }

    override fun close() {
        synchronized(lock) {
            if (closed) return
            closed = true
            pending.clear()
            lock.notifyAll()
        }
        worker.interrupt()
        if (Thread.currentThread() !== worker) worker.join(1000)
    }

    private companion object {
        const val MAX_COPIES = 3
    }
}
