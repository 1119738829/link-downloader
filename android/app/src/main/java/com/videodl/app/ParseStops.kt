package com.videodl.app

/** 先停着的原因。[site]：哪个网站的。[gate]：它要人机验证，点「去验证」打开 [url]、[page]；不然是说太频繁 */
internal class Stop(why: String, val site: String, val gate: Boolean, val url: String = "", val page: String = "") {
    val head = why.replace(Regex("，(过一会儿|请稍后)再试$"), "")        // 后面接着写了「过几分钟再点」，不说两遍

    fun said(n: Int) = if (gate) "$head，剩下的 $n 个先停着" else "$head：剩下的 $n 个先停着，过几分钟再点「继续解析」"
}

/** 一次解析很多个时，网站要人机验证了（连着两个说太频繁也算），后面排着的再去问也一样：都先停着，不让用户看着几十张一起失败（X-200）。
 *  和电脑版 kept_results.py 的 _stop_rest 一样。只在主线程上用 */
internal class ParseStops(private val items: List<VideoItem>) {
    /** 一个网站停住的那一次。[upto]：到第几个为止都算在里面 */
    private class Halt(val why: Stop, val upto: Long) { var told = false }

    private var count = 0L                          // 加进来、问出去、用户说接着来，都往前数一个：只看先后，不看钟
    private val halts = HashMap<String, Halt>()
    private val busy = HashMap<String, MutableList<Long>>()         // {网站: 连着说太频繁的那几个，各是什么时候问出去的}
    private val passed = HashMap<String, Long>()    // {网站: 用户做完人机验证、说要接着来是什么时候}

    fun start(item: VideoItem) {
        item.asked = ++count
        item.stop = null
        item.again = false
    }

    /** 轮到 [item]，这就去问 */
    fun sent(item: VideoItem) {
        item.sent = ++count
        item.begun = true
    }

    /** 除了 [list]，正在解析的是哪些网站的 */
    fun going(list: List<VideoItem>) = items.filter { it.canPause && it !in list }.map { it.site }.toSet()

    /** [site] 从头数：[at] 以前问出去的不算了 */
    private fun calm(site: String, at: Long) { busy[site]?.removeAll { it < at } }

    /** [list] 要开始解析了，刚知道各是哪个网站的。[going]：点下去的时候别的正在解析的。这个网站没有别的正在解析：前一批都完了，
     *  那时候说过一次太频繁，不算到这一批头上。[at]：什么时候点的，那以后问出去的照样接着数 */
    fun begin(list: List<VideoItem>, going: Set<String> = going(list), at: Long = Long.MAX_VALUE) = list.forEach { if (it.site !in going) calm(it.site, at) }

    fun ok(item: VideoItem) { busy.remove(item.site) }

    /** 换了网络重新数，不动停住的卡片，也不算成用户做完了验证。 */
    fun moved() { busy.clear() }

    /** 用户做完了 [site] 的人机验证，或者说要接着来：从头数 */
    fun verified(site: String) {
        passed[site] = ++count
        busy.remove(site)
    }

    /** 用户自己要 [list] 接着来、再试一次（「继续解析」「重试」）。[at]：什么时候说的，刚刚说的不用写。返回是什么时候：
     *  有的还不知道是哪个网站的，认出来以后带着它再叫一次。那以后问出去的照样算数，已经从头数过的不再从头数 */
    fun again(list: List<VideoItem>, at: Long = ++count): Long {
        for (site in list.map { it.site }.toSet()) if ((passed[site] ?: 0) < at) {
            passed[site] = at
            calm(site, at)
        }
        return at
    }

    /** [item] 是用户做完验证、说要接着来以前就问出去的，这时候才回话说要验证、说太频繁：不算，再问一次 */
    fun early(item: VideoItem, level: Int) = level > 0 && item.sent <= (passed[item.site] ?: 0)

    /** [early] 的那一个，要再问的时候这个网站又停住了：和别的一起先停着，不去撞。返回停住了没有 */
    fun join(item: VideoItem): Boolean = now(item.site)?.let { item.hold(it.why) } != null

    /** [site] 现在停着的那一次。说过了、停着的也都接着来了的，停住以后用户做完验证、说过要接着来的，已经过去了 */
    private fun now(site: String) =
        halts[site]?.takeUnless { h -> h.upto < (passed[site] ?: 0) || h.told && items.none { it.stop === h.why } }

    /** [item] 没解析成。[level]：2 = 网站要人机验证，1 = 说太频繁、不给数据，0 = 只是这一个的事（app/explain.py 的 stops）。
     *  [atHand] 这几个链接的信息已经在手里，照样解析得出来，不跟着停（PyBridge.atHand）。
     *  返回后面停住了几个；null = 这一张自己也算先停着：一起加进来的里面，已经有一张写着要验证了 */
    fun failed(item: VideoItem, level: Int, why: Stop, atHand: Set<String> = emptySet()): Int? {
        val site = item.site
        if (level == 1) busy.getOrPut(site) { ArrayList() } += item.sent
        if (site.isEmpty() || level == 0 || level == 1 && busy.getValue(site).size < 2) return 0
        val old = now(site)
        // 停住以前就加进来的，这时候才没成：还算那一次，后来新加的不跟着停
        val late = old != null && item.asked <= old.upto && (old.why.gate || level == 1)
        val halt = if (late) old else Halt(why, count).also { halts[site] = it }
        val now = halt.why
        val known = if (item.url in atHand) emptySet() else atHand                              // 信息在手里的也没成，别的在手里的也一样
        val n = items.count { it.site == site && it.asked <= halt.upto && it.url !in known && it.pause(now) }
        // 早先因为说太频繁停住的，也算在这一次里：要验证的，做完了一起接着来；说的也是一共停着几个。等着验证的，不因为后来说太频繁就算了
        items.forEach { if (it.stop?.site == site && (now.gate || it.stop?.gate == false)) it.stop = now }
        if (late && n > 0) halt.told = false            // 先停住了一小批，这时候剩下的也停了：要再说一次
        if (!late || level != 2) return n
        item.hold(now)
        return null
    }

    /** [site] 停住了几个，要怎么说。[news]：刚停住的，不然只是个数变了。说太频繁、停住的又全是「再查一次」的，没有「继续解析」可点，不说 */
    fun tell(site: String, say: (said: String, news: Boolean) -> Unit) {
        val halt = halts[site] ?: return
        val n = items.count { it.stop === halt.why && (halt.why.gate || it.state == "paused") }
        if (n == 0) return
        say(halt.why.said(n), !halt.told)
        halt.told = true
    }
}

/** 停着的是因为什么。几个网站都停了的，先说要人机验证的那个（解析好的、读过的列表也在等它，别处没有「去验证」可点）；用户自己点「暂停解析」的是空的 */
internal fun List<VideoItem>.stopped(): Stop? {
    val stops = mapNotNull { x -> x.stop?.takeIf { it.gate || x.state == "paused" } }
    val stop = stops.firstOrNull { it.gate } ?: return stops.firstOrNull()
    if (stop.page.isNotEmpty()) return stop
    // 重开以后不知道是哪个网页拦的：说要验证的那一张上记着；「再查一次」时碰到的，原来的结果还在，也记着
    val first = firstOrNull { it.state == "error" && it.act == "verify" && it.loginSite == stop.site }
        ?: filter { it.state == "ok" && it.gate.isNotEmpty() && it.afterVerify(stop.site) }.let { met -> met.firstOrNull { it.stop == null } ?: met.firstOrNull() }
    return first?.run { Stop(stop.head, stop.site, true, url, gate) } ?: stop
}

/** 「再查一次」没查成（[level] 见 failed，[rest]：后面停住了几个，[waiting]：里面有没有在等验证的）：弹的那一句。
 *  要人机验证的，刚说过「剩下的 N 个先停着」，做完了会接着查：不盖掉它。停住的原来就都查全了、没有在等的，那一句没有说过 */
internal fun lookedInVain(error: String, level: Int, rest: Int, waiting: Boolean) = when {
    level != 2 -> "这次没查成：$error" + if (rest > 0) "，剩下的 $rest 个先不查了" else ""
    waiting -> ""
    else -> "这次没查成：$error"
}

/** 做完了 [key] 这个网站的人机验证，这张要不要接着来 */
internal fun VideoItem.afterVerify(key: String) = waitsFor(key) ||
    if (state == "ok") !again && key == DOUYIN.key && unseen == "verify" else state == "error" && act == "verify" && loginSite == key

/** 因为 [key] 这个网站要人机验证停住的 */
internal fun VideoItem.waitsFor(key: String) = stop?.run { gate && site == key } == true

/** 重试的里面有要人机验证的那一张：因为它停住的（在 [all] 里）也一起接着来 */
internal fun List<VideoItem>.withStopped(all: List<VideoItem>): List<VideoItem> {
    val gates = filter { it.state == "error" && it.act == "verify" }.map { it.loginSite }.toSet() - ""
    return (this + all.filter { x -> gates.any(x::waitsFor) }).distinct()
}

/** 点「继续解析」时接着来的。[busy]：只要因为这个网站说太频繁停住的，用户自己停的、别的网站的不动。
 *  空的是先停着的全部，重新解析到一半停下来的也在里面；等着做人机验证的也算（说要验证的那一张、「再查一次」没轮到的），不用再单独点 */
internal fun List<VideoItem>.toGoOn(busy: String = ""): List<VideoItem> {
    if (busy.isNotEmpty()) return filter { it.state == "paused" && it.stop?.run { !gate && site == busy } == true }
    val gates = mapNotNull { x -> x.stop?.takeIf { it.gate }?.site }.toSet()
    return filter { x -> x.state == "paused" || x.again || x.stop?.gate == true || x.state == "error" && x.act == "verify" && x.loginSite in gates }
}
