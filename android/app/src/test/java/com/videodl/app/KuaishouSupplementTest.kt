package com.videodl.app

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class KuaishouSupplementTest {
    private val original = "https://v.kuaishou.com/abc"

    private fun card(single: Boolean = false) = VideoItem(7, "$original?from=share", 3).apply {
        key = "parse:before"
        videoKey = "KuaishouShare:123"
        state = "ok"
        platform = "快手"
        title = "图文"
        images = (1..if (single) 1 else 3).map { GalleryImage(it, "", false, "https://pic.example/$it.jpg") }
        options = listOf(QualityOpt("只要图片", "图文", "gallery", 0, 0, 1, "只要图片", "still"),
            QualityOpt("配乐视频", "视频", "video", 0, 0, 1, choice = "movie"))
        history = listOf(HistoryHit("图文", "content://old", 2.0, 3))
    }

    private fun updated(item: VideoItem) = JSONObject().apply {
        put("key", "parse:after")
        put("video_key", item.videoKey)
        put("added", 1)
        put("gallery", "${item.images.size} 张图片 · 1 段实况")
        put("notice", if (item.images.size == 1) "" else "快手分享页只提供部分实况视频。")
        put("images", JSONArray().apply {
            for (g in item.images) put(JSONArray(listOf(g.i, g.thumb, g.i == 1, g.url)))
        })
        put("options", JSONArray().apply {
            for ((choice, label) in listOf("music" to "配乐", "live" to "图片 + 视频", "still" to "只要图片")) {
                put(JSONObject().put("label", label).put("tag", label).put("choice", choice)
                    .put("kind", if (choice == "music") "audio" else "gallery").put("save", label))
            }
        })
    }

    @Test fun includeSingleMusicAndPartialGalleryOnlyOnReadyKuaishouCards() {
        val item = card(true)
        assertTrue(item.canCompleteKsLive())
        assertFalse(item.showKuaishouWorkLink())
        item.images = item.images.map { it.copy(live = true) }
        assertFalse(item.canCompleteKsLive())
        item.images = item.images + GalleryImage(2, "", false, "")
        assertTrue(item.canCompleteKsLive())
        item.state = "parsing"
        assertFalse(item.canCompleteKsLive())
        item.state = "ok"
        item.platform = "抖音"
        assertFalse(item.canCompleteKsLive())
    }

    @Test fun onlyUseTheAddressReviewedInThisDialogAndDoNotKeepTheInput() {
        val item = card()
        val dialog = KuaishouSupplement(item)
        val endpoint = "https://tool.example/lookup"
        dialog.edit("  $endpoint  ")
        assertFalse(dialog.call().confirmed)
        dialog.review(endpoint, original)
        val call = dialog.call()
        assertTrue(call.confirmed)
        assertEquals(original, call.url)
        assertEquals(endpoint, call.text)
        assertFalse(item.keptHead().toString().contains("tool.example"))
        dialog.edit("""{"photoId":"123"}""")
        assertFalse(dialog.call().confirmed)
        assertFalse(item.keptHead().toString().contains("photoId"))
        assertTrue(KuaishouSupplement(item).text.isEmpty())
        dialog.edit("图".repeat(700_000))
        assertTrue(dialog.problem.isNotEmpty())
        assertTrue(dialog.text.isEmpty())
    }

    @Test fun malformedSettingsCannotActivateAutomaticRequests() {
        val service = KsService()
        val endpoint = "https://public.example/parse"
        for (r in listOf(
            JSONObject().put("endpoint", endpoint).put("auto", "true"),
            JSONObject().put("endpoint", JSONObject.NULL).put("auto", true),
            JSONObject().put("endpoint", endpoint).put("auto", true).put("error", "读取失败"),
        )) {
            service.loaded(r)
            assertNull(service.homeBatch())
        }
    }

    @Test fun useCurrentBuiltInAddressAndHonorClearedOrCustomSettings() {
        val service = KsService()
        val builtIn = "https://test.example/current"
        val own = "https://own.example/selected"
        fun update(endpoint: String, auto: Boolean) = service.loaded(JSONObject().put("endpoint", endpoint)
            .put("defaultEndpoint", builtIn).put("auto", auto))
        assertNull(service.homeBatch(coldStart = true))
        update(builtIn, true)
        val early = service.homeBatch(coldStart = true)!!
        assertEquals(builtIn, early.endpoint)
        assertTrue(service.saved.builtIn)
        assertEquals(builtIn, service.saved.manualEndpoint)
        update("", false)
        assertNull(service.homeBatch())
        assertFalse(service.active(early))
        val oneOff = KuaishouSupplement(card())
        oneOff.review(service.saved.manualEndpoint, original, service.saved)
        assertFalse(oneOff.rememberAddress)
        assertFalse(oneOff.automatic)
        update(own, false)
        assertEquals(own, service.saved.manualEndpoint)
        assertFalse(service.saved.builtIn)
        assertNull(service.homeBatch())
        update(own, true)
        assertEquals(own, service.homeBatch()!!.endpoint)
        assertNull(service.homeBatch(coldStart = true))
        update(builtIn, true)
        assertFalse(service.active(early))
        assertNull(service.homeBatch(coldStart = true))
    }

    @Test fun showProviderNoticeOnlyOnActiveKuaishouInput() {
        val on = KsAccess("https://tool.example/", true)
        val off = KsAccess(on.endpoint, false)
        for (shown in listOf(original, "看看 $original?from=share 复制打开", "https://www.kuaishou.com/short-video/abc",
            "https://m.gifshow.com/fw/photo/3xTest", "https://v.kuaishouapp.com/Test/")) {
            assertTrue(on.showAutoHint(shown))
            assertFalse(off.showAutoHint(shown))
        }
        for (hidden in listOf("", "https://www.kuaishou.com/profile/abc", "https://v.kuaishou.com.example/abc",
            "https://example.com/video")) assertFalse(on.showAutoHint(hidden))
    }

    @Test fun savedEndpointAloneDoesNotGrantAccessAndChangingItRevokesQueuedBatches() {
        val service = KsService()
        assertNull(service.homeBatch())
        val endpoint = "https://tool.example/live"
        service.loaded(JSONObject().put("endpoint", endpoint).put("auto", false))
        assertNull(service.homeBatch())
        service.loaded(JSONObject().put("endpoint", endpoint).put("auto", true))
        val batch = service.homeBatch()!!
        assertEquals(endpoint, batch.endpoint)
        assertTrue(service.active(batch))
        service.loaded(JSONObject().put("endpoint", endpoint).put("auto", false))
        assertFalse(service.active(batch))
        service.loaded(JSONObject().put("endpoint", endpoint).put("auto", true))
        assertFalse(service.active(batch))     // 再次同意不包括之前排队的卡片
        val next = service.homeBatch()!!
        service.loaded(JSONObject().put("endpoint", "https://other.example/live").put("auto", true))
        assertFalse(service.active(next))
        service.loaded(JSONObject().put("endpoint", "").put("auto", true))
        assertNull(service.homeBatch())
    }

    @Test fun batchTakesOnlyMissingClipsOnceIncludingCacheHitsAndNoPrivateOrListItems() {
        val service = KsService()
        service.loaded(JSONObject().put("endpoint", "https://tool.example/live").put("auto", true))
        val batch = service.homeBatch()!!
        assertFalse(batch.claim(card().apply { platform = "抖音" }))
        assertFalse(batch.claim(card().apply { fromCollection = true }))
        assertFalse(batch.claim(card().apply { privatePick = "secret" }))
        assertFalse(batch.claim(card().apply { images = images.map { it.copy(live = true) } }))
        assertTrue(batch.claim(card().apply { cached = 1234.0 }))
        assertFalse(batch.claim(card()))
        assertTrue(batch.claim(card(true).apply { videoKey = "KuaishouShare:456" }))
        val edited = card().apply { ksLiveNote = "自动补全失败" }
        assertFalse(edited.keptHead().toString().contains("自动补全"))
    }

    @Test fun editingAReviewedEndpointNeverCarriesApprovalToAnotherService() {
        val dialog = KuaishouSupplement(card())
        dialog.review("https://one.example/", original)
        assertFalse(dialog.rememberAddress)
        assertFalse(dialog.automatic)
        dialog.rememberAddress = true
        dialog.automatic = true
        dialog.edit("https://two.example/")
        assertNull(dialog.target)
        assertFalse(dialog.rememberAddress)
        assertFalse(dialog.automatic)
        assertFalse(dialog.call().confirmed)
        dialog.review("https://two.example/", original)
        dialog.rememberAddress = true
        dialog.automatic = true
        dialog.rememberAddress = false
        assertFalse(dialog.automatic)
    }

    @Test fun confirmedActionNamesBothChangesToAutomaticPermission() {
        val dialog = KuaishouSupplement(card())
        val saved = KsAccess("https://one.example/", true)
        dialog.review(saved.endpoint, original, saved)
        assertTrue(dialog.automatic)
        assertEquals("发送", dialog.confirmText(saved))
        dialog.automatic = false
        assertEquals("关闭自动并发送", dialog.confirmText(saved))
        dialog.review("https://another.example/", original, saved)
        assertEquals("仅本次发送", dialog.confirmText(saved))
        dialog.rememberAddress = true
        assertEquals("替换并发送", dialog.confirmText(saved))
        dialog.automatic = true
        assertEquals("开启并发送", dialog.confirmText(saved))
    }

    @Test fun manualAndAutoShareOneRequestAndBatchWaitsForVisibleResultsOnly() {
        val service = KsService()
        val first = card()
        val another = card().apply { videoKey = "KuaishouShare:456" }
        assertTrue(service.begin(first.videoKey))
        assertFalse(service.begin(first.videoKey))
        assertTrue(service.busy(first))
        assertFalse(service.busy(another))
        assertEquals(1, service.pending(listOf(first, another)))
        assertEquals(0, service.pending(listOf(another)))
        service.finish(first.videoKey)
        assertEquals(0, service.pending(listOf(first, another)))
        assertTrue(service.begin(first.videoKey))
    }

    @Test fun swapOnlyTheCurrentResultAndKeepSelectionsStarAndHistory() {
        for (handPicked in listOf(true, false)) {
            val item = card()
            val star = item.favoriteLink()
            val history = item.history
            item.pick = setOf(1, 3)
            if (handPicked) item.choose(0)
            val changes = mutableListOf<String>()
            val added = KuaishouSupplement(item).applyResult(updated(item),
                { changes.add("+$it") }, { changes.add("-$it") })
            assertEquals(1, added)
            assertEquals(listOf("+parse:after", "-parse:before"), changes)
            assertEquals("parse:after", item.key)
            assertEquals(if (handPicked) "still" else "live", item.options[item.selected].choice)
            assertEquals(setOf(1, 3), item.pick)
            assertSame(history, item.history)
            assertEquals(star, item.favoriteLink())
            assertEquals(listOf(true, false, false), item.images.map { it.live })
        }
    }

    @Test fun replaceUnavailableMusicMovieWithLive() {
        val item = card(true)
        item.choose(1)
        assertEquals(1, KuaishouSupplement(item).applyResult(updated(item), { true }, {}))
        assertEquals("live", item.options[item.selected].choice)
        assertEquals("", item.picked)
        assertFalse(item.canCompleteKsLive())
    }

    @Test fun earlierPartialDownloadDoesNotCoverNewClipsWithTheSameQualityChoice() {
        val item = card()
        val live = item.options.first().copy(choice = "live", tag = "图文 · 实况视频")
        item.options = listOf(live)
        val old = DownloadTask(1, item, 0, false, false)
        assertTrue(old.coversBatch(item))
        item.options = listOf(live.copy(tag = "图文 · 实况视频（2 段）"))
        val full = DownloadTask(2, item, 0, false, false)
        assertFalse(old.coversBatch(item))
        assertFalse(old.duplicates(full))
        old.status = TaskStatus.DONE
        assertFalse(old.coversBatch(item))
        assertTrue(full.coversBatch(item))
        assertTrue(full.duplicates(DownloadTask(3, item, 0, false, false)))
    }

    @Test fun rejectRemovedChangedOrMismatchedCardsWithoutAlteringTheOldResult() {
        val item = card()
        val dialog = KuaishouSupplement(item)
        assertFalse(dialog.current(emptyList()))
        assertTrue(dialog.current(listOf(item)))
        val result = updated(item)
        assertEquals(0, dialog.applyResult(result, { false }, { fail() }))
        assertEquals(0, dialog.applyResult(updated(item).put("video_key", "another"), { fail(); false }, { fail() }))
        result.getJSONArray("images").getJSONArray(0).put(0, 3)
        assertEquals(0, dialog.applyResult(result, { fail(); false }, { fail() }))
        item.generation++
        assertFalse(dialog.current(listOf(item)))
        assertEquals("parse:before", item.key)
        assertTrue(item.images.none { it.live })
    }
}
