package com.videodl.app

import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.UUID

class Mp3TempsTest {
    private fun isolated(run: (File, Mp3Temps) -> Unit) {
        val base = kotlin.io.path.createTempDirectory().toFile()
        try { run(base, Mp3Temps(base)) } finally { base.deleteRecursively() }
    }

    private fun Mp3Temps.encoding() = create().also { output ->
        output.writeText("partial")
        File(output.path + ".fflog").writeText("log")
        File(output.path + ".ffprog").writeText("progress")
    }

    @Test fun processDeathLeavesOnlyTheSourceAndProofForResume() = isolated { base, temps ->
        val jobs = VideoJobs(base)
        val row = jobs.fresh(VideoJob())
        val work = jobs.owned(row)!!
        assertNotNull(jobs.beginAttempt(row, work))
        val source = File(work, "sound.m4a").apply { writeText("original") }
        val proof = File(work, "sound.m4a.vdready").apply { writeText("proof") }
        val before = work.list()!!.toSet()
        val mp3 = temps.encoding()
        assertEquals(before, work.list()!!.toSet())

        // 正在转码，没来得及调用 finish。下一进程启动时可能又有新的转码已经开始。
        val next = Mp3Temps(base)
        val current = next.encoding()
        next.sweep()
        assertFalse(mp3.parentFile!!.exists())
        assertEquals("partial", current.readText())
        assertTrue(File(current.path + ".ffprog").isFile)
        assertEquals(before, work.list()!!.toSet())
        assertEquals("original", source.readText())
        assertEquals("proof", proof.readText())
        val restart = VideoJobs(base)
        val saved = restart.load().single()
        assertNull(restart.beginAttempt(saved, work))
        assertNotNull(restart.beginAttempt(saved, work, checkedByDownload = true))
        next.finish(current)
        assertFalse(current.parentFile!!.exists())
    }

    @Test fun pauseBeforeSavingAndRetryNeverShareAnOutput() = isolated { base, temps ->
        val jobs = VideoJobs(base)
        val row = jobs.fresh(VideoJob())
        val work = jobs.owned(row)!!
        val running = jobs.beginAttempt(row, work)!!
        val source = File(work, "audio.mp3").apply { writeText("original") }
        val first = temps.encoding()
        // 写入云盘前流量保护暂停，进度清单可能先于 finally 落盘。
        val paused = jobs.finishAttempt(running).copy(state = TaskStatus.PAUSED)
        jobs.write(paused)
        val retry = temps.encoding()
        temps.finish(first)
        temps.finish(first)
        assertFalse(first.parentFile!!.exists())
        assertTrue(retry.isFile)
        assertNotNull(jobs.beginAttempt(paused, work))
        assertEquals("original", source.readText())
        temps.finish(retry)
        assertFalse(retry.parentFile!!.exists())
    }

    @Test fun onlyKnownFilenamesInPrivateFoldersAreRemoved() = isolated { base, temps ->
        val orphan = temps.encoding()
        val extra = File(orphan.parentFile, "personal.mp3").apply { writeText("unrelated") }
        val unknown = File(orphan.parentFile!!.parentFile, "other").apply { mkdir() }
        val other = File(unknown, orphan.name).apply { writeText("unrelated") }
        val outside = File(base, orphan.name).apply { writeText("unrelated") }
        val restart = Mp3Temps(base)
        restart.finish(outside)
        restart.sweep()
        assertFalse(orphan.exists())
        for (f in listOf(extra, other, outside)) assertEquals("unrelated", f.readText())
    }

    @Test fun cleanupNeverFollowsLinks() = isolated { base, temps ->
        val mp3 = temps.encoding()
        val external = File(base, "other").apply { mkdir() }
        val keep = File(external, mp3.name).apply { writeText("unrelated") }
        val link = File(mp3.parentFile!!.parentFile, UUID.randomUUID().toString()).toPath()
        assumeTrue(runCatching { Files.createSymbolicLink(link, external.toPath()) }.isSuccess)
        try {
            Mp3Temps(base).sweep()
            assertTrue(Files.isSymbolicLink(link))
            assertEquals("unrelated", keep.readText())
        } finally {
            Files.deleteIfExists(link)
        }
    }
}
