package com.videodl.app

/** 下载页只按加入时间合并展示。两类任务各自保留原有的排队、继续和清理顺序。 */
sealed interface DownloadEntry {
    val addedAt: Long
    val listKey: String get() = when (this) {
        is DownloadTask -> "t$id"
        is PanBatch -> "b$id"
    }
}

/** 两个队列共用加任务的顺序。保留恢复时的最大值，避免校时以后新任务落到旧记录下面。 */
internal class DownloadClock {
    private var lastAdded = 0L

    @Synchronized
    fun restore(entries: List<DownloadEntry>) {
        for (entry in entries) {
            if (entry.addedAt > lastAdded && entry.addedAt < Long.MAX_VALUE / 2) lastAdded = entry.addedAt
        }
    }

    @Synchronized
    fun next(): Long = maxOf(System.currentTimeMillis(), lastAdded + 1).also { lastAdded = it }
}

internal val downloadClock = DownloadClock()

internal fun downloadEntries(videos: List<DownloadTask>, files: List<PanBatch>): List<DownloadEntry> {
    // 旧版本可能有相同时间戳。稳定排序时视频本就是新的在前，网盘是新的在后。
    if (files.isEmpty()) return videos
    if (videos.isEmpty()) return files.asReversed()
    return buildList<DownloadEntry>(videos.size + files.size) {
        addAll(videos)
        addAll(files.asReversed())
        sortByDescending { it.addedAt }
    }
}
