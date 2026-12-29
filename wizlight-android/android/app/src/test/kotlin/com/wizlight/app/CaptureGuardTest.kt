package com.wizlight.app

import org.junit.Assert.*
import org.junit.Test

class CaptureGuardTest {
    private val guard = CaptureGuard()
    private val blue = IntArray(32 * 32) { 0xff44aaff.toInt() }
    private val black = IntArray(32 * 32) { 0xff000000.toInt() }

    @Test fun localPlaybackAllowsOnlyPureBlackAndNeverOverridesAnActiveHold() {
        val guard = CaptureGuard()
        assertTrue(guard.accept(black, 32, 1, localVideo = true))
        val overlay = black.copyOf().apply { this[0] = 0xffffffff.toInt() }
        assertFalse(guard.accept(overlay, 32, 2, localVideo = true))
        assertFalse(guard.accept(black, 32, 3, localVideo = true))
        assertFalse(CaptureGuard().accept(black, 32, 1))
    }

    @Test fun noReplayOrIsolatedFlashDuringBlanks() {
        assertTrue(guard.accept(blue, 32, 5))
        assertTrue(guard.canReplay(450))
        assertFalse(guard.canReplay(901))
        repeat(10) {
            assertFalse(guard.accept(black, 32, 1000L + it * 100))
            assertFalse(guard.accept(blue, 32, 1050L + it * 100))
            assertFalse(guard.canReplay(10))
        }
        assertEquals(10, guard.rejectedFrames)
        assertEquals(1000L, guard.heldSince)
        assertTrue(guard.accept(blue, 32, 2100))
        assertNull(guard.heldSince)
    }

    @Test fun ignoresSubtitleAndEdgeControlsOrLowLevelNoise() {
        val overlay = black.copyOf()
        blue.copyInto(overlay, 0, 0, 128)
        blue.copyInto(overlay, 800, 0, 128)
        assertFalse(guard.accept(overlay, 32, 10))
        assertFalse(guard.accept(IntArray(1024) { 0xff020406.toInt() }, 32, 50))
    }

    @Test fun timingEvidenceSurvivesReturnToMenu() {
        guard.frameArrived(200)
        guard.reject(CaptureGuard.STATIC, 1101)
        guard.frameArrived(25200)
        assertTrue(guard.accept(blue, 32, 25200))
        guard.frameArrived(25230)
        assertEquals(25000L, guard.longestGapMs)
        assertEquals(24099L, guard.longestHold(30000))
        assertNull(guard.heldSince)
    }

    @Test fun acceptsLetterboxDarkColourAndGenuineBlue() {
        val movie = black.copyOf()
        blue.copyInto(movie, 256, 0, 512)
        assertTrue(guard.accept(movie, 32, 10))
        assertTrue(guard.accept(IntArray(1024) { 0xff000010.toInt() }, 32, 20))
        assertTrue(guard.accept(blue, 32, 30))
    }
}
