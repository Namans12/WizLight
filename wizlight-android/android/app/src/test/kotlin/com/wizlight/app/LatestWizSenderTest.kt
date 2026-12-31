package com.wizlight.app

import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LatestWizSenderTest {
    @Test fun targetChangeDropsOldBatchAndRetries() {
        val calls = Collections.synchronizedList(mutableListOf<String>())
        val fresh = CountDownLatch(1)
        lateinit var sender: LatestWizSender
        sender = LatestWizSender({ ip, _ ->
            calls.add(ip)
            if (ip == "old") {
                sender.invalidate()
                sender.offer("remaining", byteArrayOf(1))
            }
            if (ip == "remaining") fresh.countDown()
        }, {})
        try {
            sender.offerBatch(linkedMapOf("old" to byteArrayOf(1), "excluded" to byteArrayOf(2)))
            assertTrue(fresh.await(2, TimeUnit.SECONDS))
        } finally {
            sender.close()
        }
        assertEquals(1, calls.count { it == "old" })
        assertFalse(calls.contains("excluded"))
    }

    @Test fun batchSendsEveryFirstPacketBeforeAnyRetries() {
        val calls = Collections.synchronizedList(mutableListOf<String>())
        val firstRetries = CountDownLatch(3)
        val sender = LatestWizSender({ ip, _ ->
            calls.add(ip)
            firstRetries.countDown()
        }, {}, retryGapMs = 10)
        try {
            assertTrue(sender.offerBatch(linkedMapOf("a" to byteArrayOf(1), "b" to byteArrayOf(2))))
            assertTrue(firstRetries.await(2, TimeUnit.SECONDS))
        } finally {
            sender.close()
        }
        assertEquals(listOf("a", "b"), calls.take(2))
    }
    @Test fun pendingUpdatesAreCoalescedPerLightAndOldRetriesStop() {
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val updated = CountDownLatch(2)
        val calls = Collections.synchronizedList(mutableListOf<String>())
        val sender = LatestWizSender({ ip, bytes ->
            val value = String(bytes)
            calls.add("$ip:$value")
            if (ip == "a" && value == "old") {
                entered.countDown()
                assertTrue(release.await(2, TimeUnit.SECONDS))
            }
            if (value == "new" || ip == "b") updated.countDown()
        }, {}, retryGapMs = 5)
        try {
            assertTrue(sender.offer("a", "old".toByteArray()))
            assertTrue(entered.await(2, TimeUnit.SECONDS))
            sender.offer("a", "stale".toByteArray())
            sender.offer("a", "new".toByteArray())
            sender.offer("b", "other".toByteArray())
            release.countDown()
            assertTrue(updated.await(2, TimeUnit.SECONDS))
        } finally {
            release.countDown()
            sender.close()
        }
        assertEquals(1, calls.count { it == "a:old" })
        assertFalse(calls.contains("a:stale"))
        assertTrue(calls.contains("a:new"))
        assertTrue(calls.contains("b:other"))
        assertFalse(sender.offer("a", "late".toByteArray()))
    }

    private class FakeLink(var copies: Int = 1, var showing: Boolean = false) : LinkObserver {
        val expected = Collections.synchronizedList(mutableListOf<String>())
        @Volatile var invalidated = 0
        override fun expect(ip: String, packet: ByteArray) { expected.add(String(packet)) }
        override fun onFirstWrite(ip: String, packet: ByteArray) {}
        override fun shows(ip: String, packet: ByteArray) = showing
        override fun copies(ip: String) = copies
        override fun invalidate() { invalidated++ }
    }

    @Test fun linkDecidesCopiesAndSkipsConfirmedRefreshes() {
        val calls = Collections.synchronizedList(mutableListOf<String>())
        val link = FakeLink()
        val sender = LatestWizSender({ _, bytes -> calls.add(String(bytes)) }, {}, retryGapMs = 1, link = link)
        fun send(value: String) { sender.offer("a", value.toByteArray()); Thread.sleep(80) }
        try {
            send("one")
            assertEquals(listOf("one"), calls.toList())
            link.showing = true
            send("one")
            assertEquals("a confirmed refresh is not sent", 1, calls.size)
            link.copies = 2
            send("two")
            assertEquals("a new color is always sent", listOf("one", "two", "two"), calls.toList())
            assertEquals(listOf("one", "two"), link.expected.toList())
        } finally {
            sender.close()
        }
    }

    @Test fun linkCanRepeatOnlyTheLatestColorAndNeverAfterAHoldOrStop() {
        val calls = Collections.synchronizedList(mutableListOf<String>())
        val link = FakeLink()
        val sender = LatestWizSender({ _, bytes -> calls.add(String(bytes)) }, {}, link = link)
        sender.offer("a", "old".toByteArray()); Thread.sleep(80)
        sender.offer("a", "new".toByteArray()); Thread.sleep(80)
        assertFalse(sender.resendIfLatest("a", "old".toByteArray()))
        assertTrue(sender.resendIfLatest("a", "new".toByteArray()))
        sender.invalidate()
        assertEquals(1, link.invalidated)
        assertFalse(sender.resendIfLatest("a", "new".toByteArray()))
        sender.offer("a", "new".toByteArray()); Thread.sleep(80)
        sender.close()
        assertFalse(sender.resendIfLatest("a", "new".toByteArray()))
        assertEquals(listOf("old", "new", "new", "new"), calls.toList())
    }

    @Test fun pausedReaderResumesOnlyAfterFirstSocketAttemptEvenOnFailure() {
        for (fail in listOf(false, true)) {
            val calls = Collections.synchronizedList(mutableListOf<String>())
            val resumed = CountDownLatch(1)
            val link = object : LinkObserver {
                override fun expect(ip: String, packet: ByteArray) { calls.add("register") }
                override fun onFirstWrite(ip: String, packet: ByteArray) {
                    calls.add("resume")
                    resumed.countDown()
                }
                override fun shows(ip: String, packet: ByteArray) = false
                override fun copies(ip: String) = 1
                override fun invalidate() {}
            }
            LatestWizSender({ _, _ ->
                calls.add("write")
                if (fail) throw java.io.IOException("offline")
            }, {}, link = link).use { sender ->
                sender.offer("a", byteArrayOf(1))
                assertTrue(resumed.await(2, TimeUnit.SECONDS))
                assertEquals(listOf("register", "write", "resume"), calls.toList())
            }
        }
    }

    @Test fun reportsSendFailures() {
        val failure = CountDownLatch(1)
        val sender = LatestWizSender({ _, _ -> throw IllegalStateException("offline") },
            { if (it != null) failure.countDown() })
        try {
            sender.offer("a", byteArrayOf(1))
            assertTrue(failure.await(2, TimeUnit.SECONDS))
        } finally {
            sender.close()
        }
    }

    @Test fun callbackFailureDoesNotStopWorker() {
        val completed = CountDownLatch(2)
        val sender = LatestWizSender({ _, _ -> completed.countDown() },
            { throw IllegalStateException("diagnostic callback failed") })
        try {
            sender.offerBatch(linkedMapOf("a" to byteArrayOf(1), "b" to byteArrayOf(2)))
            assertTrue(completed.await(2, TimeUnit.SECONDS))
        } finally {
            sender.close()
        }
    }
}
