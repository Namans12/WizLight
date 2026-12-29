package com.wizlight.app

/**
 * Projection has no reliable per-frame DRM flag. Ignore an empty picture even
 * when player chrome, subtitles or a small logo remain visible. Never classify
 * a frame by hue. A static desktop is allowed to settle, then goes quiet.
 */
internal class CaptureGuard {
    companion object {
        const val STATIC = "No new frames (possibly static)"
    }

    var heldSince: Long? = null
        private set
    var rejectedFrames = 0
        private set
    var lastReason: String? = null
        private set
    private var recovering = false
    private var previousFrame: Long? = null
    var longestGapMs = 0L
        private set
    private var longestHoldMs = 0L

    fun frameArrived(now: Long) {
        previousFrame?.let { longestGapMs = maxOf(longestGapMs, now - it) }
        previousFrame = now
    }

    fun longestHold(now: Long): Long = maxOf(longestHoldMs, heldSince?.let { now - it } ?: 0L)

    val needsConfirmation get() = recovering

    fun reject(reason: String, now: Long): Boolean {
        recovering = false
        lastReason = reason
        val first = heldSince == null
        if (first) heldSince = now
        return first
    }

    fun accept(grid: IntArray, size: Int, now: Long, localVideo: Boolean = false): Boolean {
        val trustedBlack = localVideo && heldSince == null && grid.isNotEmpty() &&
            grid.all { it and 0xffffff == 0 }
        if (!trustedBlack && blank(grid, size)) {
            rejectedFrames++
            reject("Black or overlay only", now)
            return false
        }
        if (heldSince != null && lastReason != STATIC && !recovering) {
            recovering = true
            return false
        }
        recovering = false
        longestHoldMs = longestHold(now)
        heldSince = null
        return true
    }

    fun canReplay(ageMs: Long) = heldSince == null && ageMs in 0L..900L

    private fun blank(grid: IntArray, size: Int): Boolean {
        val start = size / 4
        val end = size - start
        val centerLimit = (end - start) * (end - start) / 50
        var lit = 0
        var center = 0
        for (i in grid.indices) {
            val pixel = grid[i]
            if ((pixel and 255) <= 6 && (pixel ushr 8 and 255) <= 6 && (pixel ushr 16 and 255) <= 6) continue
            lit++
            if (i / size in start until end && i % size in start until end) center++
            // Fast path for normal pictures. Allow larger controls at the edges.
            if (lit * 100 > grid.size * 35 || (lit * 100 > grid.size * 8 && center > centerLimit)) return false
        }
        return true
    }
}
