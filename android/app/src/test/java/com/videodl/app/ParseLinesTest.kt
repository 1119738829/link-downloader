package com.videodl.app

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.yield
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ParseLinesTest {
    @Test fun oneAtATimeAndSaysWhereItIs() = runBlocking {
        val waits = ArrayDeque(listOf(0.0, 0.02, 0.0, 0.0, 0.0))
        var most = 0
        val done = mutableListOf<String>()
        val texts = HashMap<String, MutableList<String>>()
        val gone = mutableSetOf("3")
        var running = 0
        val lines = ParseLines(this) { _, site, many, busy ->
            assertEquals("a.com" to 5, site to many)
            most = maxOf(most, busy)
            if (busy > 0) 1.0 else waits.removeFirst()
        }
        for (i in 1..5) lines.add("a.com", ParseLines.Job("$i", 5, { "$i" !in gone }, { texts.getOrPut("$i") { mutableListOf() }.add(it) }) {
            assertEquals("同时解析了两个", 0, running++)
            yield()
            running--
            done.add("$i")
        })
        assertFalse(lines.idle)
        withTimeout(5000) { while (!lines.idle) yield() }
        assertEquals(listOf("1", "2", "4", "5"), done)          // 3 移除了：不解析，也不占时间
        assertTrue(waits.isEmpty())
        assertEquals(1, most)
        assertEquals("排队中，前面还有 5 个", texts["5"]!!.first())
        assertTrue("1 秒后开始解析" in texts["2"]!!)
        for (i in listOf("1", "2", "4", "5")) assertEquals("", texts[i]!!.last())
    }

    @Test fun removingOrPausingTheLastItemWakesTheQueue() = runBlocking {
        var wanted = true
        val waiting = CompletableDeferred<Unit>()
        val lines = ParseLines(this) { _, _, _, _ -> 30.0 }
        lines.add("a.com", ParseLines.Job("a1", 2, { wanted }, { waiting.complete(Unit) }) { error("已暂停还在解析") })
        withTimeout(5000) { waiting.await() }
        wanted = false
        lines.wake()
        withTimeout(700) { while (!lines.idle) yield() }
        assertTrue(lines.idle)
    }

    @Test fun oneResumedLinkKeepsTheActiveBatchInterval() = runBlocking {
        val hold = CompletableDeferred<Unit>()
        val done = mutableListOf<Pair<String, Int>>()
        val lines = ParseLines(this) { url, _, many, busy ->
            if (busy > 0) 1.0 else 0.0.also { done.add(url to many) }
        }
        fun job(url: String, many: Int) = ParseLines.Job(url, many, { true }, {}) { if (url == "1") hold.await() }
        lines.add("a.com", job("1", 80))
        withTimeout(5000) { while (done.isEmpty()) yield() }
        val single = Place("", 0, "a.com", 0)
        assertEquals("", lines.rejoin(single, false).line)
        assertEquals("", lines.rejoin(Place("", 0, "b.com", 0), true).line)
        assertEquals(80, lines.rejoin(single, true).many)    // 队首运行中，队里暂时没有别的人
        lines.add("a.com", job("2", 80))
        for (name in listOf("继续", "重试")) {
            val place = lines.rejoin(single, true)
            lines.add(place.line, job(name, place.many))
        }
        repeat(20) { yield() }
        assertEquals(listOf("1" to 80), done)
        hold.complete(Unit)
        withTimeout(5000) { while (!lines.idle) yield() }
        assertEquals(listOf("1" to 80, "2" to 80, "继续" to 80, "重试" to 80), done)
        assertEquals("", lines.rejoin(single, true).line)
    }

    @Test fun anotherSiteDoesNotWait() = runBlocking {
        val hold = CompletableDeferred<Unit>()
        val done = mutableListOf<String>()
        val lines = ParseLines(this) { _, _, _, busy -> if (busy > 0) 1.0 else 0.0 }
        fun job(name: String, run: suspend () -> Unit = {}) = ParseLines.Job(name, 2, { true }, {}) { run(); done.add(name) }
        lines.add("a.com", job("a1") { hold.await() })
        repeat(20) { yield() }
        lines.add("a.com", job("a2"))               // 队里没有人在等了，可是 a1 还没完：不能另起一队马上开始
        lines.add("b.com", job("b1"))
        repeat(20) { yield() }
        assertEquals(listOf("b1"), done)
        hold.complete(Unit)
        withTimeout(5000) { while (!lines.idle) yield() }
        assertEquals(listOf("b1", "a1", "a2"), done)
        lines.add("a.com", job("a3"))               // 排完了再来的，照样有人管
        withTimeout(5000) { while (!lines.idle) yield() }
        assertEquals("a3", done.last())
    }

    @Test fun startsTheNextWhileOthersRun() = runBlocking {
        val hold = CompletableDeferred<Unit>()
        val texts = HashMap<String, String>()
        val started = mutableListOf<String>()
        val lines = ParseLines(this) { _, _, _, busy -> if (busy >= 2) 1.0 else 0.0 }
        for (i in 1..4) lines.add("a.com", ParseLines.Job("$i", 4, { true }, { texts["$i"] = it }) { started.add("$i"); hold.await() })
        withTimeout(5000) { while (started.size < 2 || texts["4"] != "排队中，前面还有 3 个") yield() }
        assertEquals(listOf("1", "2"), started)
        assertEquals("排队中，前面还有 2 个", texts["3"])
        hold.complete(Unit)                         // 有一个完了马上轮到下一个，不用等满一秒
        withTimeout(900) { while (started.size < 4) yield() }
        assertEquals(listOf("", "", "", ""), texts.toSortedMap().values.toList())
    }

    @Test fun automaticDownloadWaitsForTheQualityAskedFor() {
        val opts = listOf(1080, 720).map { QualityOpt("${it}p", "${it}p", "video", 0, it, 1) } + QualityOpt("仅音频", "音频", "audio", 0, 0, 1)
        for (why in listOf("verify", "timeout")) {
            assertTrue(holdDownload(opts, why, 0))
            assertFalse(holdDownload(opts, why, 1080))
            assertFalse(holdDownload(opts, why, 720))
            assertTrue(holdDownload(opts.drop(1), why, 1080))
        }
        assertFalse(holdDownload(opts, "", 0))
        // 「再查一次」：还是没查到，又比原来少的不要；查到了、一样多的照新的
        fun got(res: Int, unseen: String) = org.json.JSONObject("""{"unseen": "$unseen", "options": [{"label": "", "tag": "${res}p", "kind": "video", "res": $res, "choice": "c"}]}""")
        assertTrue(gotLess(opts, got(720, "timeout"), true))
        assertFalse(gotLess(opts, got(1080, "timeout"), true))
        assertFalse(gotLess(opts, got(720, ""), true))
        // 一样高，原来有的 60 帧、HDR、原画那一行没了，也是比原来少；多了 60 帧的不算少。电脑的 test_second_look_got_less 里是同一张表
        fun row(tag: String) = QualityOpt("", tag, if (tag == "音频") "audio" else "video", 0, Regex("\\d+").find(tag)?.value?.toInt() ?: 0, 1)
        fun less(old: String, new: String, hdr: Boolean): Boolean {
            val options = new.split(" ").map(::row).joinToString { """{"label": "", "tag": "${it.tag}", "kind": "${it.kind}", "res": ${it.res}, "choice": "c"}""" }
            return gotLess(old.split(" ").map(::row), org.json.JSONObject("""{"unseen": "timeout", "options": [$options]}"""), hdr)
        }
        for ((old, new, less) in listOf(
            Triple("1080p 720p 音频", "720p 音频", true), Triple("1080p 720p", "1080p", false), Triple("720p", "1080p 720p", false),
            Triple("1080p60 1080pHDR 1080p", "1080p 720p", true), Triple("1080p60 1080p", "1080p", true), Triple("1080pHDR 1080p", "1080p60 1080p", true),
            Triple("1080p", "1080p60", false), Triple("1080p", "1080pHDR", true), Triple("1080pHDR 1080p", "1080p60HDR 1080p", false),
            Triple("原画1080p 1080p", "1080p", true), Triple("1080p60 720p60", "1080p60 720p", false), Triple("1080p", "音频", true), Triple("音频", "1080p", false)))
            assertEquals("$old → $new", less, less(old, new, true))
        // 设置里关掉了 HDR 再查：原来的 HDR 那几行不算，不能因为少了它就留着旧的。别的照旧
        for ((old, new, less) in listOf(Triple("1080pHDR 1080p", "1080p 720p", false), Triple("1440pHDR 1080p", "1080p", false), Triple("1080p60HDR 1080p60 1080p", "1080p", true),
            Triple("1080pHDR", "720p 音频", false), Triple("1080pHDR 1080p", "720p", true)))
            assertEquals("$old → $new", less, less(old, new, false))
        // 一条推文里有好几个视频、变成了列表、没成：里面没有清晰度，不能因为这个闪退
        for (r in listOf("""{"videos": []}""", """{"playlist": {}}""", """{"error": "没有网络"}""")) assertFalse(gotLess(opts, org.json.JSONObject(r), true))
    }

    /** 自己挑过的，重新解析以后还在就还选它；换了默认的，按新的来 */
    @Test fun keepsWhatWasPicked() {
        fun opts(vararg res: Int) = res.map { QualityOpt("${it}p", "${it}p", "video", 0, it, 1, choice = "c$it") }
        val item = VideoItem(1, "a", 1)
        item.options = opts(1080, 720)
        item.settle(0, keep = true)
        assertEquals(0, item.selected)
        item.choose(1)
        item.options = opts(2160, 1080, 720)
        item.settle(0, keep = true)
        assertEquals(2, item.selected)
        item.options = opts(2160, 1080)             // 没有了：按默认的，以后也不再找它
        item.settle(0, keep = true)
        assertEquals(0, item.selected)
        item.options = opts(2160, 1080, 720)
        item.settle(0, keep = true)
        assertEquals(0, item.selected)
        item.choose(1)
        item.settle(2)                              // 换了默认清晰度
        item.options = opts(720, 360)
        item.settle(1, keep = true)
        assertEquals(1, item.selected)
    }
}
