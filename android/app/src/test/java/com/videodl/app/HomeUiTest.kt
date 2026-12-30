package com.videodl.app

import androidx.compose.ui.unit.Density
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class HomeUiTest {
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
