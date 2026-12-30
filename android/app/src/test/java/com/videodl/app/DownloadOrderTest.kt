package com.videodl.app

import org.junit.Assert.*
import org.junit.Test

class DownloadOrderTest {
    private fun video(id: Long, time: Long) =
        VideoJob(created = time, title = "视频$id").pausedTask(id)

    private fun batch(id: Long, time: Long) =
        PanBatch(id, "test", "文件$id", "", "", emptyList(), time, "active")

    @Test fun newestVideoAboveOlderDownloadsAndProgressDoesNotReorder() {
        val previous = (40L downTo 1L).map { video(it, it).apply { status = TaskStatus.DONE } }
        val fresh = video(41, 41).apply { status = TaskStatus.RUNNING }
        val tasks = listOf(fresh) + previous
        assertEquals(tasks, downloadEntries(tasks, emptyList()))
        fresh.progress = .6f
        previous.last().status = TaskStatus.RUNNING
        assertEquals(tasks, downloadEntries(tasks, emptyList()))
        assertEquals(41L, fresh.newJob().created)
    }

    @Test fun mergeBothQueuesByOriginalTimeWithoutChangingThem() {
        // 重开后旧视频的进程内编号可能更大，不能用它当时间。不同来源的编号也可能相同。
        val videos = listOf(video(1, 4), video(2, 2))
        val files = listOf(batch(1, 1), batch(2, 3))
        val order = listOf("t1", "b2", "t2", "b1")
        assertEquals(order, downloadEntries(videos, files).map { it.listKey })
        assertEquals(listOf("b3") + order, downloadEntries(videos, files + batch(3, 5)).map { it.listKey })
        assertEquals(listOf(1L, 2L), videos.map { it.id })
        assertEquals(listOf(1L, 2L), files.map { it.id })
        assertTrue(downloadEntries(emptyList(), emptyList()).isEmpty())
    }

    @Test fun clockCorrectionAfterRestartKeepsNewEntryFirstAndPreservesRealDate() {
        val future = System.currentTimeMillis() + 60000
        val saved = batch(2, future)
        val video = video(1, future + 1)
        val order = DownloadClock()
        order.restore(listOf(saved))
        order.restore(listOf(video))
        val now = System.currentTimeMillis()
        val fresh = PanBatch(3, "test", "新文件", "", "", emptyList(), now, "active", order.next())
        val restored = PanBatch.from(fresh.toJson())
        assertEquals(now, restored.ts)
        assertEquals(fresh.addedAt, restored.addedAt)
        assertEquals(listOf(restored, video, saved), downloadEntries(listOf(video), listOf(saved, restored)))
    }

    @Test fun sameMillisecondKeepsLegacyOrderAndNewEntriesGetDistinctTimes() {
        val videos = listOf(video(3, 10), video(2, 10))
        val files = listOf(batch(4, 10), batch(5, 10))
        assertEquals(videos, downloadEntries(videos, emptyList()))
        assertEquals(files.reversed(), downloadEntries(emptyList(), files))
        val clock = DownloadClock()
        val times = List(100) { clock.next() }
        assertTrue(times.zipWithNext().all { (a, b) -> b > a })
    }
}
