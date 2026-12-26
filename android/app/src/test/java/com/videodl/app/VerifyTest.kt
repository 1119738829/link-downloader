package com.videodl.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** 人机验证由用户自己点（Verify.kt） */
class VerifyTest {
    @Test fun doneWhenTheGateIsGoneTwice() {
        fun looks(vararg gates: Boolean) = GateWatch().let { w -> gates.map { w.look(it) } }
        assertEquals("做完了，网页自己转走", listOf(false, false, false, true), looks(true, true, false, false))
        assertEquals("网页重新打开的那一下没有标题，不算做完", listOf(false, false, false, false, true), looks(true, false, true, false, false))
        assertFalse("一直没有验证：能正常看，等用户点「完成」", looks(false, false, false, false).any { it })
        val w = GateWatch()
        assertFalse(w.on)
        w.look(true)
        assertTrue("还停着，「完成」要先问一句", w.on)
        w.look(false)
        assertFalse(w.on)
    }

    @Test fun whichSite() {
        assertEquals("douyin.com", verifyAsked("抖音要求人机验证（这个网络解析得太频繁了）：过一个小时左右，或者换一个网络再试")?.key)
        assertEquals("kuaishou.com", verifyAsked("下载失败：快手要求人机验证，请稍后重试")?.key)
        listOf("", "抖音要登录", "YouTube 仍要求人机验证：导入的登录信息可能已失效").forEach { assertNull(it, verifyAsked(it)) }
        assertEquals("短链接、分享页在别的域名上，也是抖音", listOf("douyin.com", "iesdouyin.com", "snssdk.com"), verifySite("https://v.douyin.com/a/", "douyin.com")?.domains)
    }

    @Test fun whoseCookies() {
        assertTrue(underSite("https://aweme.snssdk.com/aweme/v1/play/?video_id=1", "snssdk.com"))
        assertTrue(underSite("https://WWW.Douyin.com:443/video/1", "douyin.com"))
        assertTrue(underSite("https://douyin.com", "douyin.com"))
        listOf("https://notdouyin.com/a", "https://a.com/douyin.com", "", "douyin.com").forEach { assertFalse(it, underSite(it, "douyin.com")) }
    }
}
