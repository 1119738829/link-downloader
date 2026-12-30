package com.videodl.app

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject

internal data class KeptRef(val sid: String, val url: String, val ready: Boolean)

/** 存放解析结果的地方。真的在 Python 那边（bridge_results.py → app/result_store.py），单元测试里换成假的 */
internal interface ResultShelf {
    /** (上次摆着的, 上次就没摆出来的)，都是从上到下 */
    fun ids(): Pair<List<KeptRef>, List<KeptRef>>
    /** 只留这些，按这个先后。返回写进去了没有，[keep] 也一样 */
    fun order(ids: List<String>, rest: List<String>): Boolean
    /** 存一张。whole：解析出来的东西也变了，不只是改了选择 */
    fun keep(sid: String, head: String, whole: Boolean, key: String, sheet: String): Boolean
    fun open(sid: String): JSONObject?
    /** 换了 Pixiv 账号：去掉读到的作品，返回去掉了哪几张 */
    fun dropPixiv(): Set<String>
    /** 切到后台了 */
    fun leave()
}

private object PyShelf : ResultShelf {
    private fun names(a: JSONArray) = List(a.length()) { a.getString(it) }
    private fun refs(a: JSONArray) = List(a.length()) { n ->
        a.getJSONArray(n).let { KeptRef(it.getString(0), it.getString(1), it.getBoolean(2)) }
    }
    override fun ids() = PyBridge.keptIds().let { refs(it.getJSONArray(0)) to refs(it.getJSONArray(1)) }
    override fun order(ids: List<String>, rest: List<String>) = PyBridge.keepOrder(JSONArray(ids).toString(), JSONArray(rest).toString())
    override fun keep(sid: String, head: String, whole: Boolean, key: String, sheet: String) = PyBridge.keepResult(sid, head, whole, key, sheet)
    override fun open(sid: String) = PyBridge.keptOpen(sid)
    override fun dropPixiv() = names(PyBridge.keptDropPixiv()).toSet()
    override fun leave() = PyBridge.keptLeave()
}

/**
 * 解析结果留一份在手机上：划掉后台、重启手机以后，在首页点一下还能接着用，不用从头解析（X-199）。
 * 存什么见 app/result_store.py，什么时候存、怎么摆出来和电脑版 kept_results.py 一样。网盘、Telegram 的卡片不留。
 * 除了读写都在 [io] 上一件一件来，别的都在主线程上。
 */
internal class KeptResults(private val items: MutableList<VideoItem>, private val scope: CoroutineScope,
                           private val nextId: () -> Long, private val fill: (VideoItem, JSONObject) -> Unit,
                           private val remove: (VideoItem) -> Unit, private val say: (String) -> Unit,
                           private val io: CoroutineDispatcher = line, private val shelf: ResultShelf = PyShelf,
                           private val wait: Long = 30_000) {       // 没写进去的，隔多久再写
    companion object {
        /** 跟着进程，不跟着界面：界面没了，没写完的接着写 */
        private val line = Dispatchers.IO.limitedParallelism(1)
        private val writer = CoroutineScope(SupervisorJob())
        private var current: KeptResults? = null

        /** 马上要结束进程了（更新内核后重启）：把没写完的写完，最多等 3 秒 */
        fun finish() {
            current?.sync()
            runBlocking { withTimeoutOrNull(3000) { writer.launch(line) {}.join() } }
        }
    }

    /** 一张卡片现在的样子。[small] 常常改（选了哪种清晰度）；[big] 换了，解析出来的东西才要重新存一遍。[head] 存进去的 */
    private class Look(item: VideoItem, val head: JSONObject? = null) {
        var stale = false           // 没写进去，或者解析出来的东西里面变了：整份再存一遍
        var small = with(item) { listOf(state, autoRes, picked, pick, error, listInfo, stop, again, fromCollection, playlet, episode) }
        val big = with(item) { listOf(key, sheet?.episodes, sheet?.source, sheet?.posts) }
        val at = System.nanoTime()
        fun sameBig(o: Look) = big.indices.all { big[it] === o.big[it] }
    }

    /** 还没摆出来的：上次摆着的、上次就没摆出来的 */
    private var last by mutableStateOf(listOf<String>())
    private var older by mutableStateOf(listOf<String>())
    private var refs = emptyMap<String, KeptRef>()
    /** 按摆卡片时的规则计数。正在摆的时候是 0。移走眼前的卡片后，上次的仍能找回来。 */
    val count: Int get() {
        if (opening || last.isEmpty() && older.isEmpty()) return 0
        val before = items.associateBy { it.url }
        fun available(ref: KeptRef) = before[ref.url]?.let { it.canRestore(ref.ready) } ?: true
        return last.count { available(refs.getValue(it)) } + older.count { available(refs.getValue(it)) }
    }

    private fun VideoItem.canRestore(ready: Boolean) = ready && !keepOld && sheet == null &&
        (state == "error" || state == "paused" || state == "parsing")

    private var opening by mutableStateOf(false)
    private var job: Job? = null
    private val after = ArrayList<() -> Unit>()
    private val counted = CompletableDeferred<Boolean>()     // 上次的有几个，数好了没有；false = 解析组件没起来
    private val looks = HashMap<String, Look>()              // 每张卡片存的时候是什么样子
    private var order: Pair<List<String>, List<String>>? = emptyList<String>() to emptyList()      // 写进去的先后：摆着的、还没摆出来的

    init { current = this }

    // ------------------------------------------------------------ 存

    /** 数一数上次留下来几个，软件准备好之前叫一次。[ok]：解析组件起来了没有 */
    suspend fun load(ok: Boolean) {
        if (ok) withContext(io) { bridgeResult { shelf.ids() }.getOrNull() }?.let { (a, b) ->
            refs = (a + b).associateBy { it.sid }
            last = a.map { it.sid }
            val recent = a.mapTo(HashSet()) { it.url }
            older = b.filterNot { it.url in recent }.map { it.sid }
            order = emptyList<String>() to (last + older)
        }
        counted.complete(ok)
    }

    /** 卡片一有变化就存。一批结果一个个回来时，隔一会儿存一次 */
    suspend fun watch() {
        if (!counted.await()) return
        snapshotFlow { items.map { item -> Look(item).run { small + big } + item.sheet?.reader } }.collect {
            sync()
            delay(200)
        }
    }

    fun sync() {
        if (opening || current !== this || !counted.isCompleted) return      // 上次的正在摆出来：摆好了再看
        val ids = ArrayList<String>()
        for (item in items) {
            if (item.privatePick.isNotEmpty()) continue             // 从 Pixiv 私密收藏里选的：和解析记录一样，不存
            ids += item.sid
            val old = looks[item.sid]
            val head = old?.head
            // 正在重新解析的、列表这次没读成的，存着的还是原来那一份。只有取消了自动下载、接着读过了的要跟着改，不然下次打开又自己下起来、又说它先停着
            if (head != null && head.getString("state") != "wait" && (item.state == "parsing" || item.state == "error" && item.sheet != null)) {
                val waits = head.optBoolean("again")
                val again = waits && item.state == "parsing"
                if (old.stale || head.opt("auto") != item.autoRes || again != waits) {
                    write(item, head.put("auto", item.autoRes).put("again", again), old.stale)
                    old.small = emptyList()         // 存着的和那时候的样子不一样了，下次一定再存
                }
                old.stale = false
                continue
            }
            // 正在看私密收藏的，等关掉了再存；正在一页页往下读的，几千行，隔 10 秒存一次
            if (item.sheet?.isPrivatePixiv == true || old != null && item.sheet?.reader != null && System.nanoTime() - old.at < 10_000_000_000) continue
            val now = Look(item, item.keptHead())
            val whole = old == null || old.stale || !now.sameBig(old)
            if (!whole && now.small == old.small) continue
            looks[item.sid] = now
            write(item, now.head!!, whole)
        }
        looks.keys.retainAll(ids.toSet())
        if (ids.isNotEmpty() && last.isNotEmpty()) older = emptyList()      // 没点「回到上次的」，先解析了别的：上次的留着，再上一次的不要了，不然越攒越多
        val now = ids to last + older
        if (now == order) return
        order = now
        write({ order = null }) { shelf.order(now.first, now.second) }
    }

    private fun write(item: VideoItem, head: JSONObject, whole: Boolean) {
        val (sid, text) = item.sid to head.toString()
        val key = if (whole) item.key else ""
        val held = PyBridge.retain(key)         // 卡片可能马上就移除了，等着写的这一份自己拿着
        val sheet = item.sheet?.takeIf { whole }?.let { keptSheet(item, it) }
        write({ looks[sid]?.stale = true }) {
            try {
                shelf.keep(sid, text, whole, key, sheet?.invoke()?.toString().orEmpty())
            } finally {
                if (held) PyBridge.release(key)
            }
        }
    }

    /** 在后台写。没写进去的（盘满了、正被占着），过一会儿算成没写过，再写一遍 */
    private fun write(forget: () -> Unit, work: () -> Boolean) = writer.launch(io) {
        if (!bridgeResult { work() }.getOrDefault(false)) scope.launch {
            delay(wait)
            forget()
            sync()
        }
    }

    /** 这张卡片解析出来的东西里面变了，要重新存一遍：合集点开以后才去读有哪些，小说下载时能看的少了几章 */
    fun again(item: VideoItem) {
        looks[item.sid]?.stale = true
        sync()
    }

    /** 切到后台、锁屏了：记下刚刚还在用。隔得太久才又打开的，上次的只留标题和链接（bridge_results.kept_ids） */
    fun leave() {
        if (current === this) writer.launch(io) { if (counted.isCompleted && counted.await()) bridgeResult { shelf.leave() } }
    }

    /** 界面没了。新开的界面可能已经接管，那就不动它的 */
    fun close() {
        stop()
        sync()
        if (current === this) current = null
    }

    // ------------------------------------------------------------ 摆出来

    /** 把上次留下来的摆成卡片，读好一张接上一张，都在已有的下面。[older]：上次就没摆出来的也要。[then]：都摆好以后接着做什么 */
    fun open(older: Boolean = true, then: () -> Unit = {}) {
        after += then
        if (opening) return
        opening = true
        job = scope.launch {
            if (counted.await()) show(if (older) listOf(last, this@KeptResults.older) else listOf(last), older)
            opening = false
            sync()
            while (after.isNotEmpty()) after.removeAt(0)()
        }
    }

    /** 要管到所有卡片的事：正往外摆的，等都摆好了再做，不然后面才摆出来的轮不上 */
    fun whenShown(work: () -> Unit) { if (opening) after += work else work() }

    private suspend fun show(parts: List<List<String>>, announce: Boolean) {
        if (parts.all { it.isEmpty() }) return
        var read = 0
        val shown = HashSet<String>()
        for (part in parts) {               // 上次、上上次都有同一个链接的，用上次的。同一次里的都要：一条推文里有好几个视频
            val mine = HashSet<String>()
            for (sid in part) {
                var got: JSONObject? = null
                try {
                    withContext(io) { got = bridgeResult { shelf.open(sid) }.getOrNull() }
                    if (sid !in last && sid !in older) continue         // 正好换了 Pixiv 账号，这一张不要了
                    last = last - sid
                    older = older - sid
                    val card = got ?: continue
                    read++
                    if (bridgeResult { add(sid, card, mine) }.getOrDefault(false)) mine += sid
                } finally {
                    got?.optJSONObject("result")?.let(PyBridge::releaseParsed)
                }
            }
            shown.addAll(mine)
        }
        if (shown.isEmpty()) say(if (read > 0) "上次的都已经在列表里了" else "上次的解析结果读不出来了，要重新解析")
        else if (announce) {
            // 只用作重新解析失败时的备用结果，还没有展示，不抢当前批次的提示。
            val restored = items.filter { it.sid in shown && !it.keepOld }
            if (restored.isNotEmpty()) say(if (restored.all { it.state == "ok" || it.state == "list" })
                "已从缓存恢复 ${restored.size} 条" else "已恢复 ${restored.size} 个解析结果")
        }
    }

    /** 摆一张。这次又解析过的不重复摆：没解析成的换成上次成了的，正在解析的先用上次的垫着 */
    private fun add(sid: String, got: JSONObject, mine: Set<String>): Boolean {
        val head = got.getJSONObject("head")
        val url = head.getString("url")
        val result = got.optJSONObject("result")
        // 没存上、换了版本读不出来的：还没解析
        val state = head.getString("state").let { if (it == "error" || it != "wait" && result != null) it else "paused" }
        items.firstOrNull { it.url == url && it.sid !in mine }?.let {
            if (!it.canRestore(state == "ok" || state == "list")) return false
            if (it.state != "parsing") return@let remove(it)
            it.sid = sid
            if (it.autoRes == null) it.picked = head.optString("picked")        // 这次又从选集里指定了清晰度的，照这次的来
            it.put(head, state, result!!)
            it.keepOld = true
            looks[sid] = Look(it, head)
            return true
        }
        val item = VideoItem(nextId(), url, 0, sid)
        item.reopen(head, state)
        if (state == "ok" || state == "list") item.put(head, state, result!!)
        // 已经解析好的不接着自动下载，只有「等查到更高的再下」的还等着
        if (state == "ok") {
            item.held = item.autoRes?.let { holdDownload(item.options, item.unseen, it) } == true
            if (!item.held) item.autoRes = null
        }
        item.state = state
        items.add(item)
        looks[sid] = Look(item, head).apply { stale = item.picked != head.optString("picked") }     // 自己挑的不算了，存着的也要跟着改
        return true
    }

    /** 存着的结果填进卡片 */
    private fun VideoItem.put(head: JSONObject, state: String, result: JSONObject) {
        if (state == "ok") {
            fill(this, result)
            cached = head.optDouble("cached", 0.0)
            pick = head.optJSONArray("pick")?.let { a -> List(a.length()) { a.getInt(it) }.toSet() }
        } else {
            fillList(result.getJSONObject("playlist"))
            listInfo = head.optString("info")
        }
        PyBridge.retain(key)
    }

    /** 清空了，或者界面没了：还没摆出来的不再往外摆，留着下次 */
    fun stop() {
        if (!opening) return
        job?.cancel()
        opening = false
        after.clear()
    }

    /** 换了 Pixiv 账号：上次留下来的也去掉。没解析成的留着，登录好了可以重试 */
    fun dropPixiv() {
        if (last.isEmpty() && older.isEmpty() && !opening) return
        scope.launch {
            val gone = withContext(io) { bridgeResult { shelf.dropPixiv() }.getOrDefault(emptySet()) }
            last = last - gone
            older = older - gone
            items.filter { it.sid in gone }.forEach(remove)         // 正好刚摆出来的
        }
    }
}

/** 一张卡片除了解析出来的东西，还要记住的 */
internal fun VideoItem.keptHead() = JSONObject().apply {
    put("url", url)
    put("state", if (state == "parsing" || state == "paused") "wait" else state)
    // 隔得太久，只剩标题和链接时要用。正看着只有自己看得到的收藏夹：整份都不存（app/result_store.py 的 public），标题也不留
    if (title != url && sheet?.run { sources.any { it.secret && it.key == source } } != true) put("title", title)
    put("listed", fromCollection)
    put("playlet", playlet)
    if (episode.isNotEmpty()) put("episode", episode)
    autoRes?.let { put("auto", it) }
    if (picked.isNotEmpty()) put("picked", picked)
    // 拦人的是别的卡片的网页，不存在这里：那张删掉了，它的链接也不该还留着
    if (again) put("again", true)
    stop?.takeIf { it.gate || state == "paused" }?.let { put("stop", JSONObject().put("why", it.head).put("site", it.site).put("gate", it.gate)) }
    when (state) {
        "ok" -> {
            put("locked", locked)
            if (cached > 0) put("cached", cached)
            pick?.let { put("pick", JSONArray(it.sorted())) }
        }
        "list" -> put("info", listInfo)
        "error" -> {
            for ((k, v) in listOf("error" to error, "body" to errorBody, "act" to act, "site" to loginSite, "page" to gate, "help" to help,
                "latest" to latestError)) put(k, v)
            put("outdated", outdated)
            put("dead", dead)
        }
    }
}

private fun VideoItem.reopen(head: JSONObject, state: String) {
    title = head.optString("title").ifEmpty { url }
    fromCollection = head.optBoolean("listed")
    playlet = head.optString("playlet")
    episode = head.optString("episode")
    autoRes = if (head.has("auto")) head.getInt("auto") else null
    picked = head.optString("picked")
    again = head.optBoolean("again")
    stop = head.optJSONObject("stop")?.run { Stop(getString("why"), getString("site"), getBoolean("gate"), url) }
    if (state != "error") return
    error = head.optString("error")
    errorBody = head.optString("body")
    act = head.optString("act")
    loginSite = head.optString("site")
    gate = head.optString("page")
    help = head.optString("help")
    latestError = head.optString("latest")
    outdated = head.optBoolean("outdated")
    dead = head.optBoolean("dead")
}

/** 选集现在的样子：读到第几页、在看哪个来源。作品多的有几千行，返回的这一步在后台做 */
internal fun keptSheet(item: VideoItem, sheet: EpisodeSheet): () -> JSONObject {
    val (rows, source, posts) = Triple(sheet.episodes, sheet.source, sheet.posts)
    val pages = sheet.pages.toMap()
    val (title, label, info) = Triple(item.title, item.listLabel, item.listInfo)
    return { JSONObject().apply {
        put("entries", entriesJson(rows))
        put("source", source)
        put("posts", posts ?: JSONObject.NULL)
        if (pages.isNotEmpty()) put("pages", JSONObject(pages.mapValues { (_, page) -> JSONObject().put("entries", entriesJson(page.first)).put("posts", page.second) }))
        if (sheet.key.isEmpty()) {          // 播放列表，Python 那边没留：要用的都带上
            for ((k, v) in listOf("kind" to sheet.kind, "title" to title, "label" to label, "summary" to info,
                "platform" to item.platform, "uploader" to item.uploader)) put(k, v)
            put("current", sheet.current)
            put("episodes", sheet.episodeCount)
        }
    } }
}
