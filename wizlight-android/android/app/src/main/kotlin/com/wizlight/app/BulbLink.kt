package com.wizlight.app

import com.google.gson.GsonBuilder
import com.google.gson.JsonObject
import com.google.gson.JsonParseException
import com.google.gson.Strictness

import java.io.IOException
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.PortUnreachableException
import java.net.SocketTimeoutException
import java.util.concurrent.ConcurrentHashMap
import kotlin.math.abs

/** What the sender needs to know about each lamp's link. Implementations must not block. */
internal interface LinkObserver {
    /** [packet] is about to be delivered to [ip]. */
    fun expect(ip: String, packet: ByteArray)
    /** Release a paused status chain after the first socket attempt, even on failure. */
    fun onFirstWrite(ip: String, packet: ByteArray)
    /** The lamp has just reported showing exactly [packet]. */
    fun shows(ip: String, packet: ByteArray): Boolean
    /** How many copies of a new color this link needs. */
    fun copies(ip: String): Int
    /** A capture hold or target change: stop confirming and resending the old scene. */
    fun invalidate()
}

/** Compares a getPilot reply with the setPilot packet it should reflect (desktop pilot_state_matches). */
internal object PilotReply {
    private val parser = GsonBuilder().setStrictness(Strictness.STRICT).create()
    private val channels = arrayOf("r", "g", "b", "c", "w")

    fun parse(text: String): JsonObject? = try {
        parser.fromJson(text, JsonObject::class.java)
    } catch (_: JsonParseException) {
        null
    }

    private fun number(obj: JsonObject, key: String): Int? =
        obj[key]?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isNumber }?.asString?.toIntOrNull()

    private fun state(obj: JsonObject): Boolean? =
        obj["state"]?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isBoolean }?.asBoolean

    fun id(obj: JsonObject): Int? = number(obj, "id")

    /** Missing fields and protocol errors cannot renew a previous match. */
    fun matches(reply: JsonObject, params: JsonObject): Boolean? {
        val method = reply["method"] ?: return null
        if (!method.isJsonPrimitive || method.asString != "getPilot" || reply.has("error")) return null
        val result = reply["result"]?.takeIf { it.isJsonObject }?.asJsonObject ?: return null
        val on = state(result) ?: return null
        if (on != state(params)) return false
        if (!on) return true
        val dimming = number(params, "dimming")
        if (dimming != null) {
            val reported = number(result, "dimming") ?: return null
            if (reported !in 0..100 || abs(reported - dimming) > 1) return false
        }
        val temp = number(params, "temp")
        if (temp != null) return number(result, "temp") == temp
        return channels.all { key ->
            val actual = if (result.has(key)) number(result, key) ?: return null else 0
            actual == (number(params, key) ?: 0)
        }
    }
}

/**
 * Delivery bookkeeping for one lamp; no threads or sockets. Times are milliseconds.
 * Functions that return a packet ask the caller to send one more copy of it.
 */
internal class LinkConfirmation {
    private class Expected(val packet: ByteArray, var createdAt: Double) {
        val params = PilotReply.parse(String(packet, Charsets.UTF_8))?.getAsJsonObject("params")
        var matchedAt = Double.NEGATIVE_INFINITY
        var lastAttemptAt = createdAt
        var confirmed = false
        var mismatchSince: Double? = null
        var resends = 0
    }

    private var expected: Expected? = null
    private var awakeSince = 0.0
    private var outageResends = 0
    private var awaitingWrite = false
    @Volatile var generation = 0L
        private set
    var lastReplyAt: Double? = null
        private set
    /** Last time the wanted color changed; refreshes of a still picture do not count. */
    var lastActivityAt = 0.0
        private set
    var confirmedCount = 0
        private set
    var resendCount = 0
        private set
    var lastConfirmMs = 0.0
        private set

    @Synchronized fun expect(packet: ByteArray, now: Double, deferWake: Boolean = false) {
        if (expected?.packet?.contentEquals(packet) == true) return
        val waking = idle(now)
        awaitingWrite = deferWake && waking
        if (waking) {
            // First registration can already have a fresh radio observation.
            // A true pause or invalidate must discard any pre-pause reply.
            if (expected != null) paused()
            generation++
        }
        expected = Expected(packet, now)
        lastActivityAt = now
    }

    @Synchronized fun onFirstWrite(packet: ByteArray): Boolean {
        if (!awaitingWrite || expected?.packet?.contentEquals(packet) != true) return false
        awaitingWrite = false
        return true
    }

    @Synchronized fun invalidate() {
        generation++
        expected = null
        awaitingWrite = false
        paused()
    }

    @Synchronized fun idle(now: Double) = awaitingWrite || expected == null || now - lastActivityAt >= IDLE_PAUSE

    /** A new session gets a fresh retry budget, even after a long outage. */
    @Synchronized fun paused() {
        lastReplyAt = null
        outageResends = 0
    }

    @Synchronized fun shows(packet: ByteArray, now: Double): Boolean {
        val want = expected ?: return false
        return lastReplyAt != null && want.confirmed && want.mismatchSince == null &&
            now - want.matchedAt < REFRESH_SKIP_AGE &&
            want.packet.contentEquals(packet)
    }

    /** One copy to a lamp that is listening, one spare otherwise, three before any reply. */
    @Synchronized fun copies(now: Double): Int {
        val reply = lastReplyAt ?: return 3
        return if (now - reply < HOT_WINDOW) 1 else 2
    }

    @Synchronized fun onReply(reply: JsonObject, sentAt: Double, now: Double): ByteArray? {
        outageResends = 0
        if (now - (lastReplyAt ?: sentAt) >= GAP_WINDOW) awakeSince = now
        lastReplyAt = now
        val want = expected ?: return null
        // A query sent before this update cannot confirm or retry it.
        if (sentAt < want.createdAt) return null
        val matches = PilotReply.matches(reply, want.params ?: return null) ?: return null
        if (matches) {
            want.matchedAt = now
            want.mismatchSince = null
            if (!want.confirmed) {
                want.confirmed = true
                confirmedCount++
                lastConfirmMs = now - want.createdAt
            }
            return null
        }
        if (want.confirmed) {
            // Require a sustained mismatch: one delayed report must not cause flicker.
            val since = want.mismatchSince ?: now.also { want.mismatchSince = it }
            if (now - since < STALE_AFTER) return null
            want.confirmed = false
            want.createdAt = since
            want.lastAttemptAt = now - RESEND_AFTER
            want.resends = 0
        }
        if (want.resends >= MAX_RESENDS && now - want.lastAttemptAt >= RETRY_COOLDOWN) want.resends = 0
        // A slow stream of replies must not restart the wake grace indefinitely.
        val firstMismatch = want.mismatchSince ?: now.also { want.mismatchSince = it }
        val wake = minOf(awakeSince, firstMismatch)
        if (want.resends >= MAX_RESENDS || now - maxOf(want.lastAttemptAt, wake) < RESEND_AFTER) return null
        want.resends++
        return resend(want, now)
    }

    @Synchronized fun onTimeout(now: Double): ByteArray? {
        val want = expected ?: return null
        if (want.confirmed || outageResends >= OUTAGE_MAX_RESENDS ||
            now - want.lastAttemptAt < OUTAGE_RESEND_INTERVAL) return null
        outageResends++
        return resend(want, now)
    }

    private fun resend(want: Expected, now: Double): ByteArray {
        want.lastAttemptAt = now
        resendCount++
        return want.packet
    }

    companion object {
        // Desktop fast_udp_sender.py values, in milliseconds.
        const val GAP_WINDOW = 40.0
        const val IDLE_PAUSE = 8000.0
        const val HOT_WINDOW = 12.0
        const val REFRESH_SKIP_AGE = 500.0
        const val RESEND_AFTER = 35.0
        const val STALE_AFTER = 35.0
        const val MAX_RESENDS = 4
        const val RETRY_COOLDOWN = 1000.0
        const val OUTAGE_RESEND_INTERVAL = 250.0
        const val OUTAGE_MAX_RESENDS = 12
    }
}

/**
 * Keeps one lamp's radio awake with read-only getPilot queries, each sent as soon as the last is
 * answered, and uses the replies to confirm the color (desktop BulbLinkMonitor).
 */
internal class BulbLink(
    private val ip: String,
    private val port: Int = 38899,
    private val resend: (ByteArray) -> Unit,
) : AutoCloseable {
    val state = LinkConfirmation()
    @Volatile private var closed = false
    @Volatile private var socket: DatagramSocket? = null
    @Volatile var queries = 0
        private set
    @Volatile var replies = 0
        private set
    private val wake = Object()
    private val worker = Thread({ run() }, "WizLink-$ip").apply { isDaemon = true }

    fun start() = apply { worker.start() }

    fun expect(packet: ByteArray, deferWake: Boolean = false) {
        state.expect(packet, now(), deferWake)
        if (!deferWake) synchronized(wake) { wake.notifyAll() }
    }

    fun onFirstWrite(packet: ByteArray) {
        if (state.onFirstWrite(packet)) synchronized(wake) { wake.notifyAll() }
    }

    fun shows(packet: ByteArray) = state.shows(packet, now())
    fun copies() = state.copies(now())

    /** Never joins: callers may be on the capture thread. */
    override fun close() {
        closed = true
        socket?.close()
        synchronized(wake) { wake.notifyAll() }
    }

    private fun run() {
        var errorDelay = ERROR_BACKOFF_MIN
        while (!closed) {
            if (idle()) {
                state.paused()
                synchronized(wake) { while (!closed && idle()) wake.wait(500L) }
                continue
            }
            try {
                DatagramSocket().use {
                    socket = it
                    if (closed) return
                    it.connect(InetAddress.getByName(ip), port)
                    chain(it) { errorDelay = ERROR_BACKOFF_MIN }
                }
            } catch (_: Exception) {
                // Network change or closed socket: reopen after a short, doubling pause.
                if (closed) return
                pause(errorDelay)
                errorDelay = minOf(errorDelay * 2, ERROR_BACKOFF_MAX)
            }
        }
    }

    private fun idle() = state.idle(now())

    private fun chain(socket: DatagramSocket, answered: () -> Unit) {
        val pending = LinkedHashMap<Int, Double>()
        val reply = DatagramPacket(ByteArray(2048), 2048)
        var overlapUntil = 0.0
        var lastQuery = Double.NEGATIVE_INFINITY
        var heardAt = now()
        val generation = state.generation
        var replaced = false
        var replaceExpired = false
        var firstQuery = true
        var wakeProbe = false
        while (!closed && state.generation == generation && !idle()) {
            var now = now()
            val oldest = pending.entries.firstOrNull()
            if (oldest != null && now - oldest.value >= REPLY_TIMEOUT) {
                pending.remove(oldest.key)
                overlapUntil = 0.0
                wakeProbe = false
                if (pending.isNotEmpty() && !replaced && now - heardAt < SLOW_AFTER) {
                    // Refill one expired slot per silence. Preserve the spare's deadline.
                    replaceExpired = true
                    replaced = true
                }
                state.onTimeout(now)?.let(resend)
                continue
            }
            // A single dropped query must not stall a link that was answering.
            val lastReply = state.lastReplyAt
            if (oldest != null && pending.size == 1 && now >= overlapUntil &&
                now - oldest.value >= LinkConfirmation.GAP_WINDOW &&
                (wakeProbe || (lastReply != null && oldest.value - lastReply < LinkConfirmation.HOT_WINDOW))
            ) overlapUntil = now + OVERLAP_DURATION

            val silent = now - heardAt >= SLOW_AFTER
            val limit = if (!silent && (replaceExpired || now < overlapUntil)) 2 else 1
            val nextQuery = lastQuery + if (silent) SLOW_INTERVAL else QUERY_INTERVAL
            if (pending.size < limit && now >= nextQuery) {
                sequence = sequence % 1_000_000 + 1
                val query = """{"method":"getPilot","id":$sequence,"params":{}}""".toByteArray()
                now = now()
                wakeProbe = firstQuery && lastReply == null
                firstQuery = false
                replaceExpired = false
                pending[sequence] = now
                lastQuery = now
                queries++
                try {
                    socket.send(DatagramPacket(query, query.size))
                } catch (_: PortUnreachableException) {
                    pause(RESET_PACE)
                }
                continue
            }
            // Sleep in receive until the next thing is due.
            var due = if (pending.size < limit) nextQuery else Double.MAX_VALUE
            pending.entries.firstOrNull()?.let {
                due = minOf(due, it.value + REPLY_TIMEOUT)
                val probeAt = it.value + LinkConfirmation.GAP_WINDOW
                if (limit == 1 && probeAt > now) due = minOf(due, probeAt)
            }
            socket.soTimeout = (due - now).coerceIn(1.0, 500.0).let { Math.ceil(it).toInt() }
            reply.length = reply.data.size
            try {
                socket.receive(reply)
            } catch (_: SocketTimeoutException) {
                continue
            } catch (_: PortUnreachableException) {
                // "No reply", not a broken socket: keep going at a gentle pace.
                pause(RESET_PACE)
                continue
            }
            now = now()
            if (state.generation != generation || idle()) return
            val text = String(reply.data, 0, reply.length, Charsets.UTF_8)
            val snapshot = PilotReply.parse(text) ?: continue
            val id = PilotReply.id(snapshot) ?: continue
            val sentAt = pending[id] ?: continue
            // A newer snapshot supersedes older queries; never read those as a change back.
            while (pending.keys.first() != id) pending.remove(pending.keys.first())
            pending.remove(id)
            if (now - (state.lastReplyAt ?: sentAt) >= LinkConfirmation.GAP_WINDOW) overlapUntil = now + OVERLAP_DURATION
            heardAt = now
            wakeProbe = false
            replaced = false
            replies++
            answered()
            state.onReply(snapshot, sentAt, now)?.let(resend)
        }
    }

    private var sequence = 0

    private fun pause(ms: Double) = synchronized(wake) { if (!closed) wake.wait(ms.toLong()) }

    private fun now() = System.nanoTime() / 1_000_000.0

    companion object {
        private const val REPLY_TIMEOUT = 300.0
        private const val QUERY_INTERVAL = 5.5
        private const val OVERLAP_DURATION = 10_000.0
        private const val RESET_PACE = 100.0
        private const val SLOW_AFTER = 5_000.0
        private const val SLOW_INTERVAL = 1_000.0
        private const val ERROR_BACKOFF_MIN = 50.0
        private const val ERROR_BACKOFF_MAX = 500.0
    }
}

/** One [BulbLink] per selected lamp, opened when its first color is sent. */
internal class BulbLinks(private val resend: (String, ByteArray) -> Unit) : LinkObserver, AutoCloseable {
    private val links = ConcurrentHashMap<String, BulbLink>()
    private var targets: Set<String> = emptySet()
    private var closed = false

    @Synchronized fun setTargets(ips: Set<String>) {
        targets = ips
        for (ip in links.keys - ips) links.remove(ip)?.close()
    }

    override fun expect(ip: String, packet: ByteArray) {
        val link = links[ip] ?: synchronized(this) {
            if (closed || ip !in targets) return
            links.getOrPut(ip) { BulbLink(ip) { resend(ip, it) }.start() }
        }
        link.expect(packet, deferWake = true)
    }

    override fun onFirstWrite(ip: String, packet: ByteArray) {
        links[ip]?.onFirstWrite(packet)
    }

    override fun shows(ip: String, packet: ByteArray) = links[ip]?.shows(packet) == true
    override fun copies(ip: String) = links[ip]?.copies() ?: 3
    override fun invalidate() = links.values.forEach { it.state.invalidate() }

    fun stats(): List<Map<String, Any?>> = links.map { (ip, link) ->
        mapOf(
            "ip" to ip, "queries" to link.queries, "replies" to link.replies,
            "confirmed" to link.state.confirmedCount, "resends" to link.state.resendCount,
            "lastConfirmMs" to link.state.lastConfirmMs,
        )
    }

    @Synchronized override fun close() {
        closed = true
        links.values.forEach { it.close() }
        links.clear()
    }
}
