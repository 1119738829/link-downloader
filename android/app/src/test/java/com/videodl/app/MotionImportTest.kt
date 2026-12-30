package com.videodl.app

import kotlinx.coroutines.CancellationException
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException

class MotionImportTest {
    @get:Rule val cache = TemporaryFolder()

    @Test fun onlyLocalDocumentsAndLocalMediaCanBeRead() {
        val prefix = "content://"
        for (path in listOf("com.android.externalstorage.documents/document/primary%3ADCIM%2Fa.MP.jpg",
                "com.android.providers.downloads.documents/document/msf%3A12",
                "com.android.providers.media.documents/document/image%3A1234", "media/external/images/media/5"))
            assertTrue(isLocalMotionPhoto(prefix + path))
        for (path in listOf("file:///storage/DCIM/a.jpg", "https://example.invalid/a.jpg",
                "content://drive.example/document/15", "content://media/picker/0/cloud/photo/12",
                "content://com.android.externalstorage.documents.other/document/15",
                "content://com.android.externalstorage.documents/tree/primary%3A",
                "content://com.android.providers.media.documents/document/1?cloud=true"))
            assertFalse(isLocalMotionPhoto(path))
    }

    @Test fun usesTheVideoTypeAndNeverLetsThePhotoNameChooseAPath() {
        assertEquals("旅行.mp4", motionVideoName("旅行.MP.JPG", "mp4"))
        assertEquals("旅行.mov", motionVideoName("旅行.HeIC", "mov"))
        assertEquals("a.b.mp4", motionVideoName("a.b.livp", "mp4"))
        assertEquals("实况视频.mov", motionVideoName("", "mov"))
        val clean = motionVideoName("../a\\b.jpg", "mp4")
        assertFalse('/' in clean || '\\' in clean || clean.startsWith('.'))
        assertTrue(runCatching { motionVideoName("a.jpg", "../../bad") }.isFailure)
    }

    @Test fun streamsOneFileAtATimeLeavingOriginalAndSiblingFilesAlone() {
        val photo = cache.newFile("sample.MP.jpg").apply { writeBytes(ByteArray(32)) }
        val old = cache.newFile("sample.mp4").apply { writeText("original") }
        val outputNames = mutableListOf<String>()
        val work = mutableSetOf<File>()
        for (type in listOf("mp4", "mov")) {
            motionImportFile(cache.root, photo.length(), photo::inputStream, { input, output ->
                assertTrue(work.add(checkNotNull(input.parentFile)))
                assertArrayEquals(photo.readBytes(), input.readBytes())
                assertFalse(output.exists())
                output.writeText("video")
                type
            }, { file, ext ->
                assertEquals("video", file.readText())
                outputNames += motionVideoName(photo.name, ext)
            }, { false }, limit = 32)
            assertTrue(work.none { it.exists() })
        }
        assertEquals(listOf("sample.mp4", "sample.mov"), outputNames)
        assertEquals("original", old.readText())
        assertArrayEquals(ByteArray(32), photo.readBytes())
    }

    @Test fun limitsUnknownAndIncorrectLengthsBeforeExtraction() {
        for (size in listOf(null, -1L, 8L, 33L)) {
            val input = ByteArray(64).inputStream()
            val failure = runCatching {
                motionImportFile(cache.root, size, { input }, { _, _ -> error("too large") },
                    { _, _ -> fail() }, { false }, limit = 32)
            }.exceptionOrNull()
            assertTrue(failure is MotionProblem)
            assertEquals(if (size == 33L) 64 else 31, input.available())
            assertTrue(cache.root.list()!!.isEmpty())
        }
    }

    @Test fun cancelledExtractionAndSaveFailuresDiscardOnlyTheirOwnScratchFiles() {
        val old = cache.newFile("video")
        for (case in listOf("cancel", "partial", "save", "empty", "wrongType")) {
            var stopped = false
            val result = runCatching {
                motionImportFile(cache.root, null, { byteArrayOf(1).inputStream() }, { _, output ->
                    if (case != "empty") output.writeText("video")
                    if (case == "partial") throw MotionProblem("只有静态照片")
                    stopped = case == "cancel"
                    if (case == "wrongType") "jpg" else "mov"
                }, { _, _ ->
                    assertEquals("save", case)
                    throw IOException()
                }, { stopped })
            }
            assertTrue(result.isFailure)
            if (case == "cancel") assertTrue(result.exceptionOrNull() is CancellationException)
            assertEquals(listOf(old), cache.root.listFiles()!!.toList())
        }
    }

    @Test fun resultsShowDestinationFailuresAndStoppedItemsSeparately() {
        val saved = motionSummary(1, 1, "「影片/本机」", emptyList())
        assertTrue("1 段视频" in saved && "影片/本机" in saved)
        val partial = motionSummary(4, 1, "「下载/本机」", listOf("第一张只有静态照片"))
        assertTrue("1 段视频" in partial && "下载/本机" in partial && "只有静态照片" in partial && "2 项" in partial)
        val failed = motionSummary(1, 0, "「下载/本机」", listOf("没有找到实况视频"))
        assertTrue("没有找到实况视频" in failed && "下载/本机" !in failed)
    }
}
