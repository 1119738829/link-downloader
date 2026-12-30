package com.videodl.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** 一次解析很多个，网站要人机验证了、说太频繁了：后面排着的都先停着（ParseStops.kt）。和电脑版一样 */
class ParseStopsTest {
    private val items = ArrayList<VideoItem>()
    private val stops = ParseStops(items)
    private val gate = Stop("抖音要求人机验证", "douyin.com", true, "https://v.douyin.com/a/", "https://a/verify")
    private val none = Stop("抖音这次没有给出作品数据，过一会儿再试", "douyin.com", false)
    private val busy = Stop("解析得太频繁，被网站拦下了（412）", "bilibili.com", false)

    /** 一起加进来 [n] 个 */
    private fun add(n: Int, site: String = "douyin.com") = List(n) {
        VideoItem(items.size + 1L, "$site/${items.size}", 1).also {
            items.add(it)
            it.site = site
        }
    }.also {
        stops.begin(it)
        start(*it.toTypedArray())
    }
    private fun start(vararg list: VideoItem) = list.forEach { it.begun = false; it.state = "parsing"; it.generation++; stops.start(it) }
    private fun begin(vararg list: VideoItem) = list.forEach(stops::sent)
    private val states get() = items.joinToString(" ") { it.state }

    @Test fun retryActionTracksOneFailureAndKeepsTheExistingQuality() {
        val single = add(1).single()
        single.state = "error"
        assertTrue(single.canRetry)
        single.dead = true
        assertFalse(single.canRetry)
        single.dead = false
        single.keepForNow()
        start(single)
        assertTrue(single.retrying)
        assertFalse(single.canRetry)
        single.state = "ok"
        single.key = "unconfirmed"
        single.unseen = "timeout"
        single.options = listOf(QualityOpt("高清", "1080p", "video", 0, 1080, 1))
        assertTrue(single.canRetry)
        single.keepForNow()
        start(single)
        assertTrue(single.retrying)
        assertTrue(single.keepOld)
        single.pause()
        assertFalse(single.retrying)
        assertFalse(single.canRetry)
        assertEquals(listOf(single), items.toGoOn())
        assertEquals("unconfirmed", single.key)
        assertEquals(1080, single.options.single().res)
        single.unseen = ""
        single.again = false
        assertFalse(single.canRetry)
    }

    @Test fun reconnectKeepsThePausedItemsAndStartsANewCount() {
        val all = add(5)
        begin(all[0])
        assertEquals(0, stops.failed(all[0], 1, none))
        all[0].state = "error"
        all[1].pause()
        stops.moved()
        assertEquals("error paused parsing parsing parsing", states)
        begin(all[2])
        assertEquals(0, stops.failed(all[2], 1, none))
        begin(all[3])
        assertEquals(1, stops.failed(all[3], 1, none))
        assertEquals(listOf(all[1], all[4]), items.toGoOn())
        stops.moved()
        assertEquals(listOf(all[1], all[4]), items.toGoOn())
    }

    @Test fun oneGateStopsTheRest() {
        val (one, two) = add(5)
        val other = add(1, "bilibili.com").single()
        begin(one, two)
        val runs = items.map { it.generation }
        assertEquals("后面三个停住", 3, stops.failed(one, 2, gate))
        one.state = "error"
        assertEquals("error parsing paused paused paused parsing", states)
        assertEquals("队里的那几个不算数了", listOf(0, 0, 1, 1, 1, 0), items.zip(runs) { it, n -> it.generation - n })
        assertEquals(listOf(null, null, gate, gate, gate, null), items.map { it.stop })
        assertNull("已经在解析的那个，随后也因为同一件事没成：也算先停着，不再多一张失败", stops.failed(two, 2, gate))
        assertEquals("error paused paused paused paused parsing", states)

        val late = add(3)                       // 用户后来自己加的：照常去试，没成就照实报
        begin(late[0])
        assertEquals(2, stops.failed(late[0], 2, gate))
        start(two)                              // 停着的那张自己点了「解析」，也一样
        begin(two)
        assertEquals(0, stops.failed(two, 2, gate))
        begin(other)
        assertEquals("别的网站的，各停各的", 0, stops.failed(other, 2, gate))
    }

    @Test fun saysItOnce() {
        assertEquals("抖音要求人机验证，剩下的 3 个先停着", gate.said(3))
        for (why in listOf("抖音这次没有给出作品数据，过一会儿再试", "抖音这次没有给出作品数据，请稍后再试", "抖音这次没有给出作品数据"))
            assertEquals("抖音这次没有给出作品数据：剩下的 3 个先停着，过几分钟再点「继续解析」", Stop(why, "douyin.com", false).said(3))
    }

    @Test fun tooOftenNeedsTwoInARow() {
        val all = add(9, "bilibili.com")
        fun end(i: Int, level: Int): Int? {
            begin(all[i])
            return (if (level < 0) { stops.ok(all[i]); 0 } else stops.failed(all[i], level, busy)).also { all[i].state = if (level < 0) "ok" else "error" }
        }
        assertEquals("成了一个就从头数；断网的不算，也不停", listOf(0, 0, 0, 0, 0), listOf(end(0, 1), end(1, -1), end(2, 1), end(3, 0), end(4, 0)))
        assertEquals(3, end(5, 1))
        assertEquals(listOf(busy, busy, busy), all.drop(6).map { it.stop })
        stops.again(all.drop(6))                // 点了「继续解析」：从头数
        start(*all.drop(6).toTypedArray())
        assertEquals(listOf(null, null, null), all.drop(6).map { it.stop })
        assertEquals(0, end(6, 1))
        assertEquals("parsing parsing", all.drop(7).joinToString(" ") { it.state })
    }

    /** 分享页要人机验证时，合集、主页的列表已经给了信息的不用问它：不跟着停。轮到以后自己也没成的（播放入口也拦了），算先停着，图文不用播放入口，还接着来 */
    @Test fun knownOnesGoOn() {
        val all = add(5)
        begin(all[0])
        assertEquals(2, stops.failed(all[0], 2, gate, setOf(all[2].url, all[4].url)))
        assertEquals("parsing paused parsing paused parsing", states)
        begin(all[2])
        assertNull(stops.failed(all[2], 2, gate, setOf(all[4].url)))
        assertEquals("parsing paused paused paused parsing", states)
    }

    /** 没拦在分享页，拦在播放入口（或者抖音什么都不给了）：信息在手里的那一张自己都没成，别的在手里的也一样，一起停。
     *  前面已经因为分享页停过一次的，也照样停 */
    @Test fun knownOnesStopToo() {
        val all = add(6)
        val known = all.drop(1).map { it.url }.toSet()
        begin(all[0])
        assertEquals("分享页要验证，后面的都在手里", 0, stops.failed(all[0], 2, gate, known))
        begin(all[1], all[2])
        assertNull("轮到的那张在播放入口上碰到了", stops.failed(all[1], 2, gate, known))
        assertEquals("parsing paused parsing paused paused paused", states)

        val more = add(4, "kuaishou.com")
        val hands = more.map { it.url }.toSet()
        begin(more[0], more[1])
        assertEquals(0, stops.failed(more[0], 1, busy, hands))
        assertEquals("连着两个没给，也一样", 2, stops.failed(more[1], 1, busy, hands))
    }

    /** 先是连着两个没给数据停住的，还在解析的那个随后说要人机验证：照实报，卡片上才有「去验证」。停着的改成等验证，做完了一起接着来 */
    @Test fun gateAfterNoData() {
        val all = add(6)
        all[5].pause()                          // 用户自己停的不动
        val far = add(1, "kuaishou.com").single().apply { pause(Stop("太频繁", "kuaishou.com", false)) }
        begin(*all.take(3).toTypedArray())
        assertEquals(0, stops.failed(all[0], 1, none))
        assertEquals(2, stops.failed(all[1], 1, none))
        assertEquals(listOf(none, none, null), all.drop(3).map { it.stop })
        assertEquals(0, stops.failed(all[2], 2, gate))
        assertEquals("parsing parsing parsing paused paused paused paused", states)
        assertEquals(listOf(gate, gate, null), all.drop(3).map { it.stop })
        assertEquals(all.subList(3, 5), items.filter { it.afterVerify("douyin.com") })
        assertEquals("太频繁", far.stop?.head)
    }

    /** 做完验证、说要接着来以前就问出去的，在那以后才回话说要验证、说太频繁：都不算，再问一次。之后才问的，照实说 */
    @Test fun askedBeforeGoingOn() {
        val (one, two, three) = add(3)
        begin(one, two)
        assertEquals(1, stops.failed(one, 2, gate))
        assertFalse("还没说要接着来", stops.early(two, 2))
        for (go in listOf({ stops.verified("douyin.com") }, { stops.again(listOf(one, three)) })) {
            go()
            assertEquals("别的原因没成的，照实报", listOf(false, true, true), (0..2).map { stops.early(two, it) })
            start(one, three)
            begin(one, three)
            assertFalse(stops.early(one, 2))
            start(two)
            begin(two)
            assertFalse("只再问一次", stops.early(two, 2))
        }
        stops.again(add(1, "kuaishou.com"))
        assertFalse("别的网站的", stops.early(two, 2))
    }

    /** 做完了验证，早先就排着的（信息在手里，没跟着停）又连着两次没给数据：是新的一次，说新的原因，不是「等做完人机验证」 */
    @Test fun nextStopIsNew() {
        val all = add(6)
        begin(all[0])
        assertEquals(2, stops.failed(all[0], 2, gate, all.drop(3).map { it.url }.toSet()))
        assertEquals(true, told("douyin.com")?.second)
        stops.verified("douyin.com")
        start(all[1], all[2])
        begin(all[3], all[4])
        assertEquals(0, stops.failed(all[3], 1, none))
        assertEquals(3, stops.failed(all[4], 1, none))
        assertEquals(listOf(none, none, none), listOf(all[1], all[2], all[5]).map { it.stop })
        assertEquals("抖音这次没有给出作品数据：剩下的 3 个先停着，过几分钟再点「继续解析」" to true, told("douyin.com"))
    }

    /** 分享页先拦住了一小批，说过了。后来播放入口也要验证，剩下的大半一起停住：要再说一次。只是多停了自己一个的，不用 */
    @Test fun secondWaveIsTold() {
        val all = add(7)
        val known = all.drop(3).map { it.url }.toSet()
        begin(all[0], all[1])
        assertEquals(1, stops.failed(all[0], 2, gate, known))
        assertEquals("抖音要求人机验证，剩下的 1 个先停着" to true, told("douyin.com"))
        assertNull(stops.failed(all[1], 2, gate, known))
        assertEquals("抖音要求人机验证，剩下的 2 个先停着" to false, told("douyin.com"))
        begin(all[3])
        assertNull(stops.failed(all[3], 2, gate, known))
        assertEquals("抖音要求人机验证，剩下的 6 个先停着" to true, told("douyin.com"))
    }

    /** 「再查一次」没查成，弹的那一句。要人机验证、停住了别的：刚说过「剩下的 N 个先停着」，做完了会接着查，不能盖成「先不查了」 */
    @Test fun lookedInVain() {
        assertEquals("这次没查成：太频繁", lookedInVain("太频繁", 1, 0, false))
        assertEquals("这次没查成：太频繁，剩下的 3 个先不查了", lookedInVain("太频繁", 1, 3, false))
        assertEquals("这次没查成：抖音要求人机验证", lookedInVain("抖音要求人机验证", 2, 0, false))
        assertEquals("停住的原来就都查全了，顶上什么也没写：要说", "这次没查成：抖音要求人机验证", lookedInVain("抖音要求人机验证", 2, 3, false))
        assertEquals("", lookedInVain("抖音要求人机验证", 2, 3, true))
    }

    /** 停住以前就问出去的，这时候才说要验证：只算原来那一批的。后来新粘贴的照常去试，不跟着停，说的个数对得上 */
    @Test fun lateOneKeepsToItsOwn() {
        val (one, two) = add(4)
        begin(one, two)
        assertEquals(2, stops.failed(one, 2, gate))
        add(2)
        assertNull(stops.failed(two, 2, gate))
        assertEquals("parsing paused paused paused parsing parsing", states)
        assertEquals("抖音要求人机验证，剩下的 3 个先停着" to true, told("douyin.com"))
    }

    /** 还有好些排着队，用户点了一张红卡的「重试」：排着的是在那以后才去问的，说太频繁照样算数，不会每个都问两遍 */
    @Test fun retryOneWhileOthersWait() {
        val all = add(5)
        begin(all[0])
        assertEquals("断网", 0, stops.failed(all[0], 0, none))
        stops.again(listOf(all[0]))
        start(all[0])
        begin(all[1], all[2])
        assertFalse(stops.early(all[1], 1))
        assertEquals(0, stops.failed(all[1], 1, none))
        assertEquals(3, stops.failed(all[2], 1, none))
    }

    /** 「再查一次」的先因为说太频繁停了，正在查的那个随后说要人机验证：没轮到的也是在等它，做完了一起接着查 */
    @Test fun tooOftenThenGateOnASecondLook() {
        val all = add(4).onEach { it.keepOld = true; it.unseen = "timeout" }
        begin(all[0], all[1], all[2])
        assertEquals(0, stops.failed(all[0], 1, none))
        assertEquals(1, stops.failed(all[1], 1, none))
        assertEquals("ok" to null, all[3].state to items.stopped())
        assertEquals(0, stops.failed(all[2], 2, gate))
        assertTrue(all[3].state == "ok" && all[3].waitsFor("douyin.com"))
        assertEquals("抖音要求人机验证，剩下的 1 个先停着" to true, told("douyin.com"))
    }

    /** 顶上写的是因为什么停着的：要人机验证的先说。解析好的、读过的列表在等验证，也有地方点「去验证」；只是说太频繁的，没有「继续解析」可点，不说 */
    @Test fun whatTheTopSays() {
        val (mine, often, ok, first) = add(4)
        mine.pause()
        assertNull(items.stopped())
        ok.state = "ok"
        ok.stop = busy
        assertNull(items.stopped())
        often.pause(busy)
        assertEquals(busy, items.stopped())
        ok.stop = gate
        assertEquals(gate, items.stopped())
        ok.stop = Stop("抖音要求人机验证", "douyin.com", true, ok.url)        // 重开以后，不知道是哪个网页拦的：说要验证的那一张上记着
        assertEquals(ok.url to "", items.stopped()?.run { url to page })
        mine.apply { state = "ok"; unseen = "verify"; gate = "https://a/again" }        // 「再查一次」时碰到的，原来的结果还在
        assertEquals(mine.url to "https://a/again", items.stopped()?.run { url to page })
        first.apply { state = "error"; act = "verify"; loginSite = "douyin.com"; gate = "https://a/verify" }
        assertEquals(first.url to "https://a/verify", items.stopped()?.run { url to page })
    }

    /** 第一个说要验证时，别的信息都在手里，没有停。用户做完了，先前就排着的又说要验证：是新的一次，后来加的也停，打开的是这一次的网页 */
    @Test fun gateAgainAfterGoingOn() {
        val old = add(4)
        val known = old.map { it.url }.toSet()
        begin(old[0])
        assertEquals(0, stops.failed(old[0].apply { state = "error" }, 2, gate, known - old[0].url))
        stops.verified("douyin.com")
        start(old[0])
        val new = add(3)
        begin(old[1])
        val entry = Stop("抖音要求人机验证", "douyin.com", true, old[1].url, "https://a/play")
        assertEquals("照实报", 6, stops.failed(old[1], 2, entry))
        assertEquals("parsing parsing paused paused paused paused paused".replaceFirst("parsing", "paused"), states)
        assertEquals("https://a/play", new.last().stop?.page)
        assertEquals("抖音要求人机验证，剩下的 6 个先停着" to true, told("douyin.com"))
    }

    /** 点了「重试」，后台还在认是哪个网站的，这时候排着的下一张已经问出去了：它说太频繁照样算数，不会再多问一次。
     *  重开以后才摆出来的，这时候才认出来，也从点的那一下算起 */
    @Test fun retryCountsOnce() {
        val (one, two, old) = add(5)
        val bili = add(1, "bilibili.com").single()
        val late = add(1, "").single()
        begin(one, old, bili)
        stops.failed(one.apply { state = "error" }, 0, none)
        val at = stops.again(listOf(one, late))
        start(one, late)
        begin(two)
        late.site = "bilibili.com"
        assertEquals(0, stops.failed(two.apply { state = "error" }, 1, none))
        assertFalse(stops.early(bili, 1))
        stops.again(listOf(one, late), at)
        assertTrue("点之前问出去的，不算", stops.early(old, 1) && stops.early(bili, 1))
        begin(one, late)
        assertFalse("点了以后才问出去的，都算数", listOf(one, two, late).any { stops.early(it, 1) })
        assertEquals("连着第二个了：后面两个停住", 2, stops.failed(one, 1, none))
    }

    /** 用户说接着来以后，网站又停住了。更早问出去的那个这时候才回话说要验证、太频繁：和别的一起先停着，不再去撞一次 */
    @Test fun oldReplyWhileStoppedAgain() {
        for ((why, level, n) in listOf(Triple(gate, 2, 1), Triple(none, 1, 2))) {
            items.clear()
            val all = add(n + 4)
            val old = all[n]
            begin(*all.take(n + 1).toTypedArray())
            all.take(n).forEach { stops.failed(it, level, why) }
            assertEquals("paused", all.last().state)
            stops.again(all)
            assertFalse("都接着来了，照样再问一次", stops.join(old))
            val going = all - old
            start(*going.toTypedArray())
            begin(*going.take(n).toTypedArray())
            going.take(n).forEach { stops.failed(it, level, why) }
            told("douyin.com")
            assertTrue(stops.early(old, level) && stops.join(old))
            assertEquals("paused" to going.last().stop, old.state to old.stop)
            assertEquals("只是个数变了", false, told("douyin.com")?.second)
        }
    }

    /** 「再查一次」的和新粘贴的一起停住，新粘贴的是用户自己停的也一样：点「继续解析」都接着来，不然新的都好了，上面还写着等验证 */
    @Test fun lookedAtGoesOnToo() {
        val (looked, new, fine) = add(3)
        looked.state = "ok"
        looked.stop = gate
        fine.state = "ok"
        for (why in listOf(gate, null)) {
            new.pause(why)
            assertEquals(listOf(looked, new), items.toGoOn())
            start(new)
        }
    }

    /** 上次就查全了的，重开以后又粘贴了一遍，没轮到就停住了：用的还是上次的，不算在等验证，不用再去问一遍 */
    @Test fun goodOnesDoNotWait() {
        val all = add(4)
        all.drop(1).forEach { it.keepOld = true }
        all[3].unseen = "timeout"
        begin(all[0])
        assertEquals(3, stops.failed(all[0], 2, gate))
        assertEquals(listOf("ok", "ok", "ok"), all.drop(1).map { it.state })
        assertEquals(listOf(null, null, gate), all.drop(1).map { it.stop })
        assertEquals("抖音要求人机验证，剩下的 1 个先停着" to true, told("douyin.com"))
    }

    /** 用户自己停的，和说太频繁停住的，各算各的：上面那个「继续解析」只管停住的这几个，下面那个管全部 */
    @Test fun mineAndTheirsApart() {
        val mine = add(2, "bilibili.com").onEach { it.pause() }
        val all = add(4, "bilibili.com")
        begin(all[0], all[1])
        stops.failed(all[0], 1, busy)
        assertEquals(2, stops.failed(all[1], 1, busy))
        assertEquals("解析得太频繁，被网站拦下了（412）：剩下的 2 个先停着，过几分钟再点「继续解析」" to true, told("bilibili.com"))
        assertEquals(all.drop(2), items.toGoOn("bilibili.com"))
        assertEquals(emptyList<VideoItem>(), items.toGoOn("douyin.com"))
        assertEquals(mine + all.drop(2), items.toGoOn())
        assertEquals("登录了别的，和太频繁没关系", emptyList<VideoItem>(), items.filter { it.afterVerify("bilibili.com") })
    }

    /** 前一批里说过一次太频繁：都完了又加的，从头数。还有别的在解析、排着的，接着数 */
    @Test fun nextBatchStartsOver() {
        val one = add(1, "bilibili.com").single()
        begin(one)
        assertEquals(0, stops.failed(one, 1, busy))
        one.state = "error"
        val two = add(3, "bilibili.com")
        begin(*two.toTypedArray())
        assertEquals("新的一批，第一次不停", 0, stops.failed(two[0], 1, busy))
        two[0].state = "error"
        val three = add(2, "bilibili.com")      // 前面的还没完
        begin(three[0])
        assertEquals(1, stops.failed(three[0], 1, busy))
        stops.again(add(1))                     // 别的网站点了「继续解析」，这里接着数
        val four = add(2, "bilibili.com")
        begin(four[0])
        assertEquals(1, stops.failed(four[0], 1, busy))
    }

    /** 点了「重试」，过一会儿才认出各是哪个网站的：这中间前一批的最后一个刚说了太频繁，点下去的时候它还在解析，照样接着数 */
    @Test fun saidWhileFindingOut() {
        val (last, again) = add(2, "bilibili.com")
        begin(last)
        again.state = "error"
        val at = stops.again(listOf(again))
        val going = stops.going(listOf(again))
        start(again)
        assertEquals(0, stops.failed(last, 1, busy))
        last.state = "error"
        stops.again(listOf(again), at)
        stops.begin(listOf(again), going)
        val more = add(2, "bilibili.com")
        begin(again)
        assertEquals("连着两个了", 2, stops.failed(again, 1, busy))
        assertEquals(listOf("paused", "paused"), more.map { it.state })
    }

    /** 点了「重试」以后才问出去的那一个，在认出要重试的是哪个网站以前就回话说太频繁：认出来以后照样接着数，只有点以前的才从头数 */
    @Test fun saidAfterTheClick() = saidAfterTheClick(true)

    /** 点的时候，先加进来的那一个也还没认出是哪个网站：一样 */
    @Test fun saidAfterTheClickByOneNotKnownYet() = saidAfterTheClick(false)

    private fun saidAfterTheClick(known: Boolean) {
        val (other, again) = add(2, "bilibili.com")
        again.state = "error"
        again.site = ""                         // 重开以后摆出来的，还不知道是哪个网站的
        if (!known) other.site = ""
        val before = stops.going(listOf(other))
        val at = stops.again(listOf(again))
        val going = stops.going(listOf(again))
        start(again)
        if (!known) {
            other.site = "bilibili.com"
            stops.begin(listOf(other), before, at - 1)
        }
        begin(other)
        assertEquals(0, stops.failed(other, 1, busy))
        other.state = "error"
        again.site = "bilibili.com"
        stops.again(listOf(again), at)
        stops.begin(listOf(again), going, at)
        val more = add(2, "bilibili.com")
        begin(again)
        assertEquals("连着两个了", 2, stops.failed(again, 1, busy))
        assertEquals(listOf("paused", "paused"), more.map { it.state })
    }

    private fun told(site: String): Pair<String, Boolean>? {
        var out: Pair<String, Boolean>? = null
        stops.tell(site) { said, news -> out = said to news }
        return out
    }

    /** 两个一起解析，头一个说要验证时后面没有排着的：等第二个也停下了才有得说。后来个数变了，不再当成新的 */
    @Test fun tellsWhenSomethingStops() {
        val (one, two, three) = add(3)
        begin(one, two, three)
        assertEquals(0, stops.failed(one, 2, gate))
        assertNull(told("douyin.com"))
        one.state = "error"
        assertNull(stops.failed(two, 2, gate))
        assertEquals("抖音要求人机验证，剩下的 1 个先停着" to true, told("douyin.com"))
        assertNull(stops.failed(three, 2, gate))
        assertEquals("抖音要求人机验证，剩下的 2 个先停着" to false, told("douyin.com"))
        assertNull(told("kuaishou.com"))

        val old = add(4, "bilibili.com").onEach { it.keepOld = true }
        begin(old[0], old[1])
        stops.failed(old[0], 1, busy)
        assertEquals(2, stops.failed(old[1], 1, busy))
        assertNull("停住的全是「再查一次」的，变回原来的结果了：没有「继续解析」可点", told("bilibili.com"))
        assertEquals("parsing parsing ok ok", old.joinToString(" ") { it.state })
    }

    /** 前一批因为说太频繁停着，没点继续，后来的一批也停住了：说的是一共停着几个（接着来也是一起），后一批没有排着的了也再说一声。等着验证的不算在里面 */
    @Test fun countsBothBatches() {
        fun often(n: Int, site: String, said: Int) {
            val (one, two) = add(n, site)
            begin(one, two)
            fun why() = Stop("解析得太频繁", site, false)
            assertEquals(0, stops.failed(one, 1, why()))
            assertEquals(n - 2, stops.failed(two, 1, why()))
            listOf(one, two).forEach { it.state = "error" }
            assertEquals(why().said(said) to true, told(site))
        }
        for ((n, said) in listOf(9 to 7, 9 to 14, 2 to 14)) often(n, "douyin.com", said)
        val (one, two) = add(2, "bilibili.com")
        begin(one)
        val check = Stop("B站要求人机验证", "bilibili.com", true)
        assertEquals(1, stops.failed(one, 2, check))
        often(5, "bilibili.com", 3)
        assertEquals(check, two.stop)
    }

    /** 「再查一次」「重新读列表」还没轮到的：变回原来的结果，验证做完了还接着查 */
    @Test fun oldResultsStay() {
        val (one, ok, list, held) = add(4)
        listOf(ok, held).forEach { it.keepOld = true; it.unseen = "timeout" }
        list.keepOld = true
        list.sheet = EpisodeSheet("合集", "全集", 0, emptyList())
        begin(one, held)
        assertEquals(2, stops.failed(one, 2, gate))
        assertNull(stops.failed(held, 2, gate))
        assertEquals("parsing ok list ok", states)
        assertTrue(items.drop(1).all { it.stop === gate && !it.keepOld })
    }

    @Test fun whatItSays() {
        assertEquals("抖音要求人机验证，剩下的 4 个先停着", gate.said(4))
        assertEquals("解析得太频繁，被网站拦下了（412）：剩下的 3 个先停着，过几分钟再点「继续解析」", busy.said(3))
    }

    /** 停住以后接着来：做完验证的、登录了这个网站的，只管因为它停住的；点「继续解析」的，说要验证的那一张也一起 */
    @Test fun whoGoesOn() {
        val (one, two, mine) = add(3)
        begin(one)
        mine.pause()                            // 用户自己点「暂停解析」停住的
        stops.failed(one, 2, gate)
        one.apply { state = "error"; act = "verify"; loginSite = "douyin.com" }
        val other = add(1, "kuaishou.com").single().apply { state = "error"; act = "verify"; loginSite = "kuaishou.com" }
        assertEquals(listOf(one, two), items.filter { it.afterVerify("douyin.com") })
        assertEquals(listOf(other), items.filter { it.afterVerify("kuaishou.com") })
        assertEquals(listOf(one, two), items.filter { it.afterLogin(listOf("douyin.com")) })
        assertEquals(emptyList<VideoItem>(), items.filter { it.afterLogin(listOf("x.com")) })
        assertEquals(listOf(one, two, mine), items.toGoOn())
        assertEquals("换好网络，照卡片写的点那一张「重试」：因为它停住的也一起来", listOf(one, two), listOf(one).withStopped(items))
        assertEquals(listOf(other, one, two), listOf(other, one).withStopped(items))
        assertEquals("只解析停着的这一个", listOf(two), listOf(two).withStopped(items))
        two.state = "ok"
        two.stop = null
        assertEquals("只有自己停住的：不去动没成的那张", listOf(mine), items.toGoOn())
    }
}
