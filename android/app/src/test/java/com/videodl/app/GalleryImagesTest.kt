package com.videodl.app

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.File

class GalleryImagesTest {
    @Test fun pickerSwitchesSizeWithoutChangingLiveModeOrSelectingMusic() {
        val opts = qualityOptions(JSONObject("""{"options":[
            {"label":"原图","tag":"图文","kind":"gallery","choice":"a","save":"图片 + 视频"},
            {"label":"原图","tag":"图文","kind":"gallery","choice":"b","save":"动态照片"},
            {"label":"压缩图","tag":"图文 · 压缩图","kind":"gallery","choice":"c","save":"图片 + 视频","compressed":true},
            {"label":"压缩图","tag":"图文 · 压缩图","kind":"gallery","choice":"d","save":"动态照片","compressed":true},
            {"label":"音乐","tag":"音频","kind":"audio","choice":"e"}
        ]}"""))
        assertEquals(0, pickAudio(opts, true))
        assertEquals(0, galleryChoice(opts, 4, false))
        assertEquals(3, galleryChoice(opts, 1, true))
        assertEquals(1, galleryChoice(opts, 3, false))
        assertEquals(2, galleryChoice(opts, 4, true))
        assertEquals(1, galleryChoice(opts.take(2), 1, true))
        assertEquals("作品", galleryTitle("作品", opts[0]))
        assertEquals("作品 [压缩图]", galleryTitle("作品", opts[3]))
        assertEquals("作品 [Pixiv 123] [压缩图]", galleryTitle(Storage.pixivFolder("作品", "123"), opts[3]))
    }

    @Test fun pickedCountKeepsPhotoQualityAndDoesNotCountUnselectedMovies() {
        val label = "全部 3 张图片 · 其中 2 张存成动态照片 · 压缩图"
        val opt = QualityOpt(label, "图文 · 压缩图", "gallery", 0, 0, 1, "动态照片", compressed = true)
        val item = VideoItem(1, "", 1)
        item.images = (1..3).map { GalleryImage(it, "", it != 3, "") }
        item.pick = setOf(1, 3)
        assertEquals("所选 2 张图片 · 其中 1 张存成动态照片 · 压缩图", item.pickedLabel(opt, label))
        item.pick = setOf(3)
        assertEquals("所选 1 张图片（都没有实况视频） · 压缩图", item.pickedLabel(opt, label))
    }

    @Test fun downloadingOneLivePageDoesNotCoverOtherPagesOrAllPictures() {
        val item = VideoItem(1, "", 0).apply {
            platform = "快手"
            options = listOf(QualityOpt("", "图文 · 实况视频", "gallery", 0, 0, 1, "图片 + 视频", "live"),
                QualityOpt("", "图文", "gallery", 0, 0, 1, "只要图片", "photos"))
            images = (1..3).map { GalleryImage(it, "", it == 2, "") }
            pick = setOf(2)
        }
        val page = DownloadTask(1, item, 0, false, false).apply {
            pick = item.pick?.sorted()
            status = TaskStatus.DONE
        }
        assertTrue(page.coversBatch(item))
        item.pick = setOf(1)
        assertFalse(page.coversBatch(item))
        item.pick = null
        assertFalse(page.coversBatch(item))
        val still = DownloadTask(2, item, 1, false, false).apply { status = TaskStatus.DONE }
        assertFalse(still.coversBatch(item))
        val whole = DownloadTask(3, item, 0, false, false)
        assertTrue(whole.coversBatch(item))
        item.images = item.images + GalleryImage(4, "", true, "")
        assertFalse(whole.coversBatch(item))
        assertFalse(whole.duplicates(DownloadTask(4, item, 0, false, false)))
    }

    @Test fun savedSummaryCountsActualFilesIncludingMotionFallback() {
        val photo = SavedOutput("a", "image", "jpg", 1, "")
        val movie = SavedOutput("b", "live", "mp4", 1, "")
        val merged = SavedOutput("c", "image", "MP.jpg", 2, "")
        assertEquals("1 张图片", gallerySavedSummary(listOf(photo)))
        assertEquals("1 张动态照片", gallerySavedSummary(listOf(merged)))
        assertEquals("2 张图片（含 1 张动态照片）和 1 段实况视频", gallerySavedSummary(listOf(photo, movie, merged)))
    }

    @Test fun noUpscalingNoUnboundedDecodeAndRespectTheRotatedAspectRatio() {
        assertEquals(320 to 240, GalleryImages.outputSize(320, 240, true))
        assertEquals(1600 to 1200, GalleryImages.outputSize(4000, 3000, true))
        assertEquals(1200 to 1600, GalleryImages.outputSize(3000, 4000, true))
        assertEquals(1600 to 1, GalleryImages.outputSize(8000, 1, true))
        assertEquals(3000 to 4000, GalleryImages.outputSize(3000, 4000, false))
        for (size in listOf(0 to 500, -1 to 1, 65535 to 200, 50000 to 50000, Int.MAX_VALUE to Int.MAX_VALUE)) {
            assertNull(GalleryImages.outputSize(size.first, size.second, true))
        }
    }

    @Test fun neverFlattenHeicOrAvifWithEmbeddedVideoOrBrokenBoxLengths() {
        val f = kotlin.io.path.createTempFile().toFile()
        try {
            fun allowed(data: ByteArray) = GalleryImages.safeContainer(f.apply { writeBytes(data) })
            fun box(type: String, bytes: Int, extended: Boolean = false): ByteArray {
                val size = bytes + if (extended) 16 else 8
                val buffer = java.nio.ByteBuffer.allocate(size)
                buffer.putInt(if (extended) 1 else size).put(type.toByteArray())
                if (extended) buffer.putLong(size.toLong())
                return buffer.array()
            }
            for (brand in listOf("heic", "avif", "heix")) {
                val head = byteArrayOf(0, 0, 0, 16) + "ftyp$brand".toByteArray() + ByteArray(4)
                val ordinary = head + box("meta", 12) + box("mdat", 16, extended = true)
                assertTrue(allowed(ordinary))
                assertFalse(allowed(ordinary + box("mpvd", 8)))
                assertFalse(allowed(ordinary + box("mpvd", 8, extended = true)))
                assertFalse(allowed(ordinary + box("moov", 0)))
                assertFalse(allowed(ordinary + box("free", 4).dropLast(1).toByteArray()))
                assertFalse(allowed(ordinary + box("free", 0, extended = true).apply { this[8] = 127 }))
                assertFalse(allowed(ordinary + byteArrayOf(0, 0, 0, 1) + "free".toByteArray()))
                assertFalse(allowed(ordinary + byteArrayOf(0, 0, 0, 0) + "mpvd".toByteArray()))
            }
        } finally {
            f.delete()
        }
    }

    @Test fun keepAnimationsAndEmbeddedMovies() {
        val dir = kotlin.io.path.createTempDirectory().toFile()
        try {
            fun allowed(data: ByteArray) = GalleryImages.safeContainer(File(dir, "photo").apply { writeBytes(data) })
            fun ascii(s: String) = s.toByteArray(Charsets.ISO_8859_1)
            val jpeg = ascii("\u00ff\u00d8\u00ffsample\u00ff\u00d9")
            assertTrue(allowed(jpeg))
            assertFalse(allowed(jpeg + ascii("movie")))
            assertFalse(allowed(ascii("GIF89a")))
            val png = ascii("\u0089PNG\r\n\u001a\n") + byteArrayOf(0, 0, 0, 13) + ascii("IHDR") + ByteArray(17).apply { this[8] = 8 }
            val idat = byteArrayOf(0, 0, 0, 1) + ascii("IDAT") + ByteArray(5)
            val iend = ByteArray(4) + ascii("IEND") + ByteArray(4)
            val exif = byteArrayOf(0, 0, 0, 8) + ascii("eXIf") + ByteArray(12)
            assertTrue(allowed(png + idat + iend))
            assertFalse(allowed(png.copyOf().apply { this[24] = 16 } + idat + iend))
            assertFalse(allowed(png + byteArrayOf(0, 0, 0, 8) + ascii("acTL") + ByteArray(12) + idat + iend))
            assertFalse(allowed(png + exif + idat + iend))
            assertFalse(allowed(png + idat + exif + iend))
            assertFalse(allowed(png + byteArrayOf(-1, -1, -1, -1) + ascii("IDAT")))
            val webp = ascii("RIFF") + byteArrayOf(22, 0, 0, 0) + ascii("WEBPVP8X") + byteArrayOf(10, 0, 0, 0)
            assertTrue(allowed(webp + byteArrayOf(16) + ByteArray(9))) // 透明 WebP
            assertFalse(allowed(webp + byteArrayOf(18) + ByteArray(9))) // 透明且有动画
            assertFalse(allowed(webp + byteArrayOf(8) + ByteArray(9))) // WebP 方向信息可能被旧设备忽略
            assertFalse(allowed(byteArrayOf(0, 0, 0, 20) + ascii("ftypavif") + ByteArray(4) + ascii("avis")))
        } finally {
            dir.deleteRecursively()
        }
    }
}
