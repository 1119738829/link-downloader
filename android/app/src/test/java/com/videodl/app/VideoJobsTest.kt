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

    @Test fun restoresOnlyQueueRowsAndKeepsSeparateWorkspaces() = isolated { base, jobs ->
        val first = jobs.fresh(VideoJob(created = 1, token = token, section = 1.0 to 3.0))
            .copy(done = 37, total = 100)
        val second = jobs.fresh(VideoJob(created = 2, picked = listOf(3, 7), kind = "gallery", state = TaskStatus.FAILED))
        jobs.write(first)
        jobs.write(second)
        val a = File(jobs.owned(first), "video.part").apply { writeText("partial") }
        val b = File(jobs.owned(second), "video.part").apply { writeText("second") }
        val unknown = File(base, "dl_old_neighbor/mine").apply { parentFile!!.mkdirs(); writeText("personal") }
        val restarted = VideoJobs(base)
        assertEquals(listOf(second, first), restarted.load())
        assertEquals("partial", File(restarted.owned(first), "video.part").readText())
        restarted.verifiedAfterResume(first, a.parentFile!!)
        restarted.clearWork(first)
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
        val part = File(work, "video.part").apply { writeText("cannot verify") }
        jobs.verifiedAfterResume(old, work)
        val rejected = jobs.rejectWork(old)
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
