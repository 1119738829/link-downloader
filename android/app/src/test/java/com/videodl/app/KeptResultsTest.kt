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
        var full = false                            // 盘满了，什么都写不进去
        private fun refs(ids: List<String>) = ids.mapNotNull { sid ->
            cards[sid]?.getJSONObject("head")?.let { KeptRef(sid, it.getString("url"), it.getString("state") in setOf("ok", "list")) }
        }
        override fun ids() = refs(place.first) to refs(place.second)
        override fun order(ids: List<String>, rest: List<String>): Boolean {
            if (full) return false
            place = ids to rest
            cards.keys.retainAll((ids + rest).toSet())
            log += "排好 ${ids.size} ${rest.size}"
            return true
        }
        override fun keep(sid: String, head: String, whole: Boolean, key: String, sheet: String): Boolean {
            if (full) return false
            val h = JSONObject(head)
            log += (if (whole) "整份 " else "选择 ") + h.getString("url")
            val result = when {
                !whole -> cards[sid]?.optJSONObject("result")
                sheet.isNotEmpty() -> JSONObject().put("playlist", JSONObject(sheet))
                h.getString("state") == "ok" -> parsed(key)
                else -> null
            }
            cards[sid] = JSONObject().put("head", h).apply { result?.let { put("result", it) } }
            return true
        }
        fun head(item: VideoItem) = cards.getValue(item.sid).getJSONObject("head")
        override fun open(sid: String): JSONObject? = cards[sid]?.let { JSONObject(it.toString()) }
        override fun dropPixiv() = cards.filterValues { "pixiv" in it.getJSONObject("head").getString("url") }.keys.toSet().also { cards.keys.removeAll(it) }
        override fun leave() { log += "离开" }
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
        val repicks = Repicks(items)
        val kept = KeptResults(items, scope, { ++ids }, { item, r -> item.fill(r, emptySet(), { true }) { 0 }; repicks.follow(item) }, { items.remove(it) }, { said += it },
            Later(scope), shelf, wait = 1)

        fun add(url: String, state: String = "ok", key: String = "k:$url") = VideoItem(++ids, url, 1).also {
            if (state == "ok") it.fill(parsed(key), emptySet(), { true }) { 0 }
            it.state = state
            items.add(0, it)
        }
        suspend fun sync() { kept.sync(); repeat(9) { yield() } }
        suspend fun open(older: Boolean = true) { kept.open(older); repeat(99) { yield() } }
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

    @Test fun sameFailureOrPauseInAnotherListKeepsTheNewNumber() = lives { _, start ->
        for (status in listOf("error", "paused")) {
            val one = start()
            val card = one.add("clip-$status", status)
            val episode = Episode(6, card.url, "标题", 0.0, playlet = "旧剧", episode = "第07集")
            card.setOrigin(true, episode, "", null)
            one.sync()
            card.setOrigin(true, episode.copy(index = 12, playlet = "", episode = "第13集"), "", null)
            one.sync()
            val two = start()
            two.open()
            val saved = two.items.first { it.url == card.url }
            assertEquals("第13集", saved.episode)
            assertEquals("", saved.playlet)
            assertTrue(saved.fromCollection)
            saved.setOrigin(false, null, "", null)
            two.sync()
            val three = start()
            three.open()
            val pasted = three.items.first { it.url == card.url }
            assertFalse(pasted.fromCollection)
            assertEquals("", pasted.episode)
            assertEquals("", pasted.playlet)
        }
    }

    @Test fun cardsComeBackAsTheyWere() = lives { shelf, start ->
        val one = start()
        one.add("wait", "parsing").autoRes = 0
        one.add("paused", "paused").apply { playlet = "短剧"; episode = "第08集"; fromCollection = true }
        one.add("bad", "error").apply {
            error = "要登录"; errorBody = "怎么办"; act = "login"; loginSite = "a.com"; help = "哪一条"; latestError = "换成这句"; outdated = true; dead = true; autoRes = 720
        }
        one.add("list", "parsing").apply {
            fillList(JSONObject("""{"kind": "播放列表", "title": "列表", "label": "播放列表", "summary": "2 个", "platform": "YouTube", "uploader": "甲", "episodes": 3,
                "entries": [{"url": "https://a/1", "title": "一", "duration": 61.5, "no": 1, "p": 2, "group": "上"},
                            {"url": "https://a/2", "title": "二", "invalid": true, "image": true, "date": "2026-01-02", "thumbnail": "t", "playlet": {"id": "2"}},
                            {"url": "https://a/3", "title": "三", "no": 6, "paid": true}]}"""))
            state = "list"
        }
        one.add("ok").apply { choose(1); pick = setOf(2); fromCollection = true; episode = "第07集 P02" }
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
        assertEquals("第07集 P02", two.items[1].episode)
        assertEquals("第08集", two.items[4].episode)
        assertEquals(one.items.map { it.sid }, two.items.map { it.sid })
        assertEquals(listOf(true, false), two.items.take(2).map { it.held })
        assertEquals(listOf(0, null, null, 720, null, 0), two.items.map { it.autoRes })
        assertEquals(listOf("排好 6 0"), shelf.said())              // 只是摆出来，不用再存一遍
        assertEquals(listOf("已恢复 6 个解析结果"), two.said)       // 有没解析完的，别说是六条缓存
    }

    @Test fun playletNumberWinsOverAnotherListsPosition() {
        val item = VideoItem(1, "a", 1).apply { fromCollection = true; episode = "第02集" }
        val r = parsed("a").put("title", "第007集 旅行").put("episode", "第007集")
        item.fill(r, emptySet(), { true }) { 0 }
        assertEquals("第007集", item.episode)
        item.playlet = "选集已核对"
        item.episode = "第0007集"
        item.fill(r, emptySet(), { true }) { 0 }
        assertEquals("第0007集", item.episode)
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

    /** 上次、上上次都有同一个链接：只摆上次的。同一次里的都要（一条推文里有好几个视频） */
    @Test fun sameLinkInTwoLives() = lives { shelf, start ->
        start().run { add("a", key = "旧的"); add("only"); sync() }
        val two = start()
        two.add("a", key = "新的"); two.add("a", key = "新的二")
        two.sync()
        assertEquals("底部只会接上 only", 1, two.kept.count)
        assertEquals(2 to 2, shelf.place.let { (a, b) -> a.size to b.size })
        val three = start()
        assertEquals("首页不重复算旧的 a，保留新 a 的两张", 3, three.kept.count)
        three.open()
        assertEquals(listOf("a", "a", "only"), three.urls)
        assertEquals(two.items.map { it.sid }, three.items.take(2).map { it.sid })
        three.sync()
        assertEquals(3, shelf.cards.size)
    }

    @Test fun sameTwoLinksDoNotBecomeFour() = lives { _, start ->
        repeat(2) { start().run { add("douyin"); add("pixiv"); sync() } }
        val next = start()
        assertEquals(2, next.kept.count)
        next.open()
        assertEquals(listOf("pixiv", "douyin"), next.urls)
        assertEquals(listOf("已从缓存恢复 2 条"), next.said)
        assertEquals(0, next.kept.count)
    }

    /** 重开以后先粘贴了同一个链接，它还在解析就点了「回到上次的」：上次的先垫在下面，这次没成还能用，也不多一张 */
    @Test fun oldOneUnderneath() = lives { shelf, start ->
        val one = start()
        val old = one.add("a")
        old.choose(1)
        one.add("list", "list").sheet = EpisodeSheet("主页", "甲", -1, listOf(Episode(0, "e", "作品", 0.0)))
        one.add("bad", "error")
        one.sync()
        val two = start()
        val now = listOf("a", "list", "bad").map { two.add(it, "parsing") }
        two.sync()
        two.open()
        assertEquals(listOf("bad", "list", "a"), two.urls)
        assertEquals(List(3) { "parsing" }, two.items.map { it.state })
        assertEquals(listOf(true, true, false), now.map { it.keepOld })
        assertEquals(old.sid, now[0].sid)
        assertEquals(listOf("标题", 1), listOf(now[0].title, now[0].selected))
        assertEquals(1, now[1].sheet?.episodes?.size)
        two.sync()
        assertEquals("ok", shelf.head(now[0]).getString("state"))           // 存着的还是解析好的那一份
        two.items.forEach { it.pause() }
        assertEquals(listOf("paused", "list", "ok"), two.items.map { it.state })
        two.sync()
        assertEquals(3, start().kept.count)
        assertEquals(emptyList<String>(), two.said)
    }

    /** 上次自己挑了 720p。重开以后先换了默认清晰度、「仅音频」，再摆出来：照新换的选，和已经摆着的一样。存着的也跟着改，再重开不会又回来。
     *  这次又从选集里指定了清晰度、还在解析的，照这次指定的 */
    @Test fun newDefaultsFirst() = lives { shelf, start ->
        val one = start()
        one.add("a").choose(1)
        one.sync()
        val same = start()
        same.open()
        assertEquals(listOf("c720" to 1), same.items.map { it.picked to it.selected })
        val asked = start()
        asked.add("a", "parsing").autoRes = 0
        asked.open()
        assertEquals(listOf(Triple("", 0, 0 as Int?)), asked.items.map { Triple(it.picked, it.selected, it.autoRes) })
        val two = start()
        two.repicks.resolution(1080)
        two.open()
        assertEquals(listOf("" to 0), two.items.map { it.picked to it.selected })
        two.sync()
        assertFalse(shelf.head(two.items.single()).has("picked"))
        val three = start()
        three.open()
        assertEquals(listOf("" to 0), three.items.map { it.picked to it.selected })
    }

    /** 换默认选法时，已经摆着的跟着换；「仅音频」「小说存成哪一种」也一样。正在重新解析的也算，不然解析完又变回去 */
    @Test fun repicks() {
        fun item(vararg kinds: Pair<String, Int>) = VideoItem(1, "a", 1).apply {
            options = kinds.map { (kind, res) -> QualityOpt("$kind$res", "$kind$res", kind, 0, res, 1, choice = "$kind$res") }
            state = "ok"
        }
        val video = item("video" to 1080, "video" to 720, "audio" to 0).apply { choose(1) }
        val again = item("video" to 1080, "video" to 720, "audio" to 0).apply { choose(0); state = "parsing" }
        val pictures = item("gallery" to 0, "gallery" to 1).apply { choose(1) }
        val book = item("text" to 0, "text" to 1).apply { choose(1) }
        val all = listOf(video, again, pictures, book)
        val repicks = Repicks(all + VideoItem(2, "b", 1))       // 还没解析好的，没有可选的
        fun now() = all.map { it.selected to it.picked.isNotEmpty() }
        assertEquals(listOf(1 to true, 0 to true, 1 to true, 1 to true), now())
        repicks.resolution(720)
        assertEquals(listOf(1 to false, 1 to false, 1 to true, 1 to true), now())
        repicks.audioOnly(true, 720)
        assertEquals(listOf(2 to false, 2 to false, 1 to true, 1 to true), now())
        repicks.resolution(1080)            // 选着声音的不动
        assertEquals(listOf(2 to false, 2 to false, 1 to true, 1 to true), now())
        repicks.audioOnly(false, 1080)
        assertEquals(listOf(0 to false, 0 to false, 1 to true, 1 to true), now())
        repicks.novels(false)
        assertEquals(listOf(0 to false, 0 to false, 1 to true, 0 to false), now())
        val old = item("video" to 1080, "video" to 720, "audio" to 0).apply { choose(2) }
        repicks.follow(old)                 // 上次挑的是声音，这次把「仅音频」关掉了
        assertEquals(0 to "", old.selected to old.picked)
    }

    /** 这次读过的列表又重新解析、没读成：卡片上还能「用原来的列表」，那是这次读到的，不能换成上次的 */
    @Test fun newerListStays() = lives { _, start ->
        fun sheet(title: String) = EpisodeSheet("主页", "甲", -1, listOf(Episode(0, "e", title, 0.0)))
        start().run { add("list", "list").sheet = sheet("旧的"); sync() }
        val two = start()
        val now = two.add("list", "error").apply { sheet = sheet("新的") }
        two.open()
        assertSame(now, two.items.single())
        assertEquals("新的", now.sheet!!.episodes.single().title)
    }

    /** 软件在后台被系统关掉过，回来时只摆当时摆着的。没点开过的上一次的，还等着用户自己点 */
    @Test fun onlyWhatWasOnScreen() = lives { shelf, start ->
        start().run { add("a"); sync() }
        start().run { add("b"); sync() }
        val back = start()
        back.open(older = false)
        assertEquals(listOf("b"), back.urls)
        assertEquals(1, back.kept.count)
        assertEquals(1 to 1, shelf.place.let { (x, y) -> x.size to y.size })
        back.open()
        assertEquals(listOf("b", "a"), back.urls)
        back.sync()
        shelf.place = emptyList<String>() to shelf.place.first       // 上一次什么都没解析，也没点「回到上次的」
        val none = start()
        none.open(older = false)
        assertEquals(listOf(0, 2, 0), listOf(none.items.size, none.kept.count, none.said.size))
    }

    /** 正在重新解析时点了「全部取消」：存着的还是原来那一份结果，自动下载要跟着取消，不然下次打开、一查到就自己下起来 */
    @Test fun cancelledWhileLookingAgain() = lives { shelf, start ->
        val one = start()
        val card = one.add("a").apply { unseen = "timeout"; autoRes = 0; held = true }
        one.sync()
        assertEquals(0, shelf.head(card).getInt("auto"))
        card.keepForNow()
        card.state = "parsing"
        one.sync()
        card.autoRes = null
        card.held = false
        shelf.said()
        one.sync()
        assertEquals(listOf("选择 a"), shelf.said())
        assertFalse(shelf.head(card).has("auto"))
        assertEquals("ok", shelf.head(card).getString("state"))
        one.sync()
        assertEquals(emptyList<String>(), shelf.said())
        val two = start()
        two.open()
        assertEquals(listOf("ok" to null), two.items.map { it.state to it.autoRes })
    }

    /** 盘满了、正被占着，没写进去的：过一会儿补上。移除了的也要跟着去掉，不能下次又回来 */
    @Test fun writtenLater() = lives { shelf, start ->
        val one = start()
        val a = one.add("a")
        val b = one.add("b")
        one.sync()
        shelf.full = true
        one.items.remove(b)
        one.add("c")
        a.choose(1)
        one.sync()
        assertEquals(setOf(a.sid, b.sid), shelf.cards.keys)
        shelf.full = false
        kotlinx.coroutines.delay(50)
        repeat(20) { yield() }
        assertEquals(listOf("c", "a"), shelf.place.first.map { shelf.cards.getValue(it).getJSONObject("head").getString("url") })
        assertEquals(2, shelf.cards.size)
        assertEquals("c720", shelf.head(a).getString("picked"))
        shelf.said()
        kotlinx.coroutines.delay(20)
        one.sync()
        assertEquals("写好了就不再写", emptyList<String>(), shelf.said())
    }

    /** 选集里指定的清晰度：自动下载用掉以后，重开还是它，不然「全部下载」又按默认的再下一份 */
    @Test fun chosenInTheList() = lives { _, start ->
        val one = start()
        val card = one.add("a").apply { autoRes = 720; selected = 1; useAuto() }
        assertEquals(listOf(null, "c720"), listOf(card.autoRes, card.picked))
        one.add("b")
        one.sync()
        val two = start()
        two.open()
        assertEquals(listOf(0, 1), two.items.map { it.selected })
    }

    /** 换来源以前已经翻出来的几页也留着，重开以后切回去不用重新读 */
    @Test fun otherSourcesPages() = lives { shelf, start ->
        val one = start()
        val sources = listOf("up:1", "opus:1").map { EpisodeSource(it, it, 9) }
        val sheet = EpisodeSheet("主页", "甲", -1, List(3) { Episode(it, "v$it", "视频 $it", 60.0) }, sources = sources, source = "up:1")
        sheet.posts = JSONObject("""{"next": 2, "total": 9}""")
        one.add("https://a/user", "list").sheet = sheet
        one.sync()
        sheet.selectSource("opus:1", listOf(Episode(0, "p0", "图文", 0.0, image = true)), JSONObject("""{"next": 0}"""))
        one.sync()
        val two = start()
        two.open()
        val back = two.items.single().sheet!!
        assertEquals(listOf("p0"), back.episodes.map { it.url })
        assertTrue(back.restorePosts("up:1"))
        assertEquals(listOf("v0", "v1", "v2") to 2, back.episodes.map { it.url } to back.posts?.optInt("next"))
        assertTrue(shelf.cards.size == 1)
    }

    /** 用的是以前留着的结果：是什么时候解析的，重开以后还写得出来。隔得太久、只剩链接的（bridge_results.kept_ids）写着原来的标题，看着只有自己看得到的收藏夹的不写 */
    @Test fun whenItWasParsed() = lives { shelf, start ->
        val one = start()
        val sources = listOf(EpisodeSource("up:1", "投稿", 9), EpisodeSource("fav:1", "不给人看", 3, secret = true))
        for (source in sources.reversed()) one.add("https://a/${source.key}", "list").apply {
            title = "甲"
            sheet = EpisodeSheet("UP 主", "甲", -1, emptyList(), sources = sources, source = source.key)
        }
        one.add("bad", "error")
        one.add("b")
        one.add("a").cached = 1000.5
        one.sync()
        assertEquals(listOf("标题", "标题", "", "甲", ""), one.items.map { shelf.head(it).optString("title") })
        val two = start()
        two.open()
        assertEquals(listOf(1000.5, 0.0), two.items.take(2).map { it.cached })
        two.items[0].fill(parsed("刚读的"), emptySet(), { true }) { 0 }
        two.sync()
        assertFalse(shelf.head(two.items[0]).has("cached"))
        for (card in shelf.cards.values) card.apply { remove("result") }.getJSONObject("head").put("state", "wait")
        val three = start()
        three.open()
        assertEquals(List(5) { "paused" }, three.items.map { it.state })
        assertEquals(listOf("标题", "标题", "bad", "甲", "https://a/fav:1"), three.items.map { it.title })
    }

    /** 切到后台：记下刚刚还在用。还没准备好的、解析组件没起来的不记，不然上次的永远不过期；界面换了新的，旧的不再管 */
    @Test fun leaving() = runBlocking {
        val shelf = Shelf()
        suspend fun said(life: Life) = life.kept.leave().let { repeat(9) { yield() } }.let { shelf.said() }
        val one = Life(shelf, this)
        assertEquals(emptyList<String>(), said(one))
        one.kept.load(false)
        assertEquals(emptyList<String>(), said(one))
        val two = Life(shelf, this).also { it.kept.load(true) }
        assertEquals(listOf("离开"), said(two))
        assertEquals(emptyList<String>(), said(one))
    }

    /** 主页还有别的来源可以看，所以算读成了，可是投稿被限流、一个也没给：别拿空的盖掉原来读到的 */
    @Test fun emptyBecauseBlocked() {
        val old = EpisodeSheet("主页", "甲", -1, listOf(Episode(0, "a", "作品", 0.0)))
        fun got(n: Int, next: Int) = JSONObject().put("playlist", JSONObject().put("entries", JSONArray(List(n) { JSONObject() }))
            .put("posts", JSONObject().put("next", next).put("note", "被限流了")))
        assertEquals(listOf("这次没有读到作品", "被限流了"), old.orBlocked(got(0, 1)).let { listOf(it.optString("error"), it.optString("body")) })
        val busy = got(0, 1).apply { getJSONObject("playlist").getJSONObject("posts").put("stop", 1) }
        assertEquals("网站嫌太频繁：连着两个，后面的先停着", listOf(0, 1), listOf(got(0, 1), busy).map { old.orBlocked(it).optInt("stop") })
        for (r in listOf(got(3, 1), got(0, 0), JSONObject("""{"error": "没有网络"}"""), JSONObject("""{"playlist": {"entries": []}}"""))) assertSame(r, old.orBlocked(r))
        val nothing = got(0, 1)
        assertSame("原来也没有", nothing, EpisodeSheet("主页", "甲", -1, emptyList()).orBlocked(nothing))
    }

    /** 登录 B站 后全部重新解析：解析好的也先留着，停下来、没查成都还有得用 */
    @Test fun keepsGoodOnesToo() {
        val card = VideoItem(1, "a", 1).apply { state = "ok" }
        card.keepForNow(all = true)
        assertTrue(card.keepOld)
        card.state = "parsing"
        card.pause()
        assertEquals("ok", card.state)
        VideoItem(1, "a", 1).apply { state = "error"; keepForNow(all = true); assertFalse(keepOld) }
        VideoItem(1, "a", 1).apply { state = "ok"; keepForNow(); assertFalse(keepOld) }
    }

    /** 等着查更高清晰度的那张，重新查的时候两边都数进去，「全部取消」说成两个 */
    @Test fun countedOnce() {
        val card = VideoItem(1, "a", 1).apply { state = "ok"; autoRes = 0; held = true }
        assertEquals(listOf(false, true), listOf(card.toDownload, card.onHold))
        card.state = "parsing"
        assertEquals(listOf(true, false), listOf(card.toDownload, card.onHold))
        card.state = "error"
        assertEquals(listOf(false, false), listOf(card.toDownload, card.onHold))
    }

    /** 「再查一次」时才要人机验证的，记下是哪个网页，重开还给「去验证」 */
    @Test fun gateIsKept() = lives { _, start ->
        val one = start()
        one.add("a", "error").apply { act = "verify"; loginSite = "douyin.com"; gate = "https://www.douyin.com/video/1" }
        one.sync()
        val two = start()
        two.open()
        assertEquals("https://www.douyin.com/video/1", two.items.single().gate)
        assertEquals("page1", gateOf(JSONObject("""{"error": "e", "act": "verify", "page": "page1"}""")))
        assertEquals("page2", gateOf(JSONObject("""{"unseen": "verify", "gate": "page2"}""")))
        for (other in listOf("""{"error": "e", "act": "login", "page": ""}""", """{"unseen": "timeout", "gate": ""}""", "{}")) assertEquals("", gateOf(JSONObject(other)))
        // 「再查一次」还是没查到，为什么照这一次说的：做完了验证、这次只是一时没拿到的，不再叫人去验证。断网这些没说到清晰度的，照原来的
        for ((r, why) in listOf("""{"error": "e", "act": "verify", "page": "page1"}""" to "verify", """{"unseen": "verify", "gate": "page2"}""" to "verify", """{"unseen": "timeout", "gate": ""}""" to "timeout",
            """{"error": "没有网络", "act": "", "page": ""}""" to "", "{}" to "")) assertEquals(why, unseenNow(JSONObject(r)))
    }

    /** 因为人机验证停住的：锁着屏时软件常常被系统收走，重开以后还写着等什么，做完了、点「继续解析」都一起接着来。用户自己暂停的没有原因 */
    @Test fun stopIsKept() = lives { _, start ->
        val one = start()
        one.add("looked").stop = Stop("解析得太频繁", "bilibili.com", false)      // 「再查一次」没轮到的，原来的结果还在：下次打开不用提
        one.add("mine", "paused")
        one.add("often", "paused").stop = Stop("解析得太频繁", "bilibili.com", false)
        one.add("rest", "paused").stop = Stop("抖音要求人机验证", "douyin.com", true, "https://v.douyin.com/a/", "https://a/verify")
        one.add("first", "error").apply { act = "verify"; loginSite = "douyin.com"; gate = "https://a/verify" }
        one.sync()
        val two = start()
        two.open()
        val (first, rest, often, mine, looked) = two.items
        assertEquals("打开的是它自己的，不把别的卡片的链接、网页存在它这里", listOf("抖音要求人机验证", "douyin.com", true, "rest", ""),
            rest.stop?.run { listOf(head, site, gate, url, page) })
        assertEquals("要验证的那一张还在，就打开它碰到的那个网页", "first" to "https://a/verify", two.items.stopped()?.run { url to page })
        assertEquals(listOf("解析得太频繁", "bilibili.com", false), often.stop?.run { listOf(head, site, gate) })
        assertNull(mine.stop)
        assertNull(looked.stop)
        assertEquals(listOf(first, rest), two.items.filter { it.afterVerify("douyin.com") })
        assertEquals(listOf(often), two.items.toGoOn("bilibili.com"))
        assertEquals(listOf(first, rest, often, mine), two.items.toGoOn())
    }

    /** 「再查一次」「重新读列表」还没轮到就停住的，变回原来的结果：重开以后，做完验证还接着查 */
    @Test fun lookingAgainIsKept() = lives { shelf, start ->
        val one = start()
        val items = one.items
        val looked = one.add("looked").apply { unseen = "timeout" }
        val list = one.add("list", "parsing").apply {
            fillList(JSONObject("""{"kind": "主页", "title": "甲", "label": "主页", "summary": "1 个", "entries": [{"url": "https://a/1", "title": "一"}]}"""))
            state = "list"
        }
        one.sync()
        shelf.said()
        val stops = ParseStops(items)
        val first = one.add("first", "parsing")
        listOf(looked, list).forEach { it.keepForNow(); it.state = "parsing" }
        items.forEach { it.site = "douyin.com"; stops.start(it) }
        first.begun = true
        one.sync()
        assertEquals(2, stops.failed(first, 2, Stop("抖音要求人机验证", "douyin.com", true, "first", "https://a/verify")))
        first.apply { state = "error"; act = "verify"; loginSite = "douyin.com"; gate = "https://a/verify" }
        assertEquals(listOf("error", "list", "ok"), items.map { it.state })
        one.sync()
        assertEquals("停住了也要记下来", listOf("选择 first", "选择 list", "选择 looked"), shelf.said().filter { it.startsWith("选择") })
        val two = start()
        two.open()
        assertEquals(two.items, two.items.filter { it.afterVerify("douyin.com") })
        assertEquals("没有先停着的，也要有地方点「去验证」", "first" to "https://a/verify", two.items.stopped()?.run { url to page })
        assertEquals(two.items, two.items.toGoOn())
    }

    /** 刚打开、还在一张张往外摆的时候就点了「继续解析」：等都摆好了再一起接着来 */
    @Test fun waitsUntilAllAreOut() = lives { _, start ->
        start().run { repeat(5) { add("$it", "paused") }; sync() }
        val two = start()
        two.kept.open()
        while (two.items.size < 2) yield()
        val went = ArrayList<Int>()
        two.kept.whenShown { went += two.items.toGoOn().size }
        assertEquals(emptyList<Int>(), went)
        while (went.isEmpty()) yield()
        assertEquals(listOf(5), went)
        two.kept.whenShown { went += 1 }
        assertEquals("平时马上就做", listOf(5, 1), went)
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

    /** 手动暂停解析：在途的也停，旧回调作废，原来的结果还在。网站自己拦住的只停排队的 */
    @Test fun pausing() {
        fun item(work: VideoItem.() -> Unit) = VideoItem(1, "a", 1).apply { generation = 3; note = "排队中"; work() }
        val queued = item { }
        val running = item { begun = true }
        val again = item { keepOld = true; begun = true }
        assertFalse(running.pause(Stop("要人机验证", "bilibili.com", true)))
        assertFalse(item { recalling = true }.pause())
        val done = item { state = "ok" }
        val list = item { sheet = EpisodeSheet("主页", "甲", -1, emptyList()); keepOld = true }
        listOf(queued, running, again, done, list).forEach { it.pause() }
        assertEquals(listOf("paused", "paused", "ok", "ok", "list"), listOf(queued, running, again, done, list).map { it.state })
        assertEquals(listOf(4, 4, 4, 3), listOf(queued, running, again, done).map { it.generation })
        assertEquals(listOf("", ""), listOf(queued.note, running.note))
        assertFalse(again.keepOld)
        again.unseen = "verify"
        assertFalse("手动暂停的，做完验证也不自动发请求", again.afterVerify("douyin.com"))
        val all = listOf(queued, running, again, done, list)
        assertEquals("登录 B站 以后重新解析到一半停下来的：原来的结果还在，点「继续解析」接着查", listOf(queued, running, again, list), all.toGoOn())
        val stops = ParseStops(all)
        all.toGoOn().forEach { it.keepForNow(); it.state = "parsing"; it.begun = false; stops.start(it) }
        assertEquals("这次没成，还用原来的", listOf(false, true, true), listOf(queued, again, list).map { it.keepOld })
        assertEquals("又问出去了，不再算停着", listOf(false, false), listOf(again.again, list.again))
        assertTrue(again.pause(Stop("解析得太频繁", "bilibili.com", false)))
        assertEquals("网站自己停住的，还照原来的规矩", listOf("ok", false), listOf(again.state, again.again))
    }

    /** 重新解析到一半点了「暂停解析」，又划掉后台：重开以后「继续解析」还在 */
    @Test fun pausedLookIsKept() = lives { shelf, start ->
        val one = start()
        one.add("a").apply { keepForNow(all = true); state = "parsing"; pause() }
        one.add("b")
        one.sync()
        assertTrue(shelf.head(one.items[1]).getBoolean("again"))
        val two = start()
        two.open()
        assertEquals(listOf("ok", "ok"), two.items.map { it.state })
        assertEquals(listOf("a"), two.items.toGoOn().map { it.url })
        // 列表接着读，这次没读成就关掉了：摆出来的还是原来读到的，不再说它先停着
        val list = two.add("https://a/user", "list").apply { sheet = EpisodeSheet("主页", "甲", -1, listOf(Episode(0, "a", "作品", 0.0))) }
        list.keepForNow()
        list.state = "parsing"
        list.pause()
        two.sync()
        assertTrue(shelf.head(list).getBoolean("again"))
        list.keepForNow()
        list.again = false          // 和 ParseStops.start 一样
        for ((state, waits) in listOf("parsing" to true, "error" to false)) {
            list.state = state
            two.sync()
            assertEquals(waits, shelf.head(list).getBoolean("again"))
        }
        // 又接着读、又先停着：和第一次停着的时候一模一样，也要再存一次
        list.keepForNow()
        list.state = "parsing"
        two.sync()
        list.pause()
        two.sync()
        assertTrue(shelf.head(list).getBoolean("again"))
        list.keepForNow()
        list.again = false
        list.state = "error"
        two.sync()
        val three = start()
        three.open()
        assertEquals(listOf("list" to false), three.items.filter { it.url == list.url }.map { it.state to it.again })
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
