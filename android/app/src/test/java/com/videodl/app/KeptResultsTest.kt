package com.videodl.app

import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import kotlin.coroutines.ContinuationInterceptor
import kotlin.coroutines.CoroutineContext

/** 解析结果留在手机上：什么时候存、存哪些、怎么摆出来（KeptResults.kt）。真的存和读在 tools/offline/results.py */
class KeptResultsTest {
    /** 假的存放处，存着的样子和 bridge_results.py 给的一样 */
    private class Shelf : ResultShelf {
        var place = emptyList<String>() to emptyList<String>()
        val cards = HashMap<String, JSONObject>()
        val log = ArrayList<String>()
        override fun ids() = place
        override fun order(ids: List<String>, rest: List<String>) {
            place = ids to rest
            cards.keys.retainAll((ids + rest).toSet())
            log += "排好 ${ids.size} ${rest.size}"
        }
        override fun keep(sid: String, head: String, whole: Boolean, key: String, sheet: String) {
            val h = JSONObject(head)
            log += (if (whole) "整份 " else "选择 ") + h.getString("url")
            val result = when {
                !whole -> cards[sid]?.optJSONObject("result")
                sheet.isNotEmpty() -> JSONObject().put("playlist", JSONObject(sheet))
                h.getString("state") == "ok" -> parsed(key)
                else -> null
            }
            cards[sid] = JSONObject().put("head", h).apply { result?.let { put("result", it) } }
        }
        override fun open(sid: String): JSONObject? = cards[sid]?.let { JSONObject(it.toString()) }
        override fun dropPixiv() = cards.filterValues { "pixiv" in it.getJSONObject("head").getString("url") }.keys.toSet().also { cards.keys.removeAll(it) }
        fun said() = log.toList().also { log.clear() }
    }

    /** 和真的一样，读写都要等一会儿才回来，这中间别的事照常发生 */
    private class Later(scope: CoroutineScope) : CoroutineDispatcher() {
        private val loop = scope.coroutineContext[ContinuationInterceptor] as CoroutineDispatcher
        override fun dispatch(context: CoroutineContext, block: Runnable) = loop.dispatch(context, block)
    }

    /** 一次打开软件 */
    private class Life(private val shelf: Shelf, scope: CoroutineScope) {
        val items = ArrayList<VideoItem>()
        val said = ArrayList<String>()
        private var ids = 0L
        val kept = KeptResults(items, scope, { ++ids }, { item, r -> item.fill(r, emptySet(), { true }) { 0 } }, { items.remove(it) }, { said += it },
            Later(scope), shelf)

        fun add(url: String, state: String = "ok", key: String = "k:$url") = VideoItem(++ids, url, 1).also {
            if (state == "ok") it.fill(parsed(key), emptySet(), { true }) { 0 }
            it.state = state
            items.add(0, it)
        }
        suspend fun sync() { kept.sync(); repeat(9) { yield() } }
        suspend fun open() { kept.open(); repeat(99) { yield() } }
        val urls get() = items.map { it.url }
    }

    private companion object {
        fun parsed(key: String) = JSONObject("""{"key": "$key", "video_key": "v", "url": "https://a/page", "title": "标题", "platform": "抖音", "unseen": "",
            "options": [${listOf(1080, 720).joinToString { """{"label": "${it}p", "tag": "${it}p", "kind": "video", "res": $it, "choice": "c$it"}""" }}],
            "images": [[1, "a", true, "b"], [2, "c", false, "d"]], "subs": ["简中"], "collection": {"kind": "合集", "title": "全集", "current": 1, "count": 9}}""")
        fun look(item: VideoItem) = listOf(item.keptHead().toString(), item.title, item.platform, item.options, item.selected, item.pick, item.images, item.subs,
            item.collection, item.uploader, item.listLabel, item.listInfo, item.sheet?.run { listOf(kind, title, episodes, source, posts?.toString(), episodeCount) })
    }

    private fun lives(work: suspend CoroutineScope.(Shelf, suspend () -> Life) -> Unit) = runBlocking {
        val shelf = Shelf()
        work(shelf) { Life(shelf, this).also { it.kept.load(true) } }
    }

    @Test fun cardsComeBackAsTheyWere() = lives { shelf, start ->
        val one = start()
        one.add("wait", "parsing").autoRes = 0
        one.add("paused", "paused").playlet = "短剧"
        one.add("bad", "error").apply {
            error = "要登录"; errorBody = "怎么办"; act = "login"; loginSite = "a.com"; help = "哪一条"; latestError = "换成这句"; outdated = true; dead = true; autoRes = 720
        }
        one.add("list", "parsing").apply {
            fillList(JSONObject("""{"kind": "播放列表", "title": "列表", "label": "播放列表", "summary": "2 个", "platform": "YouTube", "uploader": "甲", "episodes": 3,
                "entries": [{"url": "https://a/1", "title": "一", "duration": 61.5, "no": 1, "p": 2, "group": "上"},
                            {"url": "https://a/2", "title": "二", "invalid": true, "image": true, "date": "2026-01-02", "thumbnail": "t", "playlet": {"id": "2"}}]}"""))
            state = "list"
        }
        one.add("ok").apply { choose(1); pick = setOf(2); fromCollection = true }
        one.add("held").apply { unseen = "timeout"; autoRes = 0; held = true }
        val before = one.items.map(::look)
        one.sync()
        assertEquals(listOf("排好 6 0"), shelf.said().filter { it.startsWith("排好") })
        val held = shelf.cards.getValue(one.items[0].sid)
        held.getJSONObject("result").put("unseen", "timeout")

        val two = start()
        assertEquals(6, two.kept.count)
        two.open()
        assertEquals(0, two.kept.count)
        assertEquals(one.urls, two.urls)
        assertEquals(listOf("ok", "ok", "list", "error", "paused", "paused"), two.items.map { it.state })
        assertEquals(before, two.items.map(::look))
        assertEquals(one.items.map { it.sid }, two.items.map { it.sid })
        assertEquals(listOf(true, false), two.items.take(2).map { it.held })
        assertEquals(listOf(0, null, null, 720, null, 0), two.items.map { it.autoRes })
        assertEquals(listOf("排好 6 0"), shelf.said())              // 只是摆出来，不用再存一遍
        assertEquals(emptyList<String>(), two.said)
    }

    @Test fun onlyChangesAreWritten() = lives { shelf, start ->
        val life = start()
        life.sync()
        assertEquals(emptyList<String>(), shelf.said())             // 还没有卡片：不建文件
        val a = life.add("a")
        val b = life.add("b")
        life.sync()
        assertEquals(listOf("整份 b", "整份 a", "排好 2 0"), shelf.said())
        a.note = "这些不用存"
        a.waiting = true
        life.sync()
        assertEquals(emptyList<String>(), shelf.said())
        a.choose(1)
        life.sync()
        assertEquals(listOf("选择 a"), shelf.said())
        a.state = "parsing"                                         // 正在重新解析：存着的还是原来那一份
        life.sync()
        assertEquals(emptyList<String>(), shelf.said())
        a.fill(parsed("新的"), emptySet(), { true }) { 0 }
        a.state = "ok"
        life.sync()
        assertEquals(listOf("整份 a"), shelf.said())
        assertEquals(1, a.selected)
        life.kept.again(a)                                          // 合集点开以后才读到有哪些
        life.sync()
        assertEquals(listOf("整份 a"), shelf.said())
        life.items.remove(b)
        life.sync()
        assertEquals(listOf("排好 1 0"), shelf.said())
        life.items.clear()
        life.sync()
        assertEquals(listOf("排好 0 0"), shelf.said())
        assertTrue(shelf.cards.isEmpty())
    }

    /** 从私密收藏里选的不存。主页列表正在看私密收藏时不存，关掉以后存的是公开的那些 */
    @Test fun privateThingsStayOut() = lives { shelf, start ->
        val life = start()
        life.add("https://www.pixiv.net/artworks/1").privatePick = "ticket"
        life.sync()
        assertEquals(emptyList<String>(), shelf.said())
        val sources = listOf("pixiv:1:public", "pixiv:1:private").map { EpisodeSource(it, "收藏", 1) }
        val sheet = EpisodeSheet("Pixiv", "甲", -1, listOf(Episode(0, "公开", "公开", 0.0)), sources = sources, source = sources[0].key).apply { posts = JSONObject("""{"next": 1}""") }
        val card = life.add("https://www.pixiv.net/users/1", "list")
        card.sheet = sheet
        sheet.selectSource(sources[1].key, listOf(Episode(0, "私密", "私密", 0.0, privatePixiv = true)), JSONObject())
        life.sync()
        assertFalse(shelf.log.any { "整份" in it })
        sheet.dismiss()
        life.sync()
        assertFalse("私密" in shelf.cards.getValue(card.sid).toString().replace("私密收藏", ""))
        assertTrue("公开" in shelf.cards.getValue(card.sid).toString())
    }

    /** 重开以后没点「回到上次的」，先解析了别的：上次的不丢，点一下接在下面。再下一次还没点，才不要了 */
    @Test fun lastTimeWaitsBelow() = lives { shelf, start ->
        start().run { add("a"); add("b"); sync() }
        val two = start()
        two.add("c")
        two.sync()
        assertEquals(2, two.kept.count)
        val three = start()
        assertEquals(3, three.kept.count)
        three.add("d")
        three.sync()
        assertEquals(1, three.kept.count)                           // 只剩 c，再上一次的不要了
        three.open()
        assertEquals(listOf("d", "c"), three.urls)
        three.sync()
        three.items.clear()
        three.sync()
        assertEquals(0, start().kept.count)
        assertTrue(shelf.cards.isEmpty())
    }

    /** 这次又解析过的不重复摆，除非这次没解析成、上次成了 */
    @Test fun sameLinkAgain() = lives { _, start ->
        start().run { add("later", "paused"); add("bad", "error"); add("good"); add("good"); add("ok"); sync() }
        val two = start()
        two.add("ok"); two.add("good", "error"); two.add("bad", "error"); two.add("later")
        two.open()
        assertEquals(listOf("later", "bad", "ok", "good", "good"), two.urls)
        assertEquals(listOf("ok", "error", "ok", "ok", "ok"), two.items.map { it.state })
        two.sync()
        val three = start()
        repeat(5) { three.add(two.urls[4 - it]) }
        three.open()
        assertEquals(two.urls, three.urls)
        assertEquals(listOf("上次的都已经在列表里了"), three.said)
    }

    /** 正往外摆的时候清空：剩下的不再往外冒，还能再点一次。读不出来的当成还没解析 */
    @Test fun clearedHalfWay() = lives { shelf, start ->
        start().run { repeat(5) { add("$it") }; sync() }
        val two = start()
        two.kept.open()
        assertEquals(0, two.kept.count)
        while (two.items.size < 2) yield()
        two.kept.stop()
        two.items.clear()
        two.sync()
        val left = two.kept.count
        assertTrue("$left", left in 2..3)
        assertTrue(two.items.isEmpty())
        shelf.cards.getValue(shelf.place.second[0]).remove("result")
        two.open()
        assertEquals(left, two.items.size)
        assertEquals(listOf("paused") + List(left - 1) { "ok" }, two.items.map { it.state })
        val three = start()
        shelf.cards.clear()
        three.open()
        assertEquals(listOf("上次的解析结果读不出来了，要重新解析"), three.said)
        assertEquals(0, three.kept.count)
    }

    /** 换了 Pixiv 账号：上次留下来的也去掉，正在摆、刚摆出来的也一样 */
    @Test fun changedPixivAccount() = lives { _, start ->
        val urls = listOf("https://www.pixiv.net/artworks/1", "a", "https://www.pixiv.net/artworks/2")
        for (wait in 0..20) {
            start().run { items.clear(); kept.sync(); urls.forEach { add(it) }; sync() }
            val two = start()
            two.kept.open()
            repeat(wait) { yield() }
            two.items.removeAll { "pixiv" in it.url }           // 看得见的，MainViewModel.clearPixivResults 自己去掉
            two.kept.dropPixiv()
            repeat(99) { yield() }
            assertEquals("$wait", listOf("a"), two.urls)
            two.items.clear()
            two.sync()
        }
    }

    /** 暂停解析：排着队的先停着，正在解析的做完；「再查一次」还没轮到的，原来的结果还在 */
    @Test fun pausing() {
        fun item(work: VideoItem.() -> Unit) = VideoItem(1, "a", 1).apply { generation = 3; note = "排队中"; work() }
        val queued = item { }
        val running = item { begun = true }
        val again = item { keepOld = true }
        val done = item { state = "ok" }
        val list = item { sheet = EpisodeSheet("主页", "甲", -1, emptyList()); keepOld = true }
        listOf(queued, running, again, done, list).forEach { it.pause() }
        assertEquals(listOf("paused", "parsing", "ok", "ok", "list"), listOf(queued, running, again, done, list).map { it.state })
        assertEquals(listOf(4, 3, 4, 3), listOf(queued, running, again, done).map { it.generation })
        assertEquals(listOf("", "排队中"), listOf(queued.note, running.note))
        assertFalse(again.keepOld)
    }

    /** 主页、收藏夹又读了一次没读成：存着的、重开以后摆出来的还是读到过的那一份 */
    @Test fun listsReadAgain() = lives { shelf, start ->
        val one = start()
        val card = one.add("https://a/user", "list")
        card.sheet = EpisodeSheet("主页", "甲", -1, listOf(Episode(0, "a", "作品", 0.0)))
        one.sync()
        shelf.said()
        card.keepForNow()
        assertTrue(card.keepOld)
        for (state in listOf("parsing", "error", "list")) {
            card.state = state
            one.sync()
            assertEquals(emptyList<String>(), shelf.said())
        }
        val two = start()
        two.add("https://a/user", "error")                         // 重开以后先粘贴了同一个链接，这次没读成
        two.open()
        assertEquals(listOf("list" to 1), two.items.map { it.state to it.sheet?.episodes?.size })
        val video = VideoItem(1, "a", 1).apply { state = "ok"; keepForNow() }
        assertFalse(video.keepOld)
        video.unseen = "timeout"
        video.keepForNow()
        assertTrue(video.keepOld)
    }

    @Test fun nothingToWaitForWhenPythonIsMissing() = runBlocking {
        val life = Life(Shelf(), this)
        var done = false
        life.kept.open { done = true }
        yield()
        assertFalse(done)
        life.kept.load(false)
        repeat(9) { yield() }
        assertTrue(done)
    }
}
