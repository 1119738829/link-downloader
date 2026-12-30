package com.videodl.app

/** 一次只选当前列表里已经解析完、并且现在就选着视频的卡片。 */
internal val VideoItem.canSetQuality: Boolean get() =
    state == "ok" && gallery.isEmpty() && options.firstOrNull()?.kind == "video" &&
        options.getOrNull(selected)?.let { it.kind == "video" && !it.preview } == true

internal data class QualityPick(val item: VideoItem, val options: List<QualityOpt>, val before: Int, val index: Int) {
    val option get() = options[index]
}

internal data class QualityBatch(val picks: List<QualityPick>, val cap: Int, val saveData: Boolean) {
    private val changed = picks.filter { it.before != it.index }
    val adjustments = changed.size
    val byteChange = if (changed.any { it.options[it.before].size <= 0 || it.option.size <= 0 }) null else
        changed.sumOf { it.option.size - it.options[it.before].size }
    val bytes = picks.sumOf { it.option.size.coerceAtLeast(0L) }
    val unknown = picks.count { it.option.size <= 0 }
    val above = picks.count { cap > 0 && it.option.res > cap }
    val breakdown = picks.groupBy { it.option.res }.toSortedMap(reverseOrder()).map { (res, group) ->
        val name = if (res > 0) "${res}p" else "分辨率未知"
        val raw = group.count { it.option.original }
        val high = group.count { !it.option.original && it.option.premium }
        val counts = listOf("原画" to raw, "高码率" to high, "普通" to group.size - raw - high)
            .filter { it.second > 0 }.joinToString(" · ") { "${it.first} ${it.second} 个" }
        "$name   $counts"
    }

    /** 选项在确认前变了就重新预览，不能按旧下标改掉别的版本。 */
    fun applyTo(items: List<VideoItem>): Boolean {
        if (this != qualityBatch(items, cap, saveData)) return false
        picks.forEach { it.item.choose(it.index) }
        return true
    }
}

internal fun qualityBatch(items: List<VideoItem>, cap: Int, saveData: Boolean): QualityBatch {
    val picks = items.filter { it.canSetQuality }.map {
        QualityPick(it, it.options, it.selected, pickByRes(it.options, cap, saveData))
    }
    return QualityBatch(picks, cap, saveData)
}
