package com.videodl.app

import org.junit.Assert.*
import org.junit.Test
import java.io.IOException

class StorageSafetyTest {
    @Test fun completedCardShowsOnlyDistinctFileNames() {
        assertEquals("", distinctFileName("春天", null))
        assertEquals("", distinctFileName("春天", "春天.mp4"))
        assertEquals("", distinctFileName("春天.mp4", "春天.mp4"))
        assertEquals("春天 (2).mp4", distinctFileName("春天", "春天 (2).mp4"))
        assertEquals("第03集-春天-720p.mp4", distinctFileName("春天", "第03集-春天-720p.mp4"))
        assertEquals("第03集 春天.mp4", distinctFileName("春天", "第03集\n春天.mp4"))
        assertEquals("", distinctFileName("春天", "content://other/299"))
        assertEquals("", distinctFileName("春天", "folder\\file.mp4"))
    }

    @Test fun firstSubtitleHintUsesTheActualDownloads() {
        fun file(ext: String) = SavedOutput("", "subtitle", ext, 0, "")
        val outputs = listOf(file("vtt"), file("lrc"), file("vtt"), SavedOutput("", "cover", "jpg", 0, ""))
        val text = subtitleHint("测试/字幕/网页", outputs)
        assertTrue(text.contains("测试/字幕/网页"))
        assertTrue(text.contains(".vtt"))
        assertFalse(listOf(".srt", ".lrc", ".jpg").any { it in text })
        assertEquals(1, text.split(".vtt").size - 1)
        assertTrue(subtitleHint("字幕", outputs + file("srt")).contains(".srt"))
    }

    @Test fun onlyRemoveOurOwnUnchangedMarker() {
        var file: String? = "original"
        var mine: String? = null
        val removed = mutableListOf<String?>()
        fun hide(on: Boolean) {
            mine = Storage.syncMarker(on, mine, file != null,
                create = { "created".also { file = it } },
                current = { file },
                remove = { removed.add(file); file = null; true })
        }

        hide(false)
        hide(true)
        hide(false)
        assertEquals("original", file)
        file = null
        hide(true)
        hide(true)
        hide(false)
        assertNull(file)
        hide(true)
        file = "replacement"
        hide(false)
        assertEquals("replacement", file)
        assertEquals(listOf("created"), removed)
    }

    @Test fun unknownIdentityOrFailedRemoval() {
        val failDelete = { error("不该删除") }
        assertNull(Storage.syncMarker(false, "ours", true, { null }, { null }, failDelete))
        assertNull(Storage.syncMarker(true, null, false, { null }, { "other" }, failDelete))
        assertEquals("ours", Storage.syncMarker(false, "ours", true, { null }, { "ours" }, { false }))
    }

    @Test fun noSuccessOnDeniedWriteOrZeroPublishedRows() {
        for (mode in listOf("denied", "write", "zero", "publish", "success")) {
            val files = mutableSetOf("other-task", "user", "pending")
            val result = runCatching {
                Storage.publishPending(write = {
                    if (mode == "denied") throw SecurityException()
                    if (mode == "write") throw IOException()
                }, publish = {
                    if (mode == "publish") throw IOException()
                    if (mode == "zero") 0 else 1
                }, discard = { files.remove("pending") })
            }
            assertEquals(mode, mode == "success", result.isSuccess)
            assertEquals(mode, mode == "success", "pending" in files)
            assertTrue(files.containsAll(listOf("other-task", "user")))
        }
    }
}
