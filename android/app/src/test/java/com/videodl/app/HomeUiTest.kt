package com.videodl.app

import androidx.compose.ui.unit.Density
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class HomeUiTest {
    @Test fun helpSearchRanksTitlesAndShowsTheLineThatMatched() {
        val first = HelpEntry("初次使用", "读我\n" + "长".repeat(300) + "**Pixiv** 作品\n其他")
        val direct = HelpEntry("Pixiv 插画", "正文")
        val groups = listOf("用法" to listOf(first), "问题" to listOf(direct))
        assertEquals(groups, searchHelp(groups, "　 "))
        val hits = searchHelp(groups, "piXiV").flatMap { it.second }
        assertEquals(listOf(direct.title, first.title), hits.map { it.title })
        assertTrue(hits.first().preview.isEmpty())
        val snippet = hits.last().preview
        assertTrue(snippet.length < 100 && "Pixiv 作品" in snippet && "**" !in snippet)
        assertEquals(first.text, hits.last().text)
        assertEquals(listOf(hits.last()), searchHelp(groups, "初次　Pixiv").single().second)
        assertTrue(searchHelp(groups, "Pixiv 没有命中").isEmpty())
        val sentence = "网盘、Telegram、从网页里找的视频和 Pixiv 私密收藏需要重新打开。"
        val example = first.copy(text = "前文。${sentence}下文。")
        val result = searchHelp(listOf("用法" to listOf(example)), "Pixiv")
        assertEquals(sentence, result.single().second.single().preview)
    }

    private fun offsets(height: Int, heading: Int, action: Int = 0): List<Int> {
        val sizes = if (action == 0) intArrayOf(heading) else intArrayOf(heading, action)
        val positions = IntArray(sizes.size)
        with(HomeGreetingArrangement) {
            with(Density(1f)) { arrange(height, sizes, positions) }
        }
        return positions.toList()
    }

    @Test fun greetingDoesNotJumpWhenSavedResultsArrive() {
        for (heading in listOf(104, 144, 204)) {
            val loading = offsets(630, heading)
            for (action in listOf(62, 80, 102)) {
                val ready = offsets(630, heading, action)
                assertEquals(loading.first(), ready.first())
                assertEquals(ready.first() + heading, ready.last())
                assertTrue(ready.last() + action <= 630)
            }
        }
    }

    @Test fun shortWindowKeepsGreetingAboveReturnAction() {
        assertEquals(listOf(0, 172), offsets(262, 172, 90))
    }
}
