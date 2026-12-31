package com.wizlight.app

import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.SocketException
import java.util.Collections
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BulbLinkTest {
    private fun LinkConfirmation.onReply(text: String, sentAt: Double, now: Double) =
        onReply(requireNotNull(PilotReply.parse(text)), sentAt, now)

    private fun PilotReply.matches(text: String, packet: String): Boolean? {
        val reply = parse(text) ?: return null
        return matches(reply, requireNotNull(parse(packet)).getAsJsonObject("params"))
    }

    private val red = WizOutputPolicy.packet(intArrayOf(255, 0, 0, 0, 0), 128).toByteArray()
    private val blue = WizOutputPolicy.packet(intArrayOf(0, 0, 255, 0, 0), 128).toByteArray()
    private val showsRed = reply(""""state":true,"r":255,"g":0,"b":0,"c":0,"w":0,"dimming":50""")
    private val showsBlue = reply(""""state":true,"r":0,"g":0,"b":255,"c":0,"w":0,"dimming":50""")

    private fun reply(fields: String, id: Int = 1) =
        """{"method":"getPilot","id":$id,"env":"pro","result":{"mac":"x","rssi":-60,$fields}}"""

    @Test fun matchesChannelsWhitesAndOff() {
        val packet = String(red)
        assertEquals(true, PilotReply.matches(showsRed, packet))
        assertEquals(false, PilotReply.matches(showsBlue, packet))
        assertEquals("one percent is rounding", true, PilotReply.matches(showsRed.replace(":50", ":51"), packet))
        assertEquals(false, PilotReply.matches(showsRed.replace(":50", ":53"), packet))
        val white = WizOutputPolicy.daylightPacket(128)
        assertEquals(true, PilotReply.matches(reply(""""state":true,"temp":6500,"dimming":50"""), white))
        assertEquals(false, PilotReply.matches(showsRed, white))
        val off = String(WizOutputPolicy.OFF_PACKET)
        assertEquals(true, PilotReply.matches(reply(""""state":false"""), off))
        assertEquals(false, PilotReply.matches(showsRed, off))
        assertNull("an error reply proves nothing", PilotReply.matches("""{"id":1,"error":{"code":-1}}""", off))
    }

    @Test fun copiesFollowHowFreshTheLinkIs() {
        val link = LinkConfirmation()
        assertEquals(3, link.copies(1000.0))
        link.onReply(showsRed, 994.0, 1000.0)
        assertEquals(1, link.copies(1005.0))
        assertEquals(2, link.copies(1050.0))
    }

    @Test fun resendsOnlyAColorTheLampShouldAlreadyShow() {
        val link = LinkConfirmation()
        link.onReply(showsRed, 994.0, 1000.0)
        link.expect(blue, 1001.0)
        assertNull("query predates the update", link.onReply(showsRed, 1000.5, 1006.0))
        assertNull("too early", link.onReply(showsRed, 1010.0, 1016.0))
        assertNull(link.onReply(showsRed, 1024.0, 1030.0))
        assertArrayEquals(blue, link.onReply(showsRed, 1034.0, 1040.0))
        assertNull(link.onReply(showsBlue, 1042.0, 1048.0))
        assertEquals(1, link.confirmedCount)
        assertEquals(47.0, link.lastConfirmMs, 1e-9)
        assertTrue(link.shows(blue, 1060.0))
        assertFalse(link.shows(red, 1060.0))
        assertFalse("old news", link.shows(blue, 1600.0))
    }

    @Test fun slowRepliesDoNotExtendTheWakeGraceForever() {
        val link = LinkConfirmation()
        link.onReply(showsRed, 994.0, 1000.0)
        link.expect(blue, 1001.0)
        for (i in 1..10) {
            val now = 1000.0 + i * 60
            link.onReply(showsRed, now - 10, now)
            assertEquals(minOf(i - 1, LinkConfirmation.MAX_RESENDS), link.resendCount)
        }
    }

    @Test fun errorsDoNotRenewAConfirmedColor() {
        val link = LinkConfirmation()
        link.expect(red, 1000.0)
        link.onReply(showsRed, 1001.0, 1010.0)
        link.onReply("""{"id":1,"error":{"code":-1}}""", 1990.0, 2000.0)
        assertFalse(link.shows(red, 2001.0))
        link.onReply(showsRed, 2002.0, 2008.0)
        assertTrue(link.shows(red, 2010.0))
    }

    @Test fun parseOnlyCompletePilotResults() {
        val packet = String(red)
        assertEquals(true, PilotReply.matches(showsRed.replace(":", " : "), packet))
        assertNull(PilotReply.matches(showsRed.dropLast(1), packet))
        assertNull(PilotReply.matches(showsRed + " trailing", packet))
        assertNull(PilotReply.matches(showsRed.replace("result", "error"), packet))
        assertNull(PilotReply.matches(showsRed.replace("getPilot", "setPilot"), packet))
    }

    @Test fun wakingLampGetsTimeForHeldCopiesBeforeAResend() {
        val link = LinkConfirmation()
        link.onReply(showsRed, 994.0, 1000.0)
        link.expect(blue, 1010.0)
        assertNull(link.onReply(showsRed, 1100.0, 1200.0))
        assertNull(link.onReply(showsRed, 1210.0, 1220.0))
        assertArrayEquals(blue, link.onReply(showsRed, 1230.0, 1240.0))
    }

    @Test fun holdStopsConfirmationAndResends() {
        val link = LinkConfirmation()
        link.expect(blue, 1000.0)
        link.invalidate()
        assertNull(link.onTimeout(2000.0))
        assertNull(link.onReply(showsRed, 2000.0, 2006.0))
        assertFalse(link.shows(blue, 2007.0))
    }

    @Test fun silentLampGetsBoundedCopies() {
        val link = LinkConfirmation()
        link.expect(blue, 0.0)
        val sent = (1..100).count { link.onTimeout(it * 300.0) != null }
        assertEquals(LinkConfirmation.OUTAGE_MAX_RESENDS, sent)
    }

    @Test fun resumeRequiresLatestWriteAndResetsOutageBudget() {
        val link = LinkConfirmation()
        link.expect(blue, 0.0)
        repeat(LinkConfirmation.OUTAGE_MAX_RESENDS) {
            assertArrayEquals(blue, link.onTimeout((it + 1) * 300.0))
        }
        assertNull(link.onTimeout(5000.0))
        link.expect(red, 9000.0, deferWake = true)
        link.expect(blue, 9010.0, deferWake = true)
        assertFalse(link.onFirstWrite(red))
        assertTrue(link.idle(9020.0))
        assertTrue(link.onFirstWrite(blue))
        assertFalse(link.idle(9030.0))
        assertArrayEquals(blue, link.onTimeout(9400.0))
        link.invalidate()
        assertFalse(link.onFirstWrite(blue))
        assertTrue(link.idle(9500.0))
    }

    @Test fun firstLostReadGetsOneEarlySpareOnlyAfterWrite() {
        DatagramSocket(0, InetAddress.getLoopbackAddress()).use { socket ->
            BulbLink("127.0.0.1", socket.localPort) {}.use { link ->
                link.expect(red, deferWake = true)
                link.start()
                Thread.sleep(80)
                assertEquals(0, link.queries)
                link.onFirstWrite(red)
                waitFor("first query") { link.queries > 0 }
                val start = System.nanoTime()
                waitFor("spare query") { link.queries > 1 }
                val delay = (System.nanoTime() - start) / 1_000_000
                assertTrue("spare took $delay ms", delay < 240)
                Thread.sleep(70)
                assertEquals(2, link.queries)
                waitFor("replacement after timeout") { link.queries >= 3 }
                Thread.sleep(110)
                assertEquals(3, link.queries)
                link.state.invalidate()
                Thread.sleep(330)
                assertEquals(3, link.queries)
            }
        }
    }

    @Test fun refreshOfAStillPictureIsNotActivity() {
        val link = LinkConfirmation()
        link.expect(blue, 1000.0)
        link.expect(blue.copyOf(), 5000.0)
        assertEquals(1000.0, link.lastActivityAt, 0.0)
        assertTrue(link.idle(9001.0))
        link.expect(red, 9002.0)
        assertFalse(link.idle(9003.0))
    }

    /** A loopback lamp that applies setPilot packets handed to it and answers getPilot. */
    private class FakeLamp : AutoCloseable {
        val socket = DatagramSocket(0, InetAddress.getLoopbackAddress())
        @Volatile var state = ""
        @Volatile var dropEvery = 0
        val methods: MutableSet<String> = Collections.synchronizedSet(mutableSetOf())
        private var seen = 0
        private val thread = Thread {
            val packet = DatagramPacket(ByteArray(2048), 2048)
            try {
                while (true) {
                    packet.length = 2048
                    socket.receive(packet)
                    val text = String(packet.data, 0, packet.length)
                    methods.add(text.substringAfter("\"method\":\"").substringBefore('"'))
                    if (dropEvery > 0 && ++seen % dropEvery == 0) continue
                    val id = PilotReply.id(requireNotNull(PilotReply.parse(text)))
                    val out = """{"method":"getPilot","id":$id,"result":{$state}}""".toByteArray()
                    socket.send(DatagramPacket(out, out.size, packet.socketAddress))
                }
            } catch (_: SocketException) { }
        }.apply { isDaemon = true; start() }
        override fun close() { socket.close(); thread.join(1000) }
    }

    private fun waitFor(what: String, condition: () -> Boolean) {
        val end = System.nanoTime() + 3_000_000_000L
        while (!condition()) {
            assertTrue("timed out: $what", System.nanoTime() < end)
            Thread.sleep(2)
        }
    }

    @Test fun chainConfirmsRecoversAndOnlyReads() {
        FakeLamp().use { lamp ->
            lamp.state = """"state":true,"r":255,"g":0,"b":0,"c":0,"w":0,"dimming":50"""
            lamp.dropEvery = 10
            val resent = Collections.synchronizedList(mutableListOf<String>())
            val link = BulbLink("127.0.0.1", lamp.socket.localPort) {
                resent.add(String(it))
                lamp.state = """"state":true,"r":0,"g":0,"b":255,"c":0,"w":0,"dimming":50"""
            }
            link.expect(red)
            link.start()
            waitFor("first confirmation") { link.state.confirmedCount == 1 }
            assertTrue(resent.isEmpty())
            link.expect(blue) // "lost": the lamp keeps showing red until a resend
            waitFor("recovery") { link.state.confirmedCount == 2 }
            assertEquals(listOf(String(blue)), resent.toList())
            waitFor("steady chain despite drops") { link.replies > 60 }
            assertEquals(setOf("getPilot"), lamp.methods.toSet())
            link.close()
            Thread.sleep(50)
            val stopped = link.queries
            Thread.sleep(100)
            assertEquals(stopped, link.queries)
        }
    }

    @Test fun captureHoldPausesReadsAndResumesSameColor() {
        FakeLamp().use { lamp ->
            lamp.state = """"state":true,"r":255,"dimming":50"""
            BulbLink("127.0.0.1", lamp.socket.localPort) {}.use { link ->
                link.expect(red)
                link.start()
                waitFor("confirmed") { link.shows(red) }
                link.state.invalidate()
                Thread.sleep(100)
                val queries = link.queries
                Thread.sleep(120)
                assertEquals(queries, link.queries)
                link.expect(red)
                waitFor("resumed") { link.shows(red) }
            }
        }
    }

    @Test fun linksExistOnlyForSelectedLamps() {
        BulbLinks { _, _ -> }.use { links ->
            links.expect("127.0.0.1", red)
            assertTrue(links.stats().isEmpty())
            links.setTargets(setOf("127.0.0.1"))
            links.expect("127.0.0.1", red)
            assertEquals(1, links.stats().size)
            links.setTargets(emptySet())
            assertTrue(links.stats().isEmpty())
            assertEquals(3, links.copies("127.0.0.1"))
        }
    }
}
