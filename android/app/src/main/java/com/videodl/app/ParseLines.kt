package com.videodl.app

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.math.ceil

/** 一起加进来的一个链接怎么解析。[line]：排在哪个网站的队里，不用排的是空的；[many]：那一队有几个；[site]：是哪个网站的；
 *  [kept]：以前的结果还留着（PyBridge.recall）：0 没有，1 有，2 有、视频地址也没过期 */
internal class Place(val line: String, val many: Int, val site: String, val kept: Int)

/** 一次解析很多个时，一个网站一队，隔一会儿轮到一个，免得被网站当成机器。隔多久、要不要等前一个完，都在 app/pacing.py 里定
 *  （[turn] 去问还要等几秒；busy：这一队里正在解析的有几个），和电脑版一样。只在 [scope] 的线程（主线程）上用。 */
internal class ParseLines(private val scope: CoroutineScope,
                          private val turn: suspend (url: String, site: String, many: Int, busy: Int) -> Double) {
    /** many：这个网站一起加进来几个；wanted：轮到时还要不要；say：在卡片上说排到哪了，空的 = 轮到了 */
    class Job(val url: String, val many: Int, val wanted: () -> Boolean, val say: (String) -> Unit, val run: suspend () -> Unit)

    private val lines = HashMap<String, ArrayDeque<Job>>()
    internal val idle get() = lines.isEmpty()

    fun add(site: String, job: Job) {
        lines[site]?.let {
            job.say("排队中，前面还有 ${it.size + 1} 个")
            it.addLast(job)
            return
        }
        val jobs = ArrayDeque(listOf(job))
        lines[site] = jobs
        scope.launch {
            var busy = 0
            val done = Channel<Unit>(Channel.CONFLATED)
            while (true) {
                jobs.removeAll { !it.wanted() }         // 卡片移除了的不占时间
                val next = jobs.firstOrNull()
                if (next == null && busy == 0) break    // 全部解析完了才散：最后一个还没完时又加进来的，也得等它
                val left = next?.let { turn(it.url, site, it.many, busy) } ?: 1.0
                if (next != null && left <= 0) {
                    jobs.removeFirst()
                    next.say("")
                    busy++
                    launch {
                        try { next.run() } finally {
                            busy--
                            done.trySend(Unit)
                        }
                    }
                }
                jobs.forEachIndexed { i, j -> j.say(if (i + busy > 0) "排队中，前面还有 ${i + busy} 个" else "${ceil(left).toInt()} 秒后开始解析") }
                if (left > 0) withTimeoutOrNull((left.coerceAtMost(1.0) * 1000).toLong()) { done.receive() }
            }
            lines.remove(site)
        }
    }
}
