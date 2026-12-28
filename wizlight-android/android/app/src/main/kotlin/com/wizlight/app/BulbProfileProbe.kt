package com.wizlight.app

import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.util.concurrent.Executors
import java.util.concurrent.ThreadFactory
import java.util.concurrent.ConcurrentHashMap
import org.json.JSONObject

private val validMac = Regex("[0-9a-f]{12}")

internal fun normalizedMac(value: String?): String? {
    val compact = value?.trim()?.lowercase()?.replace(":", "")?.replace("-", "") ?: return null
    return compact.takeIf { validMac.matches(it) && it != "000000000000" && it != "ffffffffffff" }
}

/** Number of white LEDs a bulb reports (`nowc` in getModelConfig). */
internal enum class WhiteLayout(val whiteChannels: Int) {
    NONE(0), SINGLE(1), DUAL(2);

    companion object {
        fun of(count: Int): WhiteLayout = when (count) { 0 -> NONE; 2 -> DUAL; else -> SINGLE }
    }
}

internal object ModelConfigParser {
    private val NOWC = Regex("\"nowc\"\\s*:\\s*([^,}\\s]+)")

    /**
     * Mirrors desktop parse_wiz_profile_hints for the white-LED count: a valid reply
     * with a missing, non-numeric or out-of-range `nowc` means the default of 1;
     * a reply without a `result` object (error, unrelated datagram) is no answer -> null.
     */
    fun parseWhiteLayout(response: String?): WhiteLayout? {
        if (response == null || !response.contains("\"result\"")) return null
        val raw = NOWC.find(response)?.groupValues?.get(1) ?: return WhiteLayout.SINGLE
        val value = raw.toDoubleOrNull() ?: return WhiteLayout.SINGLE
        val whole = value.toInt()
        return if (whole in 0..2) WhiteLayout.of(whole) else WhiteLayout.SINGLE
    }

    const val REQUEST = "{\"method\":\"getModelConfig\",\"params\":{}}"

    fun explicitSingle(response: String?): Boolean =
        response != null && NOWC.find(response)?.groupValues?.get(1)?.toDoubleOrNull() == 1.0
}

/**
 * Asks each target bulb for its model config once per session (off the capture
 * thread) and caches the white-LED count per IP. [layoutOf] never blocks: it returns
 * the cached answer, or null (keep the heuristic table) while unknown. Failed
 * probes are retried after [retryAfterMs] so a bulb that was asleep still gets
 * its proper table.
 */
internal class BulbProfileProbe(
    private val query: (String) -> String? = ::queryOverUdp,
    private val clock: () -> Long = System::currentTimeMillis,
    private val retryAfterMs: Long = 5000L,
    private val attempts: Int = 2,
    executor: java.util.concurrent.ExecutorService? = null,
    private val queryMac: (String) -> String? = ::querySystemMac,
) : AutoCloseable {
    private val results = ConcurrentHashMap<String, WhiteLayout>()
    private val inFlight = ConcurrentHashMap<String, Long>()   // ip -> started/failed at
    private val failedAt = ConcurrentHashMap<String, Long>()
    private val singleWhite = ConcurrentHashMap.newKeySet<String>()
    private val identities = ConcurrentHashMap<String, String>()
    private val checking = ConcurrentHashMap.newKeySet<String>()
    private val retryIdentity = ConcurrentHashMap<String, Long>()
    private val pool = executor ?: Executors.newSingleThreadExecutor(ThreadFactory {
        Thread(it, "WizProfileProbe").apply { isDaemon = true }
    })

    fun layoutOf(ip: String): WhiteLayout? {
        results[ip]?.let { return it }
        val now = clock()
        val failed = failedAt[ip]
        if (failed != null && now - failed < retryAfterMs) return null
        if (inFlight.putIfAbsent(ip, now) == null) {
            try {
                pool.execute { probe(ip) }
            } catch (_: Exception) {
                inFlight.remove(ip)
            }
        }
        return null
    }

    private fun probe(ip: String) {
        try {
            var layout: WhiteLayout? = null
            for (attempt in 0 until attempts) {
                val response = try { query(ip) } catch (_: Exception) { null }
                layout = ModelConfigParser.parseWhiteLayout(response)
                if (layout == WhiteLayout.SINGLE && ModelConfigParser.explicitSingle(response)) singleWhite.add(ip)
                if (layout != null) break
            }
            if (layout != null) results[ip] = layout else failedAt[ip] = clock()
        } finally {
            inFlight.remove(ip)
        }
    }

    /** Only opted-in RGBW lamps need a second, read-only identity probe. */
    fun matchesRoseLamp(ip: String, expected: String): Boolean =
        ip in singleWhite && matchesWhiteLamp(ip, expected)

    fun matchesWhiteLamp(ip: String, expected: String): Boolean {
        if (ip !in singleWhite && results[ip] != WhiteLayout.DUAL) return false
        identities[ip]?.let { return it == expected }
        if (clock() < (retryIdentity[ip] ?: 0L) || !checking.add(ip)) return false
        try {
            pool.execute {
                try {
                    val mac = try { normalizedMac(queryMac(ip)) } catch (_: Exception) { null }
                    if (mac != null) identities[ip] = mac else retryIdentity[ip] = clock() + retryAfterMs
                } finally {
                    checking.remove(ip)
                }
            }
        } catch (_: java.util.concurrent.RejectedExecutionException) {
            checking.remove(ip)
        }
        return false
    }

    override fun close() { pool.shutdownNow() }

    companion object {
        const val TIMEOUT_MS = 400

        fun queryOverUdp(ip: String): String? = request(ip, ModelConfigParser.REQUEST)

        private fun querySystemMac(ip: String): String? {
            val response = request(ip, """{"method":"getSystemConfig","params":{}}""") ?: return null
            return JSONObject(response).optJSONObject("result")?.optString("mac")
        }

        private fun request(ip: String, message: String): String? {
            DatagramSocket().use { socket ->
                socket.soTimeout = TIMEOUT_MS
                socket.connect(InetAddress.getByName(ip), 38899)
                val request = message.toByteArray(Charsets.UTF_8)
                socket.send(DatagramPacket(request, request.size))
                val buffer = ByteArray(2048)
                val reply = DatagramPacket(buffer, buffer.size)
                return try {
                    socket.receive(reply)
                    String(reply.data, 0, reply.length, Charsets.UTF_8)
                } catch (_: java.net.SocketTimeoutException) {
                    null
                }
            }
        }
    }
}
