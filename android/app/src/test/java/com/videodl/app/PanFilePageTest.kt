package com.videodl.app

import org.junit.Assert.assertEquals
import org.junit.Test

class PanFilePageTest {
    @Test fun pagesKeepOrderAndLastTask() {
        for (n in listOf(0, 3, 100, 101, 200, 201, 1000)) {
            val tasks = (1..n).map { PanTask("$it", "quark", "file$it", "", "", 100, 10, TaskStatus.RUNNING, "", "", 0, 0, "") }
            val pages = (0..(n - 1) / PAN_PAGE_SIZE).map { panFilePage(tasks, it) }
            assertEquals(tasks, pages.flatten())
            if (n > 0) {
                val changed = tasks.dropLast(1) + tasks.last().copy(status = TaskStatus.FAILED)
                assertEquals("$n", panFilePage(changed, 999).last().id)
                assertEquals(TaskStatus.FAILED, panFilePage(changed, 999).last().status)
            }
        }
    }
}
