package com.wizlight.app

import org.junit.Assert.*
import org.junit.Test

class WizOutputPolicyTest {
    @Test fun shadowCutsSkipTheRampButGradualFadesStillSmooth() {
        val dimmer = DimmingPolicy()
        fun follow(value: Int) = dimmer.value(value / 255.0, 0, value, true)
        assertEquals(26, follow(25))
        assertEquals(65, follow(65))
        assertEquals(26, follow(25))
        for (v in 30..60 step 5) follow(v)
        assertTrue(follow(65) in 36..64)
        assertEquals(102, dimmer.value(0.1, 0, 25, false, 40))
        assertEquals(65, follow(65))
    }

    @Test fun followsSceneAndKeepsHueSeparateFromBrightness() {
        assertArrayEquals(intArrayOf(255, 128, 0), WizOutputPolicy.normalize(intArrayOf(100, 50, 0)))
        assertEquals(255, DimmingPolicy().value(1.0, 20, 255, true))
        assertEquals(165, DimmingPolicy().value(0.5, 20, 255, true))
        assertEquals(26, DimmingPolicy().value(0.02, 20, 8, true))
        assertEquals(255, DimmingPolicy().value(0.0, 20, 0, false))
    }
    @Test fun lowFloorTracksDarkGraysAndGreensAndLeavesFixedLevelAlone() {
        for ((value, expected) in listOf(50 to 50, 80 to 80, 166 to 190, 220 to 230, 255 to 255)) {
            assertEquals(expected, DimmingPolicy().value(value / 255.0, 0, value, true))
            assertEquals(102, DimmingPolicy().value(value / 255.0, 0, value, false, 40))
        }
        val zones = mapOf("left" to (50 / 255.0 to 50), "right" to (1.0 to 255))
        assertEquals(mapOf("left" to 50, "right" to 255), ZoneDimming().update(zones, 0, true))
        assertEquals(110, DimmingPolicy().value(50 / 255.0, 43, 50, true))
        assertEquals(135, DimmingPolicy().value(80 / 255.0, 43, 80, true))
    }

    @Test fun graysDimSeparatelyFromSaturatedColors() {
        for ((value, expected) in listOf(80 to 35, 166 to 100, 220 to 180, 255 to 255)) {
            assertEquals(expected, DimmingPolicy().value(value / 255.0, 0, value, true, neutral = 1.0))
            assertEquals(102, DimmingPolicy().value(value / 255.0, 0, value, false, 40, 1.0))
        }
        val zones = mapOf("left" to (80 / 255.0 to 80), "right" to (80 / 255.0 to 80))
        assertEquals(mapOf("left" to 35, "right" to 80),
            ZoneDimming().update(zones, 0, true, neutral = mapOf("left" to 1.0)))
        assertEquals(135, DimmingPolicy().value(80 / 255.0, 43, 80, true, neutral = 1.0))
    }

    @Test fun daylightOnlyForNeutralDriveAndMatchesBalancedGrays() {
        assertTrue(WizOutputPolicy.isNeutralDrive(255, 254, 255))
        assertFalse(WizOutputPolicy.isNeutralDrive(0, 0, 0))
        assertFalse(WizOutputPolicy.isNeutralDrive(255, 249, 240))
        assertFalse(WizOutputPolicy.isNeutralDrive(0, 255, 0))
        for ((drive, percent) in listOf(35 to 14, 100 to 39, 180 to 71)) {
            assertEquals("""{"method":"setPilot","params":{"state":true,"temp":6500,"dimming":$percent}}""",
                WizOutputPolicy.daylightPacket(drive))
        }
    }

    @Test fun packetIncludesWhitesAndGlobalDimmingButOffDoesNot() {
        val packet = WizOutputPolicy.packet(intArrayOf(8, 16, 24, 32, 40), 102)
        assertTrue(packet.contains("\"c\":32,\"w\":40,\"dimming\":40"))
        val off = WizOutputPolicy.packet(IntArray(5), 102)
        assertTrue(off.contains("\"state\":false"))
        assertFalse(off.contains("dimming"))
    }
    @Test fun dimmingSmoothingResetsBetweenSessions() {
        val dim = DimmingPolicy()
        dim.value(1.0, 20, 255, true)
        assertTrue(dim.value(.1, 20, 255, true) > DimmingPolicy().value(.1, 20, 255, true))
        dim.reset()
        assertEquals(DimmingPolicy().value(.1, 20, 255, true), dim.value(.1, 20, 255, true))
    }
}
