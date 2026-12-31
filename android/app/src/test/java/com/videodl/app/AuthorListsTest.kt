package com.videodl.app

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class AuthorListsTest {
    @Test fun currentDoesNotImplyTheNextEpisodeWasFound() {
        val one = Episode(0, "https://www.kuaishou.com/short-video/v", "系列", 0.0)
        val sheet = EpisodeSheet("短剧", "系列", 0, listOf(one), platform = "快手")
        assertFalse(sheet.canSelectFollowing)
        assertTrue(EpisodeSheet("合集", "系列", 0, listOf(one)).canSelectFollowing)
    }

    private fun profile(platform: String, key: String) = JSONObject()
        .put("kind", platform + "主页").put("platform", platform).put("title", "茶汤")
        .put("avatar", "https://www.douyin.com/face.jpg").put("source", key)
        .put("sources", JSONArray()
            .put(JSONObject().put("key", key).put("kind", "作者作品").put("label", "作品"))
            .put(JSONObject().put("key", "series:3").put("kind", "短剧").put("label", "短剧 · 寻茶"))
            .put(if (platform == "快手" || key.startsWith("dyfav:"))
                JSONObject().put("key", "fav:2").put("kind", "收藏夹").put("label", "收藏夹 · 旅行")
            else JSONObject().put("key", "mix:2").put("kind", "合集").put("label", "合集 · 旅行")))
        .put("entries", JSONArray().put(JSONObject().put("url", "https://example.org/1").put("title", "温杯")))
        .put("posts", JSONObject().put("next", 2).put("total", 20))

    @Test fun keepsAvatarAndPageAcrossSources() {
        for ((site, key) in listOf("抖音" to "douyin:11", "快手" to "ks:11")) {
            val card = VideoItem(1, "https://example.org/home", 1)
            card.fillList(profile(site, key))
            val sheet = checkNotNull(card.sheet)
            assertEquals("https://www.douyin.com/face.jpg", card.thumbnail)
            assertTrue(sheet.isPosts)
            assertTrue(sheet.summary().contains("短剧"))
            assertEquals(site == "快手", sheet.summary().contains("收藏夹"))
            sheet.selectSource("series:3", emptyList(), null)
            assertFalse(sheet.isPosts)
            assertTrue(sheet.summary().contains("寻茶"))
            sheet.selectSource(sheet.sources.last().key, emptyList(), JSONObject().put("next", 2).put("total", 8))
            assertTrue(sheet.isPosts)
            assertTrue(sheet.summary().contains("旅行"))
            assertTrue(sheet.restorePosts(key))
            assertEquals("温杯", sheet.episodes.single().title)
            assertEquals(2, sheet.posts?.getInt("next"))
            card.fillList(profile(site, key).removeAvatar())
            assertEquals("", card.thumbnail)
        }
    }

    private fun JSONObject.removeAvatar() = apply { remove("avatar") }

    @Test fun singleKuaishouEpisodeCanPage() {
        val sheet = sheetOf(profile("快手", "ksseries:5").put("kind", "短剧"))
        assertTrue(sheet.isPosts)
        assertFalse(sheet.isProfile)
        val episode = Episode(0, "https://example.org/5", "清泉", 0.0)
        assertEquals("清泉", episode.rowTitle("短剧"))
        assertEquals("清泉", episode.copy(episode = "第05集").rowTitle("短剧"))
        assertEquals("第05集 清泉", episode.copy(no = 5, episode = "第05集").rowTitle("短剧"))
        assertTrue(episode.copy(title = "第99集 清泉", no = 2, episode = "第02集").rowTitle("短剧").startsWith("第02集"))
        assertEquals("第02集 清泉", episode.copy(title = "第2集 清泉", no = 2, episode = "第02集").rowTitle("短剧"))
    }

    @Test fun interruptedKuaishouSeriesShowsProgressOnlyWhenResumable() {
        val state = JSONObject().put("next", 95).put("note", "已回查 115 / 350 个同名作品")
        val card = profile("快手", "ksseries:5").put("kind", "短剧").put("posts", state)
        val sheet = sheetOf(card)
        sheet.showSeriesProgress()
        assertTrue(sheet.postMessage.contains("可继续读取"))
        assertTrue(sheet.postMessage.contains("115 / 350"))
        sheet.dismiss()
        state.put("next", 0).put("note", "网站要求验证")
        sheet.showSeriesProgress()
        assertEquals("", sheet.postMessage)
        assertEquals("网站要求验证", sheet.posts?.getString("note"))
        assertEquals(50L, sheet.postDelayMillis)
        assertEquals(500L, sheetOf(profile("快手", "ks:5")).postDelayMillis)
        assertEquals(4000L, sheetOf(profile("抖音", "douyin:5")).postDelayMillis)
    }

    @Test fun kuaishouSeriesRejectsStaleBatchBeforeWritingAndKeepsAcceptedRows() {
        for (kind in listOf("短剧", "快手主页")) {
            val sheet = sheetOf(profile("快手", "ksseries:5").put("kind", kind))
            val previous = sheet.posts!!
            val row = sheet.episodes.single()
            var commits = 0
            for (next in listOf(2, 1)) {
                assertFalse(sheet.acceptSeriesPage(2, JSONObject().put("next", next)) { commits++; true })
                assertTrue(sheet.postMessage.contains("未返回新的一页"))
            }
            assertEquals(0, commits)
            assertSame(previous, sheet.posts)
            assertSame(row, sheet.episodes.single())
            sheet.postMessage = ""
            val ok = sheet.acceptSeriesPage(2, JSONObject().put("next", 3)) { commits++; false }
            if (kind == "短剧") {
                assertFalse(ok)
                assertTrue(sheet.postMessage.contains("重新打开选集"))
                assertSame(previous, sheet.posts)
                assertSame(row, sheet.episodes.single())
                assertEquals(1, commits)
            } else {
                assertTrue(ok)
                assertEquals(0, commits)
            }
            assertTrue(sheet.acceptSeriesPage(2, JSONObject().put("next", 0)) { true })
            assertEquals(50L, sheet.postDelayMillis)
        }
    }

    @Test fun quickSearchPausesAfterTheAcceptedBatchAndKeepsTheRemainingPages() {
        for (kind in listOf("短剧", "快手主页")) {
            val sheet = sheetOf(profile("快手", "ksseries:5").put("kind", kind))
            val row = sheet.episodes.single()
            val state = JSONObject().put("next", 4).put("quick_pause", true).put("note", "还缺 3 集")
            sheet.posts = state
            assertFalse(sheet.pauseQuickSearch(PostReadMode.ALL, 210_000L))
            assertEquals("", sheet.postMessage)
            assertTrue(sheet.pauseQuickSearch(PostReadMode.QUICK, 1L))
            assertTrue(sheet.postMessage.contains("还缺 3 集"))
            assertTrue(sheet.postMessage.contains("快速查找已暂停"))
            assertTrue(sheet.postMessage.contains("读取剩余全部"))
            sheet.dismiss()
            assertSame(state, sheet.posts)
            assertEquals(4, state.getInt("next"))
            assertSame(row, sheet.episodes.single())
            sheet.posts = JSONObject().put("next", 5)
            assertFalse(sheet.pauseQuickSearch(PostReadMode.QUICK, 179_999L))
            assertEquals("", sheet.postMessage)
            assertTrue(sheet.pauseQuickSearch(PostReadMode.QUICK, 180_000L))
        }
    }

    @Test fun quickSearchLeavesTerminalNotesAndExpiredSeriesIntactForReopen() {
        for (expired in listOf(false, true)) {
            val sheet = sheetOf(profile("快手", "ksseries:5").put("kind", "短剧"))
            val note = if (expired) "网页已关闭，请重新打开选集" else "网页未返回其他集"
            val state = JSONObject().put("next", 0).put("expired", expired)
                .put("quick_pause", true).put("note", note)
            var committed = false
            assertTrue(sheet.acceptSeriesPage(2, state) { committed = true; true })
            assertTrue(committed)
            sheet.posts = state
            assertFalse(sheet.pauseQuickSearch(PostReadMode.QUICK, 180_000L))
            assertEquals("", sheet.postMessage)
            sheet.dismiss()
            sheet.showSeriesProgress()
            assertEquals("", sheet.postMessage)
            assertEquals(note, sheet.posts!!.getString("note"))
            assertEquals(expired, sheet.posts!!.getBoolean("expired"))
        }
        for ((site, key) in listOf("抖音" to "douyin:11", "快手" to "ks:11")) {
            val sheet = sheetOf(profile(site, key))
            assertFalse(sheet.pauseQuickSearch(PostReadMode.QUICK, 180_000L))
            assertEquals("", sheet.postMessage)
        }
    }

    @Test fun localSeriesKeepsNumbersAndSelectionOrder() {
        val sheet = sheetOf(JSONObject().put("kind", "短剧").put("platform", "快手").put("title", "茶园")
            .put("current", 0).put("episodes", 2).put("local_catalog", true)
            .put("entries", JSONArray().put(JSONObject().put("url", "https://www.kuaishou.com/short-video/a")
                .put("title", "茶园").put("episode", "第01集").put("no", 1))
                .put(JSONObject().put("url", "https://www.kuaishou.com/short-video/b")
                    .put("title", "茶园").put("episode", "第02集").put("no", 2))))
        assertTrue(sheet.canSelectFollowing)
        assertTrue(sheet.localCatalog)
        assertFalse(sheet.isPosts)
        assertEquals("第02集 茶园", sheet.episodes.last().rowTitle(sheet.rowKind))
    }

    @Test fun categoryRowsAndAmbiguousAccounts() {
        val rows = episodesOf(JSONArray().put(JSONObject().put("url", "").put("id", "71").put("title", "风声")
            .put("metadata_only", true).put("subtitle", "田野")))
        assertTrue(rows.single().off)
        assertEquals("田野", rows.single().subtitle)
        assertEquals("71", rows.single().seenKey)
        assertEquals("B", douyinSession("sessionid=B; visitor=1; sessionid=B"))
        assertNull(douyinSession("sessionid=A; sessionid=B"))
        assertNull(douyinSession("other=A"))
        val token = FavoriteRequest()
        val first = token.begin()
        token.invalidate()
        assertFalse(token.isCurrent(first))
        assertTrue(token.isCurrent(token.begin()))
    }

    @Test fun privateFoldersDoNotSurviveDismissal() {
        val sheet = sheetOf(profile("抖音", "dyfav:1").put("private", true).put("kind", "我的收藏"))
        sheet.selectSource("dyfav:2", listOf(Episode(0, "https://example.org/2", "私密", 0.0)), JSONObject())
        sheet.dismiss()
        assertTrue(sheet.episodes.isEmpty())
        assertTrue(sheet.pages.isEmpty())
        assertTrue(sheet.sources.isEmpty())
        assertNull(sheet.posts)
    }

    @Test fun kuaishouLoginUsesDesktopOrigin() {
        val site = LOGIN_SITES.single { it.key == siteKey("www.kuaishou.com") }
        assertEquals("https://www.kuaishou.com/", site.url)
        assertEquals(listOf("kuaishou.com"), site.domains)
        assertEquals(listOf("kuaishou.server.webday7_st", "kuaishou.server.web_st"), site.names)
        assertEquals(false, needsVpn("kuaishou.com"))
        assertEquals("https://www.kuaishou.com", postsOrigin("https://www.kuaishou.com/profile/3x?a=1"))
        assertEquals("https://www.kuaishou.com", postsOrigin("https://www.kuaishou.com/short-video/3x"))
        assertEquals("https://www.douyin.com", postsOrigin("https://www.douyin.com/user/self"))
        assertNull(postsOrigin("https://www.kuaishou.com@else.invalid/profile/3x"))
        assertNull(postsOrigin("https://www.kuaishou.com/profile/../test"))
        assertNull(postsOrigin("http://www.kuaishou.com/profile/3x"))
    }
}
