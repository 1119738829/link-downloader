package com.videodl.app

import org.junit.Assert.*
import org.junit.Test
import java.io.File

class VideoJobsTest {
    private val hash = "a".repeat(64)
    private val token = """[1, 42, "$hash", "$hash"]"""
    private fun isolated(run: (File, VideoJobs) -> Unit) {
        val base = kotlin.io.path.createTempDirectory().toFile()
        try { run(base, VideoJobs(base)) } finally { base.deleteRecursively() }
    }

    @Test fun removeStoppedTaskPreservesAddedAndReplacedFiles() = isolated { base, jobs ->
        val row = jobs.fresh(VideoJob(token = token))
        val work = jobs.owned(row)!!
        val running = jobs.beginAttempt(row, work)!!
        val keep = File(work, "one.mp4.part").apply { writeText("original") }
        val moved = File(base, "moved")
        val own = File(work, "audio.mp4.part").apply { writeText("partial") }
        val paused = jobs.finishAttempt(running).copy(state = TaskStatus.PAUSED, done = 15)
        jobs.write(paused)
        val stamp = keep.lastModified()
        assertTrue(keep.renameTo(moved))
        keep.writeText("personal")
        assertTrue(keep.setLastModified(stamp))
        val extra = File(work, "outside.mp4.part").apply { writeText("unrelated") }
        assertNull(jobs.beginAttempt(paused, work))
        assertFalse(jobs.clearWork(paused))
        assertFalse(own.exists())
        assertEquals("personal", keep.readText())
        assertEquals("original", moved.readText())
        assertEquals("unrelated", extra.readText())
    }

    @Test fun removeAfterRestartCleansUnchangedWorkOnly() = isolated { base, jobs ->
        val row = jobs.fresh(VideoJob(token = token))
        val work = jobs.owned(row)!!
        val running = jobs.beginAttempt(row, work)!!
        val own = File(work, "clip/stream.part").apply { parentFile!!.mkdir(); writeText("partial") }
        val changed = File(work, "audio.mp4.part").apply { writeText("before") }
        val failed = jobs.finishAttempt(running).copy(state = TaskStatus.FAILED, done = 13)
        jobs.write(failed)
        changed.writeText("replacement")
        val extra = File(work, "mine").apply { writeText("personal") }
        val restart = VideoJobs(base)
        assertFalse(restart.clearWork(restart.load().single()))
        assertFalse("未改动的临时文件仍占空间", own.exists())
        assertFalse(own.parentFile!!.exists())
        assertEquals("replacement", changed.readText())
        assertEquals("personal", extra.readText())
    }

    @Test fun stoppedWorkDoesNotLearnFromLaterCallbacksOrPersistPaths() = isolated { base, jobs ->
        val row = jobs.fresh(VideoJob(token = token))
        val work = jobs.owned(row)!!
        val running = jobs.beginAttempt(row, work)!!
        val part = File(work, "private-name.part").apply { writeText("bytes") }
        val paused = jobs.finishAttempt(running)
        val extra = File(work, "new").apply { writeText("user") }
        val again = jobs.finishAttempt(paused.copy(done = 5))
        jobs.write(again)
        val text = File(base, "video-jobs/${row.id}.json").readText()
        assertFalse(text.contains("private-name") || text.contains(base.name))
        val restart = VideoJobs(base)
        val saved = restart.load().single()
        assertNull(restart.beginAttempt(saved, work, checkedByDownload = true))
        assertFalse(restart.clearWork(saved))
        assertFalse(part.exists())
        assertEquals("user", extra.readText())
    }

    @Test fun restartCanContinueAndCleanUnchangedWork() = isolated { base, jobs ->
        val row = jobs.fresh(VideoJob(token = token))
        val work = jobs.owned(row)!!
        val running = jobs.beginAttempt(row, work)!!
        val part = File(work, "audio.part").apply { writeText("small") }
        val ready = File(work, "video.mp4.vdready").apply { writeText("record") }
        jobs.write(jobs.finishAttempt(running))
        val restart = VideoJobs(base)
        val again = restart.beginAttempt(restart.load().single(), work, checkedByDownload = true)!!
        assertTrue(ready.isFile && part.isFile)
        part.appendText(" addition")
        restart.write(restart.finishAttempt(again))
        val last = VideoJobs(base)
        assertTrue(last.clearWork(last.load().single()))
        assertFalse(work.exists())
    }

    @Test fun crashBeforeNextProgressDoesNotReuseOldStoppedInventory() = isolated { base, jobs ->
        val row = jobs.fresh(VideoJob(token = token))
        val work = jobs.owned(row)!!
        val running = jobs.beginAttempt(row, work)!!
        val part = File(work, "video.part").apply { writeText("old") }
        val paused = jobs.finishAttempt(running).copy(state = TaskStatus.PAUSED, done = 3)
        jobs.write(paused)
        assertNotNull(jobs.beginAttempt(paused, work))
        part.appendText("more")
        val restart = VideoJobs(base)
        val restored = restart.load().single()
        assertFalse(restart.clearWork(restored))
        assertEquals("oldmore", part.readText())
        assertNull(restart.beginAttempt(restored, work))
        assertNotNull(restart.beginAttempt(restored, work, checkedByDownload = true))
    }

    @Test fun restoresOnlyQueueRowsAndKeepsSeparateWorkspaces() = isolated { base, jobs ->
        val first = jobs.fresh(VideoJob(created = 1, token = token, section = 1.0 to 3.0))
            .copy(done = 37, total = 100)
        val second = jobs.fresh(VideoJob(created = 2, picked = listOf(3, 7), kind = "gallery", state = TaskStatus.FAILED))
        val started = jobs.beginAttempt(first, jobs.owned(first)!!)!!
        jobs.write(started)
        jobs.write(second)
        val a = File(jobs.owned(first), "video.part").apply { writeText("partial") }
        val b = File(jobs.owned(second), "video.part").apply { writeText("second") }
        val unknown = File(base, "dl_old_neighbor/mine").apply { parentFile!!.mkdirs(); writeText("personal") }
        val restarted = VideoJobs(base)
        assertEquals(listOf(second, started), restarted.load())
        assertEquals("partial", File(restarted.owned(first), "video.part").readText())
        val running = restarted.beginAttempt(started, a.parentFile!!, checkedByDownload = true)!!
        assertTrue(restarted.clearWork(restarted.finishAttempt(running)))
        restarted.forget(first)
        assertFalse(a.exists())
        assertEquals(listOf(second), restarted.load())
        assertEquals("second", b.readText())
        assertEquals("personal", unknown.readText())
    }

    @Test fun replacedDirectoryCannotBeReusedOrDeleted() = isolated { _, jobs ->
        val job = jobs.fresh(VideoJob())
        val work = jobs.owned(job)!!
        val original = File(work.parentFile, "moved")
        assertTrue(work.renameTo(original))
        assertTrue(work.mkdir())
        val personal = File(work, "mine").apply { writeText("private") }
        assertNull(jobs.owned(job))
        assertNull(jobs.owned(job.copy(work = "../moved")))
        jobs.clearWork(job)
        val fresh = jobs.fresh(job)
        assertNotEquals(work, jobs.owned(fresh))
        jobs.clearWork(fresh)
        assertEquals("private", personal.readText())
        assertTrue(original.exists())
    }

    @Test fun noCredentialsAndCompletedTaskOnlyReferencesHistory() = isolated { _, jobs ->
        val row = VideoJob(title = "https://example.invalid/?token=raw", token = "https://media.invalid/key",
            source = VideoJob.source("https://example.invalid/secret", "format"))
        jobs.write(row)
        val saved = jobs.load().single()
        assertEquals("", saved.title)
        assertEquals("", saved.token)
        assertFalse(saved.source.contains("secret"))
        jobs.write(row.copy(history = 3, mime = "video/mp4", title = "private-title"))
        val finished = jobs.load().single()
        assertEquals(3L, finished.history)
        assertEquals("", finished.source)
        assertEquals("", finished.title)
        assertFalse(finished.json().has("token"))
    }

    @Test fun restoredVideoNeedsManualResumeAndHasNoLiveKeyOrUpload() = isolated { _, jobs ->
        val row = VideoJob(token = token, source = VideoJob.source("v", "f"), title = "demo", tag = "HD",
            done = 40, total = 100, cover = true, burn = true)
        jobs.write(row)
        val t = jobs.load().single().pausedTask(100)
        assertEquals(TaskStatus.PAUSED, t.status)
        assertFalse(t.active || t.heldByNet || t.cloud || t.exemptNet)
        assertEquals("", t.parseKey)
        assertEquals("", t.option.choice)
        assertEquals("", t.thumbnail)
        assertTrue(t.burn && t.saveCover && t.canResume)
        assertEquals(40L, t.done)
        assertEquals(0.4f, t.progress, 0.001f)
        assertFalse(t.schedule())
        val copy = row.pausedTask(101)
        assertTrue(t.duplicates(copy))
        assertFalse(t.duplicates(row.copy(section = 1.0 to 2.0).pausedTask(102)))
        assertFalse(t.duplicates(row.copy(source = VideoJob.source("v", "g")).pausedTask(103)))
    }

    @Test fun batchCannotResumeUnknownSourceOrInterruptedSave() {
        val unknown = VideoJob().pausedTask(1)
        assertTrue(unknown.unsupported)
        assertFalse(unknown.canResume)
        assertTrue(unknown.note.isNotEmpty())
        val saving = VideoJob(token = token, state = TaskStatus.SAVING).pausedTask(2)
        assertTrue(saving.needsRestart)
        assertFalse(saving.canResume)
        assertFalse(saving.clearable)
    }

    @Test fun unknownMetadataAtSameNameMustNotBeOverwrittenOrDeleted() = isolated { base, jobs ->
        val row = VideoJob()
        jobs.write(row)
        val file = File(base, "video-jobs/${row.id}.json").apply { writeText("another file") }
        assertTrue(jobs.load().isEmpty())
        assertTrue(runCatching { jobs.write(row) }.isFailure)
        runCatching { jobs.forget(row) }
        assertEquals("another file", file.readText())
    }

    @Test fun removingBeforeRevalidationLeavesReplacedAndExtraFilesAlone() = isolated { base, jobs ->
        val row = jobs.fresh(VideoJob(token = token))
        jobs.write(row)
        val work = jobs.owned(row)!!
        val partial = File(work, "video.part").apply { writeText("partial") }
        val other = File(work, "mine").apply { writeText("personal") }
        val restarted = VideoJobs(base)
        val restored = restarted.load().single()
        partial.writeText("changed")
        assertEquals(work, restarted.owned(restored))
        restarted.clearWork(restored)
        restarted.forget(restored)
        assertTrue(restarted.load().isEmpty())
        assertEquals("changed", partial.readText())
        assertEquals("personal", other.readText())
    }

    @Test fun rejectedProgressStaysUntouchedEvenWhenPreviouslyVerified() = isolated { base, jobs ->
        val old = jobs.fresh(VideoJob(token = token)).copy(done = 37)
        val work = jobs.owned(old)!!
        val running = jobs.beginAttempt(old, work)!!
        val part = File(work, "video.part").apply { writeText("cannot verify") }
        val rejected = jobs.rejectWork(running)
        jobs.write(rejected)
        jobs.clearWork(old)
        jobs.clearWork(rejected)
        val pending = VideoJobs(base).load().single()
        assertTrue(pending.pausedTask(3).needsRestart)
        assertNull(jobs.owned(pending))
        assertEquals(37L, pending.done)
        val fresh = jobs.fresh(rejected)
        assertEquals(0L, fresh.done)
        assertNotEquals(work, jobs.owned(fresh))
        jobs.clearWork(fresh)
        assertEquals("cannot verify", part.readText())
    }
}
