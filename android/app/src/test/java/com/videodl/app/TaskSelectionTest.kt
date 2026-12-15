package com.videodl.app

import org.junit.Assert.assertEquals
import org.junit.Test

class TaskSelectionTest {
    @Test fun reparseDoesNotChangeQueuedClip() {
        val card = VideoItem(1, "test", 0)
        card.key = "first"
        card.options = listOf(QualityOpt("HD", "HD", "video", 10, 1080, 2, choice = "137+140"))
        val task = DownloadTask(1, card, 0, false, false, 1.0 to 2.0)
        card.key = "again"
        card.options = listOf(card.options.first().copy(choice = "22"))
        assertEquals("first", task.parseKey)
        assertEquals("137+140", task.option.choice)
    }
}
