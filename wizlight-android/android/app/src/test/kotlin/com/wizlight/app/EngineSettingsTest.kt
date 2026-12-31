package com.wizlight.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Drives the real [ColorSyncEngine] frame pipeline (fake clock, packets captured instead of a
 * socket) and shows that each setting reaches the engine and changes its output or behaviour,
 * and that Single / Regions mean what the UI says.
 */
class EngineSettingsTest {
    private val n = 12

    private class Rig(configure: ColorSyncEngine.() -> Unit = {}) {
        val engine = ColorSyncEngine()
        var now = 10_000L
        val batches = mutableListOf<Map<String, String>>()
        var accept = true

        init {
            engine.clock = { now }
            engine.batchSink = { payloads ->
                if (accept) batches.add(payloads.mapValues { String(it.value) })
                accept
            }
            engine.configure()
            engine.reset() // reset() seeds currentFps etc. from the settings above
        }

        fun frame(grids: Map<String, IntArray>, size: Int, stepMs: Long = 100L): Boolean {
            now += stepMs
            return engine.submitFrame(grids, size)
        }
    }

    private fun argb(r: Int, g: Int, b: Int) = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
    private fun solid(r: Int, g: Int, b: Int) = IntArray(n * n) { argb(r, g, b) }
    private fun single(r: Int, g: Int, b: Int) = mapOf("all" to solid(r, g, b))
    private fun bulb(ip: String, region: String) = ColorSyncEngine.BulbTarget(ip, region)
    private val twoLamps = listOf(bulb("10.0.0.1", "left"), bulb("10.0.0.2", "right"))

    @Test fun roseToBlueCutMatchesFreshBlueOnFirstPacket() {
        val rose = single(162, 67, 72)
        val blue = single(17, 48, 228)
        for (follow in listOf(true, false)) {
            fun rig() = Rig {
                bulbTargets = twoLamps
                brightnessFollow = follow
                minBrightness = 0
                fixedBrightness = 40
            }
            val expected = rig().also { it.frame(blue, n) }.batches.single()
            val playing = rig()
            repeat(8) { playing.frame(rose, n, 33) }
            assertTrue(playing.frame(blue, n, 33))
            assertEquals(expected, playing.batches.last())
        }
    }

    @Test fun equallyBrightHueCutSkipsIntermediateColorsInBothDirections() {
        // Same luma (~54/255) with very different RGB and brightness.
        val red = single(255, 0, 0)
        val blue = single(17, 48, 228)
        for ((from, to) in listOf(red to blue, blue to red)) {
            fun rig() = Rig { bulbTargets = twoLamps; smoothing = 0.6; brightnessFollow = true }
            val expected = rig().also { it.frame(to, n) }.batches.single()
            val playing = rig()
            repeat(8) { playing.frame(from, n, 33) }
            assertTrue(playing.frame(to, n, 33))
            assertEquals(expected, playing.batches.last())
            assertTrue(playing.engine.lastSceneCut)
        }
    }

    @Test fun smoothedTransitionQueuesItsLastShadeBeforePeriodicRefresh() {
        val red = single(65, 0, 0)
        val pink = single(65, 15, 15) // small enough not to be a cut
        fun rig() = Rig {
            bulbTargets = twoLamps
            brightnessFollow = false
            minColorDelta = 6
            smoothing = 0.18
            predictiveSmoothing = false
        }
        val expected = rig().also { it.frame(red, n) }.batches.single()
        val playing = rig()
        playing.frame(pink, n)
        repeat(24) { playing.frame(red, n, 33) }
        assertEquals(expected, playing.batches.last())
        // The fallback mapper can map the initial patch to the same packet.
        val transition = playing.batches.drop(1)
        assertTrue(transition.any { it != expected })
        assertEquals(1, transition.count { it == expected })
    }

    @Test fun colorCutDetectorIgnoresPansFadesAndFirstFrameAfterHold() {
        val rig = Rig { bulbTargets = twoLamps }
        val pixels = solid(255, 0, 0)
        pixels.fill(argb(17, 48, 228), 0, pixels.size / 2)
        rig.frame(mapOf("all" to pixels), n)
        rig.frame(mapOf("all" to pixels.reversedArray()), n)
        assertFalse(rig.engine.lastSceneCut)
        rig.engine.suspendOutput()
        for (step in 0..10) {
            rig.frame(single(255 - 20 * step, 5 * step, 20 * step), n, 33)
            assertFalse(rig.engine.lastSceneCut)
        }
    }

    @Test fun darkRedAndMutedPinkSwitchInOneUpdate() {
        val red = single(65, 0, 0)
        val pink = single(65, 25, 25)
        for ((from, to) in listOf(red to pink, pink to red)) {
            val expected = Rig { bulbTargets = twoLamps }.also { it.frame(to, n) }.batches.single()
            val playing = Rig { bulbTargets = twoLamps }
            playing.frame(from, n)
            playing.frame(to, n, 33)
            assertEquals(expected, playing.batches.last())
        }
    }

    @Test fun darkGrayFadeKeepsSmoothing() {
        val rig = Rig { bulbTargets = twoLamps }
        for (v in listOf(12, 20, 28, 36, 44, 36, 28, 20, 12)) {
            rig.frame(single(v, v, v), n, 33)
            assertFalse(rig.engine.lastSceneCut)
        }
    }

    @Test fun cutBetweenDarkShotsIsDetectedButADarkFadeIsNot() {
        val rig = Rig { bulbTargets = twoLamps }
        rig.frame(single(30, 14, 8), n, 33)
        rig.frame(single(6, 14, 30), n, 33)
        assertTrue(rig.engine.lastSceneCut)
        for (step in 0..24) {
            rig.frame(single(6 - step / 5, 14 - step / 2, 30 - step), n, 33)
            assertFalse(rig.engine.lastSceneCut)
        }
    }

    @Test fun faintTintCannotSwingSceneBrightness() {
        val levels = (0..60 step 4).map { tint ->
            val rig = Rig { bulbTargets = twoLamps; minBrightness = 0 }
            rig.frame(single(160, 160 - tint / 2, 160 - tint), n)
            rig.engine.outputBrightness
        }
        // Same end points as the desktop test: pure gray and clear tints are unchanged.
        assertEquals(95, levels.first())
        assertEquals(185, levels.last())
        assertTrue(levels.zipWithNext().all { (a, b) -> b - a in 0..20 })
    }

    @Test fun blackModesFadeHoldAndResumeAtBothLamps() {
        for (mode in listOf("cinematic", "ambient", "hold", "fixed")) {
            val rig = Rig {
                bulbTargets = twoLamps
                brightnessFollow = mode != "fixed"
                if (mode != "fixed") blackSceneMode = mode
            }
            val green = single(0, 255, 0)
            val black = single(0, 0, 0)
            assertTrue(rig.frame(green, n))
            assertFalse(rig.frame(black, n))
            assertFalse(rig.frame(black, n, 390))
            if (mode == "fixed" || mode == "hold") {
                assertFalse(rig.frame(black, n, 1500))
                assertEquals(1, rig.batches.size)
                continue
            }
            assertTrue(rig.frame(black, n, 160))
            assertTrue(rig.batches.last().values.all { it.contains("\"dimming\":55") })
            assertTrue(rig.frame(black, n, 150))
            assertEquals(2, rig.batches.last().size)
            val expected = if (mode == "cinematic") "\"state\":false" else "\"dimming\":10"
            assertTrue(rig.batches.last().values.all { it.contains(expected) })
            assertTrue(rig.frame(green, n))
            assertEquals(rig.batches.first(), rig.batches.last())
        }
    }

    @Test fun liveBlackSettingsNeverCarryLocalVideoAcrossResets() {
        val e = ColorSyncEngine()
        assertEquals("cinematic", e.blackSceneMode)
        e.requestSettings(mapOf("blackSceneMode" to "ambient", "localVideo" to true)) {
            e.liveSettings("single", 32, true, false)
        }
        e.applyPendingSettings()
        assertEquals("ambient", e.blackSceneMode)
        assertTrue(e.localVideo)
        e.reset()
        assertFalse(e.localVideo)
        assertEquals("ambient", e.blackSceneMode)
    }

    private fun Rig.singleColourOutput(grids: Map<String, IntArray> = single(200, 120, 80)): Map<String, String> {
        frame(grids, n)
        return batches.last()
    }

    // ── 1. Single vs Regions ──────────────────────────────────────────────────────────

    /** Left half red, right half blue: the whole-frame colour is a blend of both. */
    private fun splitFrame() = IntArray(n * n) { if (it % n < n / 2) argb(220, 30, 30) else argb(30, 30, 220) }

    @Test fun singleModeGivesEveryLampTheSameColourWhateverItsArea() {
        val rig = Rig { effectiveMode = "single"; bulbTargets = twoLamps }
        val out = rig.singleColourOutput(mapOf("all" to splitFrame()))
        assertEquals(2, out.size)
        assertEquals("both lamps share one packet in Single mode", out["10.0.0.1"], out["10.0.0.2"])
        assertEquals(setOf("all"), rig.engine.lastTargetColors.keys)
    }

    @Test fun singleModeIgnoresAreaAssignmentsEntirely() {
        fun run(a: String, b: String): Map<String, String> {
            val rig = Rig { effectiveMode = "single"; bulbTargets = listOf(bulb("10.0.0.1", a), bulb("10.0.0.2", b)) }
            return rig.singleColourOutput(mapOf("all" to splitFrame()))
        }
        val leftRight = run("left", "right")
        assertEquals(leftRight, run("right", "left"))
        assertEquals(leftRight, run("center", "center"))
        assertEquals(leftRight, run("top", "bottom"))
    }

    @Test fun regionsModeGivesEachLampItsOwnAreaColour() {
        val grids = mapOf(
            "all" to splitFrame(),
            "left" to solid(220, 30, 30),
            "right" to solid(30, 30, 220),
        )
        val rig = Rig { effectiveMode = "zones"; bulbTargets = twoLamps }
        val out = rig.singleColourOutput(grids)
        assertNotEquals(out["10.0.0.1"], out["10.0.0.2"])
        assertEquals(setOf("left", "right"), rig.engine.lastTargetColors.keys)
        val left = rig.engine.lastTargetColors.getValue("left")
        val right = rig.engine.lastTargetColors.getValue("right")
        assertTrue("left lamp follows the red side", left.r > left.b)
        assertTrue("right lamp follows the blue side", right.b > right.r)

        // Assignments are honoured in Regions: swap the areas and the packets swap.
        val swapped = Rig {
            effectiveMode = "zones"
            bulbTargets = listOf(bulb("10.0.0.1", "right"), bulb("10.0.0.2", "left"))
        }.singleColourOutput(grids)
        assertEquals(out["10.0.0.1"], swapped["10.0.0.2"])
        assertEquals(out["10.0.0.2"], swapped["10.0.0.1"])
    }

    @Test fun lampAreasAreKeptWhenSwitchingModes() {
        val lamps = twoLamps
        assertEquals("single", resolveSyncMode("single", lamps))
        assertEquals("zones", resolveSyncMode("zones", lamps))
        // Regions with every lamp on one area is the same as Single.
        assertEquals("single", resolveSyncMode("zones", listOf(bulb("a", "left"), bulb("b", "left"))))
        assertEquals("single", resolveSyncMode("zones", listOf(bulb("a", "left"))))
    }

    @Test fun bulbColoursForHelperSemantics() {
        val red = ColorSyncEngine.RgbColor(255, 0, 0)
        val blue = ColorSyncEngine.RgbColor(0, 0, 255)
        val avg = { colors: List<ColorSyncEngine.RgbColor> -> colors.first() }
        val single = bulbColorsFor(false, twoLamps, mapOf("all" to red), avg)
        assertEquals(mapOf("10.0.0.1" to red, "10.0.0.2" to red), single)
        val zones = bulbColorsFor(true, twoLamps, mapOf("left" to red, "right" to blue), avg)
        assertEquals(mapOf("10.0.0.1" to red, "10.0.0.2" to blue), zones)
    }

    @Test fun twoLampsOnDifferentBulbTablesCanLegitimatelyDiffer() {
        // Same colour, different table (bulb type / probe pending): payloads may differ even in
        // Single mode. The pure mapping still hands both lamps the same *colour*.
        val colours = bulbColorsFor(false, twoLamps, mapOf("all" to ColorSyncEngine.RgbColor(10, 20, 30)), { it.first() })
        assertEquals(colours["10.0.0.1"], colours["10.0.0.2"])
    }

    // ── 2. Settings reach the engine and change behaviour ─────────────────────────────

    @Test fun maxFpsSetsTheFrameRateCeiling() {
        fun fps(max: Int): Int {
            val rig = Rig { bulbTargets = twoLamps; adaptiveFps = false; maxFps = max }
            rig.frame(single(100, 100, 100), n)
            return rig.engine.currentFps
        }
        assertEquals(12, fps(12))
        assertEquals(30, fps(30))
    }

    @Test fun minFpsSetsTheStaticSceneFloorWhenAdaptive() {
        fun fps(min: Int): Int {
            val rig = Rig { bulbTargets = twoLamps; adaptiveFps = true; minFps = min; maxFps = 30 }
            repeat(3) { rig.frame(single(100, 100, 100), n) }  // static scene -> no motion
            return rig.engine.currentFps
        }
        assertEquals(6, fps(6))
        assertEquals(15, fps(15))
    }

    @Test fun adaptiveFpsTogglesBetweenFloorAndCeiling() {
        fun fps(adaptive: Boolean): Int {
            val rig = Rig { bulbTargets = twoLamps; adaptiveFps = adaptive; minFps = 8; maxFps = 24 }
            repeat(3) { rig.frame(single(100, 100, 100), n) }
            return rig.engine.currentFps
        }
        assertEquals(8, fps(true))
        assertEquals(24, fps(false))
    }

    @Test fun smoothingChangesHowFastLampsFollowAChange() {
        fun run(smoothing: Double): Pair<Double, ColorSyncEngine.RgbColor> {
            val rig = Rig { bulbTargets = twoLamps; this.smoothing = smoothing; predictiveSmoothing = false }
            rig.frame(single(120, 60, 60), n)
            rig.frame(single(150, 60, 60), n)
            return rig.engine.lastSmoothingFactor to rig.engine.currentOutputColors.getValue("10.0.0.1")
        }
        val (fastFactor, fastColour) = run(0.05)
        val (slowFactor, slowColour) = run(0.85)
        assertTrue("more smoothing -> smaller per-frame step ($fastFactor vs $slowFactor)", slowFactor < fastFactor)
        assertNotEquals(fastColour, slowColour)
    }

    @Test fun colourBoostChangesTheOutputColour() {
        fun colour(boost: Double): ColorSyncEngine.RgbColor {
            val rig = Rig { bulbTargets = twoLamps; colorBoost = boost }
            rig.frame(single(200, 120, 80), n)
            return rig.engine.lastTargetColors.getValue("all")
        }
        val flat = colour(1.0)
        val boosted = colour(1.8)
        assertNotEquals(flat, boosted)
        assertTrue("boost raises saturation", boosted.r - boosted.b > flat.r - flat.b)
    }

    @Test fun edgeWeightShiftsTheColourTowardTheScreenEdges() {
        // Red border, blue middle: more edge weight must pull the extracted colour toward red.
        val frame = IntArray(n * n) {
            val x = it % n; val y = it / n
            val edge = x < 2 || y < 2 || x >= n - 2 || y >= n - 2
            if (edge) argb(210, 40, 40) else argb(40, 40, 210)
        }
        fun colour(weight: Double): ColorSyncEngine.RgbColor {
            val rig = Rig { bulbTargets = twoLamps; edgeWeight = weight; colorAlgorithm = "weighted"; colorBoost = 1.0 }
            rig.frame(mapOf("all" to frame), n)
            return rig.engine.lastTargetColors.getValue("all")
        }
        val low = colour(1.0)
        val high = colour(2.5)
        assertNotEquals(low, high)
        assertTrue("edge weight pulls toward the red border", high.r - high.b > low.r - low.b)
    }

    @Test fun algorithmSettingChangesTheExtractedColour() {
        // Mostly dull grey with a small saturated patch: extractors disagree.
        val frame = IntArray(n * n) { if (it < 16) argb(240, 20, 20) else argb(90, 90, 100) }
        fun colour(algorithm: String): ColorSyncEngine.RgbColor {
            val rig = Rig { bulbTargets = twoLamps; colorAlgorithm = algorithm; colorBoost = 1.0 }
            rig.frame(mapOf("all" to frame), n)
            return rig.engine.lastTargetColors.getValue("all")
        }
        val results = listOf("auto", "weighted", "histogram", "kmeans").associateWith(::colour)
        assertTrue("at least two algorithms differ: $results", results.values.toSet().size > 1)
        assertNotEquals(results["weighted"], results["histogram"])
    }

    @Test fun algorithmNamesAreNormalised() {
        val engine = ColorSyncEngine()
        for (name in listOf("auto", "weighted", "kmeans", "histogram")) assertEquals(name, engine.normalizeAlgorithm(name))
        assertEquals("auto", engine.normalizeAlgorithm("nonsense"))
    }

    @Test fun minBrightnessIsTheDarkSceneFloor() {
        fun brightness(floor: Int): Int {
            val rig = Rig { bulbTargets = twoLamps; minBrightness = floor }
            rig.frame(single(70, 25, 25), n)
            return rig.engine.outputBrightness
        }
        assertTrue(brightness(60) > brightness(10))
    }

    @Test fun followBrightnessOffPinsBrightnessAtFull() {
        fun brightness(follow: Boolean): Int {
            val rig = Rig { bulbTargets = twoLamps; brightnessFollow = follow }
            rig.frame(single(70, 25, 25), n)
            return rig.engine.outputBrightness
        }
        assertEquals(255, brightness(false))
        assertTrue(brightness(true) < 255)
    }

    @Test fun balancedGrayChangesOnlyNeutralFramesAtZeroFloor() {
        for ((level, expected) in listOf(80 to 35, 166 to 100, 220 to 180)) {
            val rig = Rig { bulbTargets = twoLamps; minBrightness = 0; brightnessFollow = true }
            assertTrue(rig.frame(single(level, level, level), n))
            assertEquals(expected, rig.engine.outputBrightness)
        }
        for ((green, expected) in listOf(50 to 50, 255 to 255)) {
            val rig = Rig { bulbTargets = twoLamps; minBrightness = 0; brightnessFollow = true }
            assertTrue(rig.frame(single(0, green, 0), n))
            assertEquals(expected, rig.engine.outputBrightness)
        }
    }

    @Test fun fixedLevelIsIndependentOfSceneAndRegion() {
        val rig = Rig { bulbTargets = twoLamps; brightnessFollow = false; fixedBrightness = 40 }
        for (level in listOf(255, 50, 210)) {
            rig.frame(single(0, level, 0), n)
            assertEquals(102, rig.engine.outputBrightness)
        }
        val zones = mapOf("left" to (0.2 to 50), "right" to (1.0 to 255))
        val dimming = ZoneDimming()
        assertEquals(setOf(102), dimming.update(zones, 20, false, 40).values.toSet())
        assertEquals(2, dimming.update(zones, 20, true, 40).values.toSet().size)
    }

    @Test fun minColourDeltaGatesWhichChangesAreSent() {
        fun resent(delta: Int): Boolean {
            val rig = Rig {
                bulbTargets = twoLamps; minColorDelta = delta; smoothing = 0.05
                predictiveSmoothing = false; adaptiveFps = false; brightnessFollow = false
            }
            assertTrue(rig.frame(single(180, 90, 90), n))
            return rig.frame(single(200, 90, 90), n)  // modest change, no scene cut
        }
        assertTrue("small delta sends the change", resent(2))
        assertFalse("large delta suppresses it", resent(48))
    }

    @Test fun minColourDeltaFeedsTheThresholdTheDiagnosticsShow() {
        fun threshold(delta: Int, adaptive: Boolean): Int {
            val rig = Rig { bulbTargets = twoLamps; minColorDelta = delta; adaptiveFps = adaptive }
            rig.frame(single(100, 100, 100), n)
            return rig.engine.lastDeltaThreshold
        }
        assertEquals(8, threshold(8, adaptive = false))
        assertEquals(20, threshold(20, adaptive = false))
        // Adaptive adds up to a profile-dependent slack on static scenes (6 generic, 5 wide-gamut HDR):
        // delta 8 on the user's tablet reads as 13.
        assertEquals(14, threshold(8, adaptive = true))
    }

    @Test fun adaptiveFpsAlsoWidensTheDeltaOnStaticScenes() {
        fun threshold(adaptive: Boolean): Int {
            val rig = Rig { bulbTargets = twoLamps; minColorDelta = 8; adaptiveFps = adaptive }
            rig.frame(single(100, 100, 100), n)
            return rig.engine.lastDeltaThreshold
        }
        assertTrue(threshold(true) > threshold(false))
    }

    @Test fun wideGamutProfileShowsThirteenOnAStaticSceneAtDelta8() {
        val rig = Rig {
            bulbTargets = twoLamps; minColorDelta = 8; adaptiveFps = true
            deviceProfile = ColorSyncEngine.DeviceProfile.WIDE_GAMUT_HDR
        }
        rig.frame(single(100, 100, 100), n)
        assertEquals(13, rig.engine.lastDeltaThreshold)  // 8 + round(5)
    }

    @Test fun predictiveSmoothingLeadsTheTargetOnSteadyChange() {
        fun colour(predictive: Boolean): ColorSyncEngine.RgbColor {
            val rig = Rig { bulbTargets = twoLamps; predictiveSmoothing = predictive; smoothing = 0.05; adaptiveFps = false }
            rig.frame(single(100, 60, 60), n)
            rig.frame(single(120, 60, 60), n)
            return rig.engine.currentOutputColors.getValue("10.0.0.1")
        }
        assertNotEquals(colour(true), colour(false))
    }

    @Test fun syncProfileChangesSmoothingAndThreshold() {
        fun run(profile: String): Pair<Double, Int> {
            val rig = Rig { bulbTargets = twoLamps; syncProfile = profile; smoothing = 0.5 }
            rig.frame(single(120, 60, 60), n)
            rig.frame(single(140, 60, 60), n)
            return rig.engine.lastSmoothingFactor to rig.engine.lastDeltaThreshold
        }
        val auto = run("auto")
        val cinema = run("cinema")
        val action = run("action")
        assertTrue("action responds faster than auto", action.first > auto.first)
        assertTrue("cinema settles slower than auto", cinema.first < auto.first)
        assertTrue("action sends smaller changes", action.second < auto.second)
        assertTrue("cinema holds back more", cinema.second > auto.second)
    }

    @Test fun syncProfileNamesAreNormalised() {
        val engine = ColorSyncEngine()
        assertEquals("cinema", engine.normalizeSyncProfile("CINEMA"))
        assertEquals("action", engine.normalizeSyncProfile("action"))
        assertEquals("auto", engine.normalizeSyncProfile("nope"))
    }

    @Test fun explicitSourceColourSpaceChangesTheColour() {
        fun colour(space: String): ColorSyncEngine.RgbColor {
            val rig = Rig {
                bulbTargets = twoLamps; colorBoost = 1.0
                requestedColorSpace = space; requestedHdrToneMapping = false; applyRequestedColorSpace()
            }
            rig.frame(single(40, 200, 90), n)
            return rig.engine.lastTargetColors.getValue("all")
        }
        val srgb = colour("srgb")
        assertNotEquals(srgb, colour("display-p3"))
        assertNotEquals(srgb, colour("rec2020"))
    }

    @Test fun autoSourceColourSpaceForcesToneMappingOff() {
        val engine = ColorSyncEngine()
        engine.requestedColorSpace = "auto"
        engine.requestedHdrToneMapping = true
        engine.applyRequestedColorSpace()
        assertEquals("srgb", engine.sourceColorSpace)
        assertFalse("the user's diagnostics: HDR tone map false even with the switch on", engine.hdrToneMapping)
    }

    @Test fun explicitSourceColourSpaceHonoursTheToneMappingSwitch() {
        val engine = ColorSyncEngine()
        engine.requestedColorSpace = "rec2020"
        engine.requestedHdrToneMapping = true
        engine.applyRequestedColorSpace()
        assertEquals("rec2020", engine.sourceColorSpace)
        assertTrue(engine.hdrToneMapping)
    }

    @Test fun hdrToneMappingChangesTheColourWhenAColourSpaceIsChosen() {
        fun colour(tone: Boolean): ColorSyncEngine.RgbColor {
            val rig = Rig {
                bulbTargets = twoLamps; colorBoost = 1.0
                requestedColorSpace = "rec2020"; requestedHdrToneMapping = tone; applyRequestedColorSpace()
            }
            rig.frame(single(230, 200, 150), n)
            return rig.engine.lastTargetColors.getValue("all")
        }
        assertNotEquals(colour(false), colour(true))
    }

    @Test fun hdrAwareCaptureOutputBypassesTheSecondConversion() {
        // HDR capture converts PQ -> sRGB itself; the engine must then not convert again.
        fun colour(captured: Boolean): ColorSyncEngine.RgbColor {
            val rig = Rig {
                bulbTargets = twoLamps; colorBoost = 1.0
                requestedColorSpace = "rec2020"; requestedHdrToneMapping = true; applyRequestedColorSpace()
                capturedPixelsAreSrgb = captured
            }
            rig.frame(single(230, 200, 150), n)
            return rig.engine.lastTargetColors.getValue("all")
        }
        assertNotEquals(colour(false), colour(true))
    }

    // ── 3. HDR capture reader gating / reporting ──────────────────────────────────────

    @Test fun hdrGateAttemptsOnlyWhenRequestedOnAndroid14WithAnHdrDisplay() {
        val g = CaptureFormatPolicy::hdrGate
        assertEquals(CaptureFormatPolicy.HdrGate.NOT_REQUESTED, g(false, false, 34, true, false))
        assertEquals(CaptureFormatPolicy.HdrGate.ALREADY_FELL_BACK, g(true, true, 34, true, false))
        assertEquals(CaptureFormatPolicy.HdrGate.SDK_TOO_OLD, g(true, false, 33, true, false))
        assertEquals(CaptureFormatPolicy.HdrGate.DISPLAY_NOT_HDR, g(true, false, 34, false, false))
        assertEquals(CaptureFormatPolicy.HdrGate.ATTEMPT, g(true, false, 34, true, false))
        assertEquals(CaptureFormatPolicy.HdrGate.ATTEMPT, g(true, false, 35, false, true))
    }

    @Test fun skippedOrRejectedHdrReaderIsNeverReportedAsPlainRgba8888() {
        assertEquals("rgba8888", CaptureFormatPolicy.sdrBufferLabel(false, null))
        assertEquals("rgba8888 (HDR unavailable)", CaptureFormatPolicy.sdrBufferLabel(true, null))
        assertEquals(
            "rgba8888 (HDR unavailable: needs Android 14)",
            CaptureFormatPolicy.sdrBufferLabel(true, CaptureFormatPolicy.HdrGate.SDK_TOO_OLD.reason),
        )
    }

    // ── native argument keys: Dart settings -> Intent extras ───────────────────────────

    @Test fun extraKeysMatchTheKeysDartSends() {
        val dartKeys = setOf(
            "mode", "minFps", "maxFps", "smoothing", "sampleSize", "colorBoost", "edgeWeight",
            "colorAlgorithm", "minBrightness", "minColorDelta", "adaptiveFps", "predictiveSmoothing",
            "ignoreLetterbox", "sourceColorSpace", "hdrToneMapping", "hdrCapture", "syncProfile",
            "brightnessFollow", "fixedBrightness",
        )
        val extras = setOf(
            ScreenCaptureService.EXTRA_MODE, ScreenCaptureService.EXTRA_MIN_FPS, ScreenCaptureService.EXTRA_MAX_FPS,
            ScreenCaptureService.EXTRA_SMOOTHING, ScreenCaptureService.EXTRA_SAMPLE_SIZE,
            ScreenCaptureService.EXTRA_COLOR_BOOST, ScreenCaptureService.EXTRA_EDGE_WEIGHT,
            ScreenCaptureService.EXTRA_COLOR_ALGORITHM, ScreenCaptureService.EXTRA_MIN_BRIGHTNESS,
            ScreenCaptureService.EXTRA_MIN_COLOR_DELTA, ScreenCaptureService.EXTRA_ADAPTIVE_FPS,
            ScreenCaptureService.EXTRA_PREDICTIVE_SMOOTHING, ScreenCaptureService.EXTRA_IGNORE_LETTERBOX,
            ScreenCaptureService.EXTRA_SOURCE_COLOR_SPACE, ScreenCaptureService.EXTRA_HDR_TONE_MAPPING,
            ScreenCaptureService.EXTRA_HDR_CAPTURE, ScreenCaptureService.EXTRA_SYNC_PROFILE,
            ScreenCaptureService.EXTRA_BRIGHTNESS_FOLLOW, ScreenCaptureService.EXTRA_FIXED_BRIGHTNESS,
        )
        assertEquals(dartKeys, extras)
    }

    @Test fun projectionHoldsOutputAcrossOverlayAndPulsesThenSnapsToNewMovie() {
        val rig = Rig { bulbTargets = twoLamps }
        val guard = CaptureGuard()
        fun project(grid: IntArray) {
            val held = guard.heldSince != null
            if (guard.accept(grid, n, rig.now)) rig.frame(mapOf("all" to grid), n)
            else if (!held) rig.engine.suspendOutput()
            rig.now += 125
        }
        project(solid(255, 0, 0))
        assertEquals(1, rig.batches.size)
        val overlay = solid(0, 0, 0).apply { for (i in 0 until n) this[i] = argb(40, 159, 250) }
        repeat(40) {
            project(overlay)
            project(solid(40, 159, 250))
            project(solid(0, 0, 0))
        }
        assertEquals(1, rig.batches.size)
        repeat(2) { project(solid(0, 255, 0)) }
        val fresh = Rig { bulbTargets = twoLamps }
        assertEquals(fresh.singleColourOutput(single(0, 255, 0)), rig.batches.last())
        assertEquals(2, rig.batches.size)
    }

    @Test fun pqCaptureReportsTheActualPostConversionPath() {
        val engine = ColorSyncEngine()
        engine.sourceColorSpace = "rec2020"
        engine.hdrToneMapping = true
        engine.capturedPixelsAreSrgb = true
        assertEquals("srgb", engine.statusExtras()["sourceColorSpace"])
        assertEquals(false, engine.statusExtras()["hdrToneMapping"])
        engine.capturedPixelsAreSrgb = false
        assertEquals("rec2020", engine.statusExtras()["sourceColorSpace"])
        assertEquals(true, engine.statusExtras()["hdrToneMapping"])
    }
}
