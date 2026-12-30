package com.videodl.app

import org.junit.Assert.*
import org.junit.Test

class KuaishouActionsTest {
    private val canonical = "https://www.kuaishou.com/short-video/3xDemo"

    @Test fun offerOriginalWorkOnlyForMissingMotionOnKuaishouImages() {
        val item = VideoItem(1, canonical, 0).apply {
            state = "ok"
            platform = "快手"
            notice = "快手分享页未提供实况视频。"
        }
        assertFalse(item.showKuaishouWorkLink())
        val still = GalleryImage(1, "", false, "")
        val moving = GalleryImage(2, "", true, "")
        item.images = listOf(still)
        assertTrue(item.showKuaishouWorkLink())
        item.images = listOf(still, moving)
        item.notice = "快手分享页的 2 张图片中只有 1 张提供了实况视频。"
        item.pick = setOf(2)
        assertTrue(item.showKuaishouWorkLink())
        item.images = listOf(moving)
        assertFalse(item.showKuaishouWorkLink())
        item.images = listOf(still)
        item.platform = "抖音"
        assertFalse(item.showKuaishouWorkLink())
        item.platform = "快手"
        item.notice = ""
        assertFalse(item.showKuaishouWorkLink())
        item.notice = "可合成配乐视频"
        assertFalse(item.showKuaishouWorkLink())
        item.notice = "提取实况视频"
        assertFalse(item.showKuaishouWorkLink())
    }

    @Test fun hideOnlyTheRepeatedWarningOnTheCardAndKeepTheRecordedSummary() {
        val full = "31 张图片 · 网页未提供实况视频"
        val item = VideoItem(1, canonical, 0).apply {
            state = "ok"
            platform = "快手"
            images = (1..31).map { GalleryImage(it, "", false, "") }
            gallery = full
        }
        assertEquals(full, item.cardGallerySummary())
        item.notice = "快手分享页未提供实况视频。"
        assertEquals("31 张图片", item.cardGallerySummary())
        assertEquals(full, item.gallery)
        item.platform = "其他网站"
        assertEquals(full, item.cardGallerySummary())
        item.platform = "快手"
        item.gallery = "31 张图片 · 2 段实况"
        item.notice = "快手分享页的 31 张图片中只有 2 张提供了实况视频。"
        assertEquals(item.gallery, item.cardGallerySummary())
    }

    @Test fun keepOriginalOfficialSharePathsWithCanonicalAsBackup() {
        for (original in listOf("https://v.kuaishou.com/Ab-c_1/", "https://v.kuaishouapp.com/s/A-b/?source=share",
                "https://www.kuaishou.com/f/Cd1", "https://kuaishou.com/short-video/3xDemo",
                "https://m.gifshow.com/fw/photo/3xDemo?share=1", "https://v.m.chenzhongtech.com/fw/photo/3xDemo",
                "https://m.kuaishou.com/fw/long-video/3xDemo")) {
            assertEquals(original, kuaishouWorkUrl(original, canonical))
        }
        for (url in listOf("", "http://v.kuaishou.com/Abc", "kwai://photo/abc",
                "https://v.kuaishou.com.evil.example/abc", "https://example.invalid@v.kuaishou.com/abc",
                "https://v.kuaishou.com@example.invalid/abc", "https://kuaishou.com:1234/f/abc",
                "https://www.kuaishou.com/login", "https://www.kuaishou.com/f/../login",
                "https://v.kuaishou.com/abc%2Flogin", "https://mygifshow.com/fw/photo/3xDemo")) {
            assertEquals(canonical, kuaishouWorkUrl(url, canonical))
            assertNull(kuaishouWorkUrl(url, url))
        }
    }

    @Test fun neverSendTheShareBackToThisAppAndCopyOnlyIfOpeningFails() {
        val launches = mutableListOf<Boolean>()
        var copies = 0
        fun act(vararg targets: String) = openKuaishouOrCopy("self", targets.toList(), { launches += it }, { copies++ })
        assertNull(act("browser"))
        assertNull(act("self", "browser"))
        assertEquals(listOf(false, true), launches)
        assertEquals(0, copies)
        assertTrue(act("self").orEmpty().contains("已复制"))
        assertTrue(act().orEmpty().contains("已复制"))
        assertEquals(2, launches.size)
        assertEquals(2, copies)
        assertTrue(openKuaishouOrCopy("self", listOf("browser"), { error("gone") }, { copies++ }).orEmpty().contains("已复制"))
        assertEquals(3, copies)
        assertFalse(openKuaishouOrCopy("self", emptyList(), { fail() }, { error("no clipboard") }).orEmpty().contains("已复制"))
    }
}
