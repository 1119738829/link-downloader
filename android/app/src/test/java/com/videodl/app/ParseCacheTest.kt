package com.videodl.app

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Test

/** 同一个链接再解析，用以前留着的结果（X-204）。留多久、哪些能用、怎么存在 tools/offline/parse_cache.py */
class ParseCacheTest {
    /** 一条推文里好几个视频，每个一张卡片：重新解析其中一张，只给它自己的，移除过的不又加出来 */
    @Test fun onlyItsOwnVideo() {
        val all = listOf("a", "b", "c").map { JSONObject().put("video_key", it) }
        fun pick(others: Set<String>, mine: String = "") = pickVideos(all, others, mine).map { it.getString("video_key") }
        assertEquals(listOf("a", "b", "c"), pick(emptySet()))
        assertEquals("已经在列表里的不重复加", listOf("b"), pick(setOf("a", "c")))
        assertEquals(emptyList<String>(), pick(setOf("a", "b", "c")))
        assertEquals(listOf("b"), pick(setOf("c"), "b"))
        assertEquals("它自己的那个没有了：照新的来", listOf("a", "b"), pick(setOf("c"), "d"))
    }

    @Test fun savedChoice() {
        for (minutes in KEEP_PARSED.keys) assertEquals(minutes, savedKeep(minutes))
        for (minutes in listOf(-1, 7, 99999)) assertEquals(1440, savedKeep(minutes))
    }
}
