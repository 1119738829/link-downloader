package com.videodl.app

import org.json.JSONObject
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

    /** 下载失败的，和重开以后接着下、重新解析时才碰到的（停着，原因写在说明里），旁边都有「去验证」 */
    @Test fun whichDownloads() {
        fun task(how: String, work: DownloadTask.() -> Unit) = VideoJob().pausedTask(1).apply { status = how; error = ""; note = ""; work() }.gate?.key
        val said = "抖音要求人机验证（这个网络解析得太频繁了）：点「去验证」自己做一下"
        assertEquals("douyin.com", task(TaskStatus.FAILED) { error = said })
        assertEquals("douyin.com", task(TaskStatus.PAUSED) { note = said })
        assertNull(task(TaskStatus.PAUSED) { note = "继续时会联网核对来源" })
        assertNull(task(TaskStatus.DONE) { note = said })
        assertNull(task(TaskStatus.RUNNING) { error = said; note = said })
    }

    /** 只有这次在网页里新登录的才存。网页组件里以前的登录，不能盖掉后来导入的那一份 */
    @Test fun onlyANewLoginIsSaved() {
        fun login(a: String?, visitor: String = "x") = JSONObject().put("douyin.com", JSONObject().put("ttwid", visitor).apply { a?.let { put("sessionid", it) } })
        fun now(cookies: JSONObject) = loginValues(cookies, listOf("sessionid"))
        assertEquals("没登录", emptySet<String>(), now(login(null)))
        assertEquals("一直是原来那个账号", emptySet<String>(), now(login("A", "y")) - now(login("A")))
        assertEquals("换了账号", setOf("B"), now(login("B")) - now(login("A")))
        assertEquals("退出了", emptySet<String>(), now(login(null)) - now(login("A")))
        val both = login("A").put("iesdouyin.com", JSONObject().put("sessionid", "A"))
        assertEquals("同一个账号，网站在另一个域名上也写了一份", emptySet<String>(), now(both) - now(login("A")))
    }

    /** 登录了别的网站，停在人机验证上的不跟着重试：照样过不去，还白白多请求一次 */
    @Test fun loggingInElsewhere() {
        fun card(act: String, site: String = "douyin.com") = VideoItem(1, "a", 1).apply { state = "error"; this.act = act; loginSite = site }
        assertFalse(card("verify").afterLogin(listOf("x.com")))
        assertTrue("登录的就是它", card("verify").afterLogin(listOf("x.com", "douyin.com")))
        assertTrue(card("login", "x.com").afterLogin(listOf("x.com")))
        assertTrue("别的原因没成的，还和以前一样都试一次", card("").afterLogin(listOf("x.com")))
        assertFalse(card("login").apply { dead = true }.afterLogin(listOf("douyin.com")))
        assertFalse(card("").apply { state = "ok" }.afterLogin(listOf("douyin.com")))
    }

    @Test fun whoseCookies() {
        assertTrue(underSite("https://aweme.snssdk.com/aweme/v1/play/?video_id=1", "snssdk.com"))
        assertTrue(underSite("https://WWW.Douyin.com:443/video/1", "douyin.com"))
        assertTrue(underSite("https://douyin.com", "douyin.com"))
        listOf("https://notdouyin.com/a", "https://a.com/douyin.com", "", "douyin.com").forEach { assertFalse(it, underSite(it, "douyin.com")) }
    }
}
