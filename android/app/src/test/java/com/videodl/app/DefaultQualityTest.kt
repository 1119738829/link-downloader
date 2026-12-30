package com.videodl.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class DefaultQualityTest {
    private fun video(res: Int) = QualityOpt("${res}p", "${res}p", "video", 0, res, 1)
    private val audio = QualityOpt("仅音频", "音频", "audio", 0, 0, 1)
    private val videos = listOf(video(2160), video(1080), video(720), video(360))

    @Test fun mp3IsAnOptInAudioPreference() {
        val converted = audio.copy(tag = "MP3", convertMp3 = true)
        val opts = videos + audio + converted
        assertEquals(4, pickDefaultQuality(opts, 1080, true))
        assertEquals(5, pickDefaultQuality(opts, 1080, true, mp3 = true))
        val sample = converted.copy(tag = "试听 MP3")
        assertEquals(1, pickAudio(listOf(sample, audio), true))
        assertEquals(2, pickAudio(listOf(sample, audio, converted), true))
        assertEquals(2, pickAudio(listOf(audio.copy(tag = "MP3"), audio, converted), true))
        assertEquals(1, pickAudio(listOf(audio.copy(tag = "试听"), sample), true))
        assertEquals(1, pickDefaultQuality(opts, 1080, false, mp3 = true))
        assertEquals(1, pickDefaultQuality(videos, 1080, true, mp3 = true))
        assertEquals(4, pickDefaultQuality(videos + audio, 1080, true, mp3 = true))
        assertEquals(0, pickDefaultQuality(listOf(audio.copy(kind = "gallery")) + opts, 1080, true, mp3 = true))
    }

    private fun pair() = qualityOptions(org.json.JSONObject("""{"options":[
        {"label":"画质甲","tag":"甲","kind":"video","choice":"normal","res":1080,"size":40000000},
        {"label":"画质乙","tag":"乙","kind":"video","choice":"source","res":1080,"size":243000000,"original":true}
    ]}"""))

    @Test fun originalDoesNotRequireTheFirstRowOrAReadableLabel() {
        assertEquals(1, pickDefaultQuality(pair(), 1080, false))
        assertEquals(1, pickDefaultQuality(pair(), 0, false))
    }

    @Test fun structuredDataSurvivesAndChangingDefaultsUsesTheSameRule() {
        val opts = pair().reversed() + audio
        assertTrue(opts.first().original)
        assertEquals(1, pickDefaultQuality(opts, 1080, false, saveData = true))
        assertEquals(2, pickDefaultQuality(opts, 1080, true, saveData = true))
        assertEquals(1, pickDefaultQuality(opts, 720, true, autoRes = 1080, saveData = true))
        val item = VideoItem(1, "link", 1).apply { options = opts; choose(0) }
        val changes = Repicks(listOf(item))
        changes.resolution(1080, true)
        assertEquals(1, item.selected)
        assertEquals("", item.picked)
        item.choose(2)
        changes.resolution(1080, false)
        assertEquals(2, item.selected)
        changes.audioOnly(false, 1080, true)
        assertEquals(1, item.selected)
    }

    @Test fun savingDataDoesNotOverrideCodecOrderForIdenticalTiers() {
        val options = listOf(video(2160).copy(size = 90), video(2160).copy(size = 150))
        for (save in listOf(false, true)) {
            assertEquals(0, pickByRes(options, 0, save))
            assertEquals(0, pickByRes(options.reversed(), 2160, save))
        }
    }

    @Test fun neverDescendForSavingDataEvenForHighestOrAutomaticEpisodeDownloads() {
        fun opt(res: Int, size: Long, raw: Boolean = false) = video(res).copy(original = raw, size = size)
        val mixed = listOf(opt(2160, 800, true), opt(1080, 90, true), opt(1080, 220, true),
            opt(720, 48), opt(720, 21), opt(360, 4), opt(1080, 2).copy(preview = true))
        for (save in listOf(true, false)) {
            for ((cap, wanted) in mapOf(0 to 0, 2160 to 0, 1440 to 1, 1080 to 1, 720 to 3, 480 to 5, 240 to 5)) {
                assertEquals(wanted, pickByRes(mixed, cap, save))
                assertEquals(wanted, pickDefaultQuality(mixed + audio, 360, true, autoRes = cap, saveData = save))
            }
            assertEquals(0, pickByRes(listOf(opt(1080, 0), opt(1080, 22)), 1080, save))
            assertEquals(0, pickByRes(listOf(opt(1080, 82, true), opt(720, 14, true)), 1080, save))
            assertEquals(0, pickByRes(listOf(opt(0, 200, true), opt(720, 20)), 0, save))
        }
        val group = listOf(opt(1080, 20), opt(1080, 12, true), opt(1080, 80, true), opt(1080, 5))
        assertEquals(1, pickByRes(group, 1080, false))
        assertEquals(0, pickByRes(group, 1080, true))
        assertEquals(1, pickByRes(listOf(opt(1080, 4).copy(premium = true), opt(1080, 10)), 0, true))
        assertEquals(0, pickByRes(listOf(opt(1080, 4).copy(premium = true), opt(1080, 10)), 0, false))
    }

    @Test fun aResolutionNeverTurnsAnImagePostIntoAVideo() {
        for (kind in listOf("image", "gallery")) {
            val post = listOf(QualityOpt("图片", "图片", kind, 0, 0, 1), video(720), audio)
            assertEquals(kind, 0, pickByRes(post, 720))
            assertEquals(kind, 0, pickDefaultQuality(post, 720, audioOnly = true))
        }
    }

    @Test fun savedChoicesAndFallbacks() {
        assertEquals(listOf(0, 2160, 1440, 1080, 720, 480, 360), VIDEO_RESOLUTIONS.keys.toList())
        for (res in VIDEO_RESOLUTIONS.keys) assertEquals(res, savedResolution(res))
        for (res in listOf(-1, 123, 9999)) assertEquals(0, savedResolution(res))
        assertEquals(0, pickDefaultQuality(videos, 0, false))
        assertEquals(1, pickDefaultQuality(listOf(video(4320)) + videos, 2160, false))      // 有 8K 的，选 2160p 就是 4K 那一行
        assertEquals(1, pickDefaultQuality(videos, 1440, false))        // 没有 1440p：低一档
        assertEquals(1, pickDefaultQuality(videos, 1080, false))
        assertEquals(3, pickDefaultQuality(videos, 480, false))
        assertEquals(1, pickDefaultQuality(videos.take(2) + audio, 360, false))
        assertEquals(2, pickDefaultQuality(videos + video(480).copy(preview = true), 720, false))
        assertEquals(0, pickDefaultQuality(listOf(audio), 720, false))
    }

    @Test fun parseGapKeepsEverySecond() {
        assertEquals((0..30).toList(), (0..30).map(::savedGap))
        assertEquals(listOf(0, 30), listOf(-3, 60).map(::savedGap))
    }

    @Test fun batchPreviewIsReadOnlyAndConfirmationChangesJustTheListedVideos() {
        fun item(id: Long, opts: List<QualityOpt>) = VideoItem(id, "url$id", 1).apply { state = "ok"; options = opts }
        val a = item(1, pair().reversed())
        val b = item(2, listOf(video(2160), pair()[1], video(720).copy(choice = "low")))
        val sound = item(3, pair() + audio).apply { choose(2) }
        val picture = item(4, listOf(video(720).copy(kind = "gallery"), video(1080)))
        val pending = item(5, pair()).apply { state = "parsing" }
        val photoMovie = item(6, listOf(video(0), video(0).copy(kind = "gallery"))).apply { gallery = "单张图片 · 可合成配乐视频" }
        assertFalse(photoMovie.canSetQuality)
        val list = listOf(a, b, sound, picture, pending)
        val plan = qualityBatch(list, 1080, true)
        assertEquals(2, plan.picks.size)
        assertEquals(283_000_000L, plan.bytes)
        assertEquals(0, plan.unknown)
        assertEquals(0, plan.above)
        assertEquals(2, qualityBatch(list, 360, true).above)
        assertEquals(listOf("1080p   原画 1 个 · 普通 1 个"), plan.breakdown)
        assertEquals(listOf(0, 0, 2, 0, 0), list.map { it.selected })
        assertFalse(plan.applyTo(list - b))
        assertEquals(0, a.selected)
        pending.state = "ok"
        assertFalse(plan.applyTo(list))
        assertEquals(0, a.selected)
        pending.state = "parsing"
        assertTrue(plan.applyTo(list))
        assertEquals(listOf(1, 1, 2, 0, 0), list.map { it.selected })
        assertEquals(listOf("normal", "source"), listOf(a.picked, b.picked))
        a.choose(0)
        assertEquals("source", a.picked)
        assertEquals(0, pickDefaultQuality(a.options, 1080, false))
    }

    @Test fun sixtyEightVideosHaveNoDoubleCountingOrHiddenOvershoot() {
        val items = (1L..68L).map { id -> VideoItem(id, "test", 2).apply {
            state = "ok"
            options = when ((id % 4).toInt()) {
                0 -> pair()
                1 -> listOf(video(720))
                2 -> listOf(video(1440), video(2160))
                else -> listOf(video(1080).copy(original = true), video(720))
            }
        } }
        val plan = qualityBatch(items, 1080, true)
        assertEquals(68, plan.picks.size)
        assertEquals(17, plan.above)
        assertEquals(51, plan.unknown)
        assertEquals(3, plan.breakdown.size)
        assertTrue(plan.applyTo(items))
        val resolutions = items.groupingBy { it.options[it.selected].res }.eachCount()
        assertEquals(mapOf(720 to 17, 1080 to 34, 1440 to 17), resolutions)
    }

    @Test fun aPremiumOriginalBelongsToOneBucket() {
        val card = VideoItem(1, "test", 1).apply {
            state = "ok"
            options = listOf(video(1080).copy(original = true, premium = true), video(720))
        }
        assertEquals(listOf("1080p   原画 1 个"), qualityBatch(listOf(card), 1080, false).breakdown)
    }

    @Test fun previewComparesOnlyChangedRowsAndDoesNotGuessMissingSizes() {
        val item = VideoItem(1, "choice", 1).apply { state = "ok"; options = pair(); choose(1) }
        val other = VideoItem(2, "unknown", 1).apply {
            state = "ok"
            options = listOf(video(720), video(360))
        }
        val items = listOf(item, other)
        val save = qualityBatch(items, 1080, true)
        assertEquals(1, save.adjustments)
        assertEquals(-203_000_000L, save.byteChange)
        assertEquals(null, qualityBatch(items, 360, true).byteChange)
        assertTrue(save.applyTo(items))
        assertEquals(0, qualityBatch(items, 1080, true).adjustments)
        assertEquals(203_000_000L, qualityBatch(items, 1080, false).byteChange)
    }

    @Test fun explicitEpisodeChoiceThenAudioThenPreferredResolution() {
        val full = videos + audio
        assertEquals(4, pickDefaultQuality(full, 720, audioOnly = true))
        assertEquals(2, pickDefaultQuality(videos, 720, audioOnly = true))
        assertEquals(0, pickDefaultQuality(full, 720, audioOnly = true, autoRes = 0))
        assertEquals(1, pickDefaultQuality(full, 720, audioOnly = true, autoRes = 1080))
        assertEquals(3, pickDefaultQuality(full, 720, audioOnly = false, autoRes = 360))
    }
}

class DrawerGroupsTest {
    @Test fun groupsAreIndependentAndRestoredAfterReopening() {
        var saved = emptySet<String>()
        fun reopen() = DrawerGroups(saved) { saved = it }
        val drawer = reopen()
        assertTrue(drawer.expanded("video"))
        assertTrue(drawer.expanded("pan"))
        drawer.toggle("video")
        assertFalse(drawer.expanded("video"))
        assertTrue(drawer.expanded("pan"))
        drawer.toggle("pan")
        val again = reopen()
        assertFalse(again.expanded("video"))
        assertFalse(again.expanded("pan"))
        again.toggle("video")
        assertTrue(again.expanded("video"))
        assertFalse(again.expanded("pan"))
        assertEquals(setOf("pan"), saved)
    }
}
