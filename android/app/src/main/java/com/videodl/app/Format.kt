package com.videodl.app

import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** 12345 → 1.2万 */
fun fmtCount(n: Int): String = if (n >= 10000) String.format(Locale.CHINA, "%.1f万", n / 10000.0).replace(".0万", "万") else n.toString()

fun fmtSize(n: Long): String = when {
    n <= 0 -> ""
    n < 1024 -> "$n B"
    n < 1024 * 1024 -> "%.0f KB".format(n / 1024.0)
    n < 1024L * 1024 * 1024 -> "%.1f MB".format(n / 1048576.0)
    else -> "%.2f GB".format(n / 1073741824.0)
}

internal fun fmtDuration(sec: Double): String {
    val s = sec.toInt(); if (s <= 0) return ""
    return if (s >= 3600) "%d:%02d:%02d".format(s / 3600, s / 60 % 60, s % 60) else "%02d:%02d".format(s / 60, s % 60)
}

internal fun fmtTime(ts: Double): String = SimpleDateFormat("MM-dd HH:mm", Locale.CHINA).format(Date((ts * 1000).toLong()))

internal fun fmtAgo(ts: Double): String {
    val d = System.currentTimeMillis() / 1000.0 - ts
    return when {
        d < 60 -> "刚刚"
        d < 3600 -> "${(d / 60).toInt()} 分钟前"
        d < 86400 -> "${(d / 3600).toInt()} 小时前"
        d < 7 * 86400 -> "${(d / 86400).toInt()} 天前"
        else -> fmtTime(ts).substring(0, 5)
    }
}
