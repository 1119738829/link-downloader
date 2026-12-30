package com.videodl.app

import org.junit.Assert.*
import org.junit.Test
import org.json.JSONArray
import org.json.JSONObject

class GalleryModesTest {
    private fun mode(save: String, compressed: Boolean = false) =
        QualityOpt(save, save, "gallery", 0, 0, 1, save, save + compressed, compressed = compressed)

    @Test fun everyNonemptyCombinationUsesItsMatchingOptionAfterReordering() {
        val parts = GalleryPart.entries
        val all = (1..7).map { mask ->
            parts.filterIndexed { index, _ -> mask and (1 shl index) != 0 }.toSet()
        }
        val options = listOf(mode("配乐").copy(kind = "audio", save = "")) + all.reversed().flatMap { selection ->
            val label = selection.joinToString(" + ") { it.label }
            if (selection == setOf(GalleryPart.VIDEO)) listOf(mode(label)) else listOf(mode(label, true), mode(label))
        }
        assertEquals(-1, galleryMode(options, emptySet(), true))
        for (selected in all) for (small in listOf(true, false)) {
            val option = options[galleryMode(options, selected, small)]
            assertEquals(selected, option.galleryParts)
            assertEquals(small && selected != setOf(GalleryPart.VIDEO), option.compressed)
            assertEquals("gallery", option.kind)
        }
    }

    @Test fun videoOnlyNeverBecomesCompressedPicturesOrMusic() {
        val options = listOf(mode("图片 + 视频"), mode("图片 + 视频", true), mode("视频"))
        assertEquals(2, galleryChoice(options, 2, true))
        val item = VideoItem(1, "", 0).apply {
            this.options = options
            choose(2)
            images = (1..3).map { GalleryImage(it, "", it > 1, "") }
            pick = setOf(1, 3)
        }
        assertEquals("", item.gallerySelectionError())
        assertTrue(item.gallerySelectionError(2, setOf(1)).contains("没有实况视频"))
        assertEquals("", item.gallerySelectionError(0, setOf(1)))
        assertEquals("1 段实况视频 · 只要视频", item.pickedLabel(options.last(), "2 段实况视频 · 只要视频"))
        assertEquals("1 段实况视频", gallerySavedSummary(listOf(SavedOutput("v", "live", "mp4", 3, ""))))
    }

    @Test fun reopeningKeepsExplicitVideoChoiceEvenIfTheNewResultOnlyContainsPicturesAndMusic() {
        val token = JSONArray().put("gallery").put("gallery+video").put(JSONArray().put("gallery")).put("").put(0).toString()
        val movie = mode("视频").copy(choice = token)
        val original = VideoItem(1, "https://example.invalid", 0).apply {
            state = "ok"
            options = listOf(mode("图片"), movie)
            choose(1)
            pick = setOf(2)
        }
        val head = JSONObject(original.keptHead().toString())
        val again = VideoItem(2, original.url, 0).apply {
            picked = head.getString("picked")
            options = listOf(mode("图片"), mode("背景音乐").copy(kind = "audio", save = ""))
            settle(1, keep = true)
            pick = setOf(head.getJSONArray("pick").getInt(0))
        }
        assertTrue(again.gallerySelectionError().contains("实况视频"))
        again.images = listOf(GalleryImage(1, "", false, ""), GalleryImage(2, "", true, ""))
        again.options = listOf(movie) + again.options
        again.settle(1, keep = true)
        assertEquals(movie, again.options[again.selected])
        assertEquals(setOf(2), again.pick)
        assertEquals("", again.gallerySelectionError())
        again.options = listOf(mode("图片"))
        again.settle(0, keep = true)
        again.choose(0)
        assertEquals("", again.gallerySelectionError())
    }

    @Test fun retryDoesNotUseAnImageAndVideoInPlaceOfTheRequestedThirdFile() {
        for ((label, files) in mapOf("图片 + 视频 + 动态照片" to listOf("jpg", "mp4", "MP.jpg"),
                                    "图片 + 动态照片" to listOf("webp", "MP.jpg"),
                                    "视频 + 动态照片" to listOf("mp4", "MP.jpg"))) {
            val item = VideoItem(1, "", 0).apply { options = listOf(mode(label)) }
            val progress = DownloadTask(1, item, 0, false, false).gallery
            var writes = 0
            fun save(ext: String): List<SavedOutput> {
                val role = if (ext == "mp4") "live" else "image"
                return progress.save(1, role, ext, { true }) {
                    writes++
                    SavedOutput("file-$ext", role, ext, 1, "file")
                }
            }
            repeat(2) {
                val outputs = files.flatMap(::save)
                assertEquals(files, outputs.map { it.format })
            }
            assertEquals(files.size, writes)
        }
    }
}
