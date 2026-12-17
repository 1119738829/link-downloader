package com.videodl.app

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withTimeoutOrNull

/** 本地合并和下载可以并行。限制已开工的总数，避免合并跟不上时临时文件越积越多。 */
internal class VideoSlots(downloads: Int) {
    private val active = Semaphore(downloads * 2)
    private val network = Semaphore(downloads)
    private val local = Semaphore(downloads)

    suspend fun withPermit(run: suspend Permit.() -> Unit) {
        active.withPermit {
            network.acquire()
            val permit = Permit()
            try {
                permit.run()
            } finally {
                permit.release()
            }
        }
    }

    internal inner class Permit {
        private var held: Semaphore? = network

        fun release() {
            held?.release()
            held = null
        }

        private suspend fun switchTo(next: Semaphore, stopped: () -> Boolean) {
            if (stopped()) throw CancellationException("已取消")
            // 先交还原来的位置，再等另一个，避免下载和合并互相等。
            release()
            while (held == null) {
                // 队列用回调标记取消，不会中断协程。排队期间也要响应取消。
                withTimeoutOrNull(100) {
                    next.acquire()
                    held = next
                }
                if (stopped()) throw CancellationException("已取消")
            }
        }

        suspend fun <T> merge(stopped: () -> Boolean, moreNetwork: Boolean, run: suspend () -> T): T {
            switchTo(local, stopped)
            val result = run()
            if (moreNetwork) switchTo(network, stopped)
            return result
        }
    }
}
