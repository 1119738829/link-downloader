package com.videodl.app

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class FavoritesTest {
    private val url = "https://example.org/watch/1"
    private val other = "https://example.org/watch/2"

    @Test fun keepsOnlyTheOriginalPageAndPublicResults() {
        val v = VideoItem(1, url, 1)
        assertNull(v.favoriteLink())
        v.state = "ok"
        v.pageUrl = "https://cdn.example.org/temp"
        v.title = "结果"
        assertEquals(url, v.favoriteLink()?.url)
        v.privatePick = "temporary"
        assertNull(v.favoriteLink())
        v.privatePick = ""
        v.state = "list"
        assertEquals("结果", v.favoriteLink()?.title)
        v.sheet = EpisodeSheet("作品", "列表", 0, emptyList(), source = "pixiv:1:private")
        assertNull(v.favoriteLink())
        val sources = listOf(EpisodeSource("fav:5", "收藏", 2, true), EpisodeSource("watchlater", "稍后再看", 1, true),
            EpisodeSource("up:6", "投稿视频", 3))
        for (source in sources) {
            v.sheet = EpisodeSheet("UP 主", "列表", 0, emptyList(), sources = sources, source = source.key)
            assertEquals(!source.secret, v.favoriteLink() != null)
        }
        for (bad in listOf("file:///local", "content://docs/test", "https://user@demo.org/", "tg://saved",
            "https://www.pixiv.net/users/10/bookmarks/artworks?rest=hide", "$url\n$other")) {
            assertNull(bad, VideoItem(2, bad, 1).also { it.state = "ok" }.favoriteLink())
        }
    }

    @Test fun cloudUsesTheShareWithoutInsertingPasswordAndTelegramRequiresAPublicPeer() {
        fun share(at: String) = PanShare(1, JSONObject().put("url", at).put("provider", "baidu"), 0).apply {
            state = "list"
            pwd = "example"
        }
        assertEquals(url, share(url).favoriteLink()?.url)
        assertNull(share("file:///download.torrent").favoriteLink())
        val magnet = "magnet:?xt=urn:btih:" + "a".repeat(40)
        assertEquals(magnet, share(magnet).favoriteLink()?.url)
        val tg = TgShare(2, JSONObject().put("url", "https://t.me/demo/1").put("post", 1), 1)
        tg.state = "list"
        for (kind in listOf("bot", "saved", "private", "unknown")) {
            tg.res = JSONObject().put("kind", kind).put("username", "demo")
            assertNull(tg.favoriteLink())
        }
        tg.res = JSONObject().put("kind", "channel")
        assertNull(tg.favoriteLink())
        tg.res = JSONObject().put("kind", "channel").put("username", "demo").put("url", "https://t.me/demo")
        assertEquals("https://t.me/demo/1", tg.favoriteLink()?.url)
    }

    @Test fun privateUrlsAndMalformedAuthoritiesNeverReachTheFavoritesStore() {
        fun video(at: String) = VideoItem(1, at, 1).apply { state = "list" }
        for (bad in listOf("https://user:pw@demo.org/", "http://a%40b.com/", "https://:443/a",
            "https://demo.org:65536/a", "https://demo.org\\@host/a", "https://demo.org:a/path",
            "https://www.pixiv.net:443/users/10/bookmarks/novels?%72est=h%69de",
            "https://www.bilibili.com/list/watchlater", "https://bilibili.com/watchlater/#/list",
            "https://t.me/c/12345/1", "https://t.me/+invite", "https://www.telegram.me/joinchat/test",
            "tg://resolve?domain=demo", "magnet:?xt=urn:btih:" + "a".repeat(40)))
            assertNull(bad, video(bad).favoriteLink())
        for (ok in listOf("https://www.pixiv.net/users/10/bookmarks/artworks?rest=show",
            "https://example.org/watch?next=user@example.org", "https://example.org:8080/视频"))
            assertEquals(ok, video(ok).favoriteLink()?.url)
        for (at in listOf("https://www.bilibili.com/list/ml123", "https://space.bilibili.com/3/favlist?fid=123")) {
            val card = video(at)
            card.sheet = EpisodeSheet("UP 主", "列表", 0, emptyList(),
                sources = listOf(EpisodeSource("fav:123", "收藏", 2, true)), source = "up:3")
            assertNull(card.favoriteLink())
        }
    }

    @Test fun telegramNeedsAPublicSourceAndKeepsTheMessageNumber() {
        fun channel(at: String, user: String = "Demo") = TgShare(1, JSONObject().put("url", at), 1).apply {
            state = "list"
            res = JSONObject().put("kind", "group").put("username", user)
        }
        val post = "https://t.me/Demo/4"
        for (ok in listOf("https://t.me/s/demo/4?single", "tg://resolve?domain=Demo&post=4",
            "https://telegram.dog/demo/3/4", post)) {
            val result = channel(ok).favoriteLink()
            assertEquals(ok, post, result?.url)
            assertEquals(post, result?.title)
        }
        for (bad in listOf("https://t.me/+invite", "https://www.telegram.me/s/joinchat/test",
            "https://t.me/c/1/4", "https://t.me/%2Binvite", "https://user:pwd@t.me/demo", "https://t.me/demo?start=x",
            "https://demo.org/demo", "tg://privatepost?channel=1&post=4", "tg://join?invite=x", "tg://saved",
            "tg://resolve?subdomain=demo", "tg://resolve?domain=demo&start=x", "tg://user@resolve?domain=demo",
            "tg://t.me/demo", "tg://resolve?domain=demo&domain=other", "tg://resolve?domain=demo&post=nan",
            "https://t.me/demo?startgroup=private", "tg://resolve?domain=demo&invite=private"))
            assertNull(bad, channel(bad).favoriteLink())
        for (bad in listOf("a/b", "id@demo", "+invite", "joinchat", "login"))
            assertNull(bad, channel(post, bad).favoriteLink())
        assertNull(channel(post).apply { link.put("invite", "private") }.favoriteLink())
    }

    @Test fun magnetStoresOnlyRealInfoHashesAndDisplayName() {
        fun magnet(at: String) = PanShare(1, JSONObject().put("provider", "torrent").put("url", at), 0)
            .apply { state = "list" }.favoriteLink()
        val v1 = "xt=urn:btih:" + "f".repeat(40)
        val v2 = "xt=urn:btmh:1220" + "9".repeat(64)
        val clean = "magnet:?$v1&$v2&dn=hello%20world"
        val result = magnet("$clean&tr=https%3A%2F%2Ftracker.invalid%2Fsecret&xs=private#token")
        assertEquals(clean, result?.url)
        assertEquals(clean, result?.title)
        assertEquals("magnet:?$v2", magnet("magnet:?dn=%0a&$v2&dn=+&tr=https://user:pwd@tracker.invalid/")?.url)
        assertEquals("magnet:?$v1", magnet("magnet:?" + v1.replace(":", "%3A"))?.url)
        for (bad in listOf("magnet:?not$v1", "magnet:?dn=?$v1", "magnet:?foo=x#$v1",
            "magnet:?xt=urn:btih:test", "magnet:?xt=urn:fake:123", "magnet://host?$v2"))
            assertNull(bad, magnet(bad))
    }

    private fun data() = JSONObject("""{
        "folders":[{"id":5,"name":"画图"}],
        "items":[{"url":"$url","title":"猫","platform":"B站","uploader":"Alice","folder":5,"at":100.9,"cached":true},
                 {"url":"$other","title":"画集","platform":"Pixiv","uploader":"Bob","folder":0,"at":55,"cached":false}],
        "bytes":4294967296
    }""")

    @Test fun searchesTheCurrentCategoryAndDistinguishesCacheFromLink() {
        val book = FavoriteBook(data())
        assertEquals(listOf(url, other), book.filtered(-1, " ").map { it.url })
        assertEquals(listOf(other, url), book.filtered(-1, "", FavoriteOrder.OLDEST).map { it.url })
        assertEquals(listOf(url, other), book.filtered(-1, "", FavoriteOrder.PLATFORM).map { it.url })
        assertEquals(listOf("猫", "画集"), book.filtered(-1, "", FavoriteOrder.TITLE).map { it.title })
        for (q in listOf(" 猫 ", "画图", "ALIce", "B站", "watch/1")) {
            assertEquals(url, book.filtered(-1, q).single().url)
            assertTrue(book.filtered(0, q).isEmpty())
        }
        assertFalse(book.filtered(0, "Pixiv").single().cached)
        assertEquals(1, book.filtered(5, "").size)
        assertEquals(4294967296L, book.bytes)
        assertEquals(1, book.counts[0])
        assertEquals(1, book.counts[5])
        assertTrue(book.items.first().cached)
    }

    @Test fun namesAreValidatedBeforeWriting() {
        val book = FavoriteBook(data())
        for (bad in listOf("  ", " 全部", "未分类", " 画图 ", "a".repeat(41)))
            assertNotNull(bad, book.nameError(bad))
        assertNull(book.nameError("画图", current = 5))
        assertNull(book.nameError("🌈".repeat(40)))
        assertNull(book.nameError("字".repeat(200), title = true))
        assertNotNull(book.nameError("字".repeat(201), title = true))
    }

    @Test fun watchesVisibleCardsTogetherAndRemovesTheActualSavedLink() = runBlocking {
        val alias = "$url?query=1"
        val actions = mutableListOf<JSONObject>()
        val messages = mutableListOf<String>()
        var saved = true
        var fail = false
        val model = FavoriteModel(this, { messages += it }, Dispatchers.Unconfined, 0) { raw ->
            val req = JSONObject(raw)
            actions += req
            val response = data()
            if (fail) return@FavoriteModel JSONObject().put("error", "保存失败").toString()
            when (req.getString("op")) {
                "remove" -> saved = false
                "add" -> saved = true
                "check" -> response.remove("items")
            }
            if (!saved) response.put("items", JSONArray())
            response.put("checked", if (saved) JSONObject().put(url, url).put(alias, url) else JSONObject()).toString()
        }
        model.watch(url)
        model.watch(alias)
        model.watch(alias)
        model.unwatch(alias)
        repeat(5) { yield() }
        assertEquals("check", actions.single().getString("op"))
        assertEquals(2, actions.single().getJSONArray("check").length())
        assertTrue(model.marked(alias))
        val entry = FavoriteLink(alias, "名字", "B站", "Alice")
        model.toggle(entry)
        repeat(5) { yield() }
        assertEquals("remove", actions.last().getString("op"))
        assertEquals(url, actions.last().getString("url"))
        assertFalse(model.marked(alias))
        assertFalse(model.marked(url))
        model.toggle(entry)
        repeat(5) { yield() }
        assertEquals("add", actions.last().getString("op"))
        assertEquals(alias, actions.last().getString("url"))
        assertEquals("名字", actions.last().getString("title"))
        assertTrue(model.marked(alias))
        fail = true
        model.toggle(entry)
        repeat(5) { yield() }
        assertTrue(model.marked(alias))
        assertFalse(model.writing)
        assertEquals("保存失败", messages.last())
        model.unwatch(alias)
        model.unwatch(url)
    }

    @Test fun editsCarryOnlyTheRequestedTargetsAndARejectedEditKeepsTheList() = runBlocking {
        val requests = mutableListOf<JSONObject>()
        var fail = false
        var closed = 0
        val picked = setOf(url, other)
        val done = { closed += 1 }
        val model = FavoriteModel(this, {}, Dispatchers.Unconfined) { raw ->
            requests += JSONObject(raw)
            if (fail) JSONObject().put("error", "分类已存在").toString() else data().toString()
        }
        suspend fun last(expected: String): JSONObject {
            repeat(5) { yield() }
            assertEquals(expected, requests.last().getString("op"))
            return requests.last()
        }
        model.refresh()
        last("list")
        model.create("  新分类  ", picked, done)
        val create = last("create")
        assertEquals("新分类", create.getString("name"))
        assertEquals(2, create.getJSONArray("urls").length())
        model.move(picked, 0, done)
        assertEquals(0, last("move").getInt("folder"))
        model.rename(5, "名称", done)
        assertEquals(5, last("rename").getInt("folder"))
        model.retitle(other, "标题", done)
        assertEquals(other, last("retitle").getString("url"))
        model.delete(5, done)
        assertFalse(last("delete").has("urls"))
        model.clear(done)
        assertEquals(1, last("clear").length())
        model.remove(setOf(other), done)
        assertEquals(other, last("remove").getJSONArray("urls").getString(0))
        val old = model.book
        fail = true
        model.create("名称", emptySet(), done)
        last("create")
        assertEquals(7, closed)
        assertEquals("分类已存在", model.editError)
        model.dismissError()
        assertNull(model.editError)
        assertSame(old, model.book)
    }
}
