package com.videodl.app

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.ByteBuffer
import java.util.concurrent.CancellationException

class PhotoMovieTest {
    @Test fun keepsShapeWithoutUpscaling() {
        fun fit(w: Int, h: Int) = PhotoMovie.fit(w, h, 1920, 1080)
        assertEquals(1920 to 1080, fit(3840, 2160))
        assertEquals(1080 to 1920, fit(2160, 3840))
        assertEquals(810 to 1440, fit(810, 1440))
        assertEquals(1080 to 1440, fit(3000, 4000))
        assertEquals(1080 to 1080, fit(3000, 3000))
        assertEquals(117 to 47, fit(117, 47))
        assertEquals(1 to 1920, fit(1, 4999))
        assertEquals(1920 to 320, fit(12000, 2000))
    }

    @Test fun lastFrameEndsOnAudioBoundary() {
        for (length in listOf(23_220L, 249_999L, 500_001L, 1_000_000L, 31_575_168L, 7_200_000_000L)) {
            val clock = PhotoMovie.Timeline(length)
            assertEquals(0L, clock.at(0))
            assertEquals(length, clock.at(clock.frames))
            assertTrue(clock.frames >= 2)
            for (i in 1L..clock.frames) {
                val step = clock.at(i) - clock.at(i - 1)
                assertTrue(step in 1..250_000L)
                assertTrue(step - clock.at(1L) in 0..1L)
            }
        }
    }

    @Test fun convertedPictureKeepsLumaAndChromaOrder() {
        val row = intArrayOf(0x000000, 0x000000, 0xffffff, 0xffffff, 0xff0000, 0xff0000, 0x0000ff, 0x0000ff)
        val bytes = PhotoMovie.yuv420(row + row, 8, 2) { false }.map { it.toInt() and 255 }
        val luma = listOf(16, 16, 235, 235, 82, 82, 41, 41)
        assertEquals(luma + luma + listOf(128, 128, 90, 240, 128, 128, 240, 110), bytes)
        // 红绿蓝加白平均后恰好是中性灰。采第一点当色度会让小字边缘发红。
        val mixed = intArrayOf(0xff0000, 0x00ff00, 0x0000ff, 0xffffff)
        assertEquals(listOf(128, 128), PhotoMovie.yuv420(mixed, 2, 2) { false }.takeLast(2).map { it.toInt() and 255 })
    }

    @Test fun planarAndInterleavedCodecBuffersKeepPadding() {
        val src = byteArrayOf(1, 2, 3, 4, 5, 6, 7, 8)
        val tight = ByteBuffer.allocate(4)
        PhotoMovie.putPlane(tight, 2, 1, src, 4, 2, 2)
        assertArrayEquals(byteArrayOf(5, 6, 7, 8), tight.array())
        val padded = ByteBuffer.allocate(8)
        padded.position(1)
        PhotoMovie.putPlane(padded, 4, 1, src, 0, 2, 2)
        assertArrayEquals(byteArrayOf(0, 1, 2, 0, 0, 3, 4, 0), padded.array())
        val uv = ByteBuffer.allocate(11)
        uv.position(1)
        PhotoMovie.putPlane(uv, 6, 2, src, 0, 2, 2)
        uv.position(2)
        PhotoMovie.putPlane(uv, 6, 2, src, 4, 2, 2)
        assertArrayEquals(byteArrayOf(0, 1, 5, 2, 6, 0, 0, 3, 7, 4, 8), uv.array())
    }

    @Test fun cancellationStopsEarlyAndKeepsExistingFiles() {
        var rows = 0
        assertThrows(CancellationException::class.java) {
            PhotoMovie.yuv420(IntArray(64), 8, 8) { ++rows == 2 }
        }
        assertEquals(2, rows)
        val old = File.createTempFile("photo-movie", ".mp4")
        try {
            old.writeText("保留成品")
            assertThrows(CancellationException::class.java) {
                PhotoMovie.make(old, old, old, { true }) { error("取消时不应报告完成") }
            }
            assertThrows(IllegalStateException::class.java) {
                PhotoMovie.make(old, old, old, { false }) { error("不应覆盖文件") }
            }
            assertEquals("保留成品", old.readText())
        } finally {
            old.delete()
        }
    }
}
