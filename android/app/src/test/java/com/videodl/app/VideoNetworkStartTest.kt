package com.videodl.app

import org.junit.Assert.*
import org.junit.Test

class VideoNetworkStartTest {
    private fun queued() = VideoJob(source = VideoJob.source("v", "f"), total = 100, done = 40)
        .pausedTask(100).apply {
            status = TaskStatus.QUEUED
            assertTrue(schedule())
        }

    private val callback = DownloadCallback { _, _, _, _ -> }

    @Test fun restoredBeforeNetworkReportMustNotStartOrClaimMetered() {
        for (lastMetered in listOf(false, true)) {
            val task = queued()
            assertFalse("网络未确认就放行了恢复任务", task.claimVideo(false, true, lastMetered, callback))
            assertEquals(TaskStatus.PAUSED, task.status)
            assertFalse("未确认网络却提示正在用流量", task.heldByNet)
            assertEquals(40L, task.done)
            assertTrue(task.retryWhenKnown(false))
            task.stopped()
            task.status = TaskStatus.QUEUED
            assertTrue(task.schedule())
            assertTrue(task.claimVideo(true, true, false, callback))
            assertFalse(task.waitingForNetwork)
        }
    }

    @Test fun confirmedWifiOrPermissionKeepsWorking() {
        assertTrue(queued().claimVideo(true, true, false, callback))
        assertTrue(queued().claimVideo(false, false, false, callback))
        assertTrue(queued().apply { exemptNet = true }.claimVideo(false, true, true, callback))
        val metered = queued()
        assertFalse(metered.claimVideo(true, true, true, callback))
        assertTrue(metered.heldByNet)
        assertFalse(metered.retryWhenKnown(true))
        assertTrue(metered.retryWhenKnown(false))
        val manual = queued().apply { status = TaskStatus.PAUSED }
        assertFalse(manual.retryWhenKnown(false))
        assertFalse(manual.retryWhenKnown(true))
    }
}
