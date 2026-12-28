package com.videodl.app

import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Test

/** 短剧里付费的那几集 */
class PaidPartTest {
    /** 哪几集要付费，怎么写。电脑上是 tools/offline/sites.py 的 test_paid_part，同一张表 */
    @Test fun whichEpisodes() {
        for ((nos, want) in listOf(emptyList<Int>() to "", listOf(6) to "第 6 集", (6..73).toList() to "第 6～73 集", listOf(3, 8, 7, 9, 3) to "第 3、7～9 集",
            listOf(1, 3, 5, 7) to "第 1、3、5、7 集", listOf(1, 3, 5, 7, 9) to "有 5 个", listOf(0, 4) to "有 2 个", listOf(0) to "有 1 个"))
            assertEquals(want, paidPart(listOf(Episode(0, "", "", 0.0, no = 99)) + nos.map { Episode(0, "", "", 0.0, no = it, paid = true) }))
    }

    /** 列表里标着的读得到，存起来再读出来还在，都不能勾 */
    @Test fun staysMarked() {
        val rows = episodesOf(JSONArray("""[{"url": "https://a/5", "title": "五", "no": 5}, {"url": "https://a/6", "title": "六", "no": 6, "paid": true}, {"url": "https://a/7", "title": "七", "invalid": true}]"""))
        for (now in listOf(rows, episodesOf(entriesJson(rows)))) {
            assertEquals(listOf(false, true, false), now.map { it.paid })
            assertEquals(listOf(false, true, true), now.map { it.off })
        }
    }
}
