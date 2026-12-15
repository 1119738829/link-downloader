package com.videodl.app

import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.OutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class EnginePipeTest {
    @Test fun closeScreenWhileSavingTasks() {
        val events = mutableListOf<String>()
        val old = EngineReply({ r, _ -> events.add("saved $r") }, { _, _ -> events.add("old") })
        val next = EngineReply(null) { _, _ -> events.add("next") }
        old.detach()
        old.deliver("task1", "")
        next.deliver(null, "error")
        assertEquals(listOf("saved task1", "next"), events)
    }

    @Test fun failedServiceStartStillReleasesUi() {
        var released = false
        val result = EngineReply({ _, _ -> throw IllegalStateException("service") }) { _, _ -> released = true }
        runCatching { result.deliver("saved", "") }
        assertTrue(released)
    }

    @Test fun confirmedAfterTimeout() {
        val events = mutableListOf<String>()
        val reply = EngineReply({ r, e -> if (e.isEmpty()) events.add("saved $r") }, { _, e -> events.add("screen $e") })
        val late = reply.withoutScreen()
        reply.deliver(null, "timeout")
        late.deliver("job", "")
        assertEquals(listOf("screen timeout", "saved job"), events)
    }

    @Test fun timeouts() {
        assertEquals(3000L, engineTimeout("detect"))
        assertEquals(3000L, engineTimeout("tgDetect"))
        assertEquals(15_000L, engineTimeout("listTasks"))
        assertEquals(3600_000L, engineTimeout("tgScan"))
        assertEquals(90_000L, engineTimeout("other"))
    }

    @Test fun backpressureAndDeadlines() {
        var now = 0L
        val blocked = CountDownLatch(1)
        val resume = CountDownLatch(1)
        val expired = CountDownLatch(1)
        val closed = CountDownLatch(1)
        val owner = Thread.currentThread()
        val actual = ByteArrayOutputStream()
        val target = object : OutputStream() {
            override fun write(b: Int) {
                check(Thread.currentThread() !== owner)
                blocked.countDown()
                check(resume.await(5, TimeUnit.SECONDS))
                actual.write(b)
            }
            override fun close() { closed.countDown() }
        }
        val pipe = EnginePipe(target) { now }
        val errors = mutableListOf<String>()
        try {
            pipe.send("first", 100, { true }) { errors += "first" }
            assertTrue(blocked.await(5, TimeUnit.SECONDS))
            pipe.send("too late", 50, { true }) { expired.countDown() }
            pipe.send("canceled", 100, { false }) { errors += "canceled" }
            pipe.send("last", 100, { true }) { errors += "last" }
            pipe.finish()
            now = 75
            resume.countDown()
            assertTrue(expired.await(5, TimeUnit.SECONDS))
            assertTrue(closed.await(5, TimeUnit.SECONDS))
            assertEquals("firstlast", actual.toString())
            assertEquals(emptyList<String>(), errors)
        } finally {
            resume.countDown()
            pipe.close()
        }
    }

    @Test fun failedAndClosedPipe() {
        val errors = CountDownLatch(2)
        val pipe = EnginePipe(object : OutputStream() {
            override fun write(b: Int) { throw IOException() }
        }) { 1 }
        pipe.send("x", 100, { true }) { errors.countDown() }
        pipe.finish()
        pipe.send("y", 100, { true }) { errors.countDown() }
        assertTrue(errors.await(5, TimeUnit.SECONDS))
    }
}
