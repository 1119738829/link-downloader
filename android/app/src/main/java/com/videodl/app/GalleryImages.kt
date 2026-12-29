package com.videodl.app

import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.os.Build
import java.io.File
import java.io.RandomAccessFile
import kotlin.math.roundToInt

/** 图集原图和压缩图分别保存。选压缩图时，只有平台没有提供小一档的图片才在本机编码。 */
internal fun galleryTitle(title: String, option: QualityOpt) =
    if (option.compressed) "$title [压缩图]" else title

/** 切换图片质量时保留实况的存法。之前在卡片上选的是配乐，进选图界面默认选原图。 */
internal fun galleryChoice(options: List<QualityOpt>, selected: Int, compressed: Boolean): Int {
    val mode = options.getOrNull(selected)?.save
    val photos = options.indices.filter { options[it].kind == "gallery" && options[it].save.isNotEmpty() }
    val available = photos.filter { options[it].compressed == compressed }.ifEmpty { photos }
    return available.firstOrNull { options[it].save == mode } ?: available.firstOrNull() ?: 0
}

/** 由 bridge_download 调用。一次只解码一张，编码结果先写进任务里的临时文件，由桥接层检查格式和大小。 */
internal object GalleryImages {
    private const val EDGE = 1600

    internal fun outputSize(w: Int, h: Int, compact: Boolean): Pair<Int, Int>? {
        // 先在解码头里拦截异常尺寸。动态照片原图要完整解码，内存上限比缩放时更严格。
        if (w !in 1..32768 || h !in 1..32768 || w.toLong() * h > (if (compact) 64_000_000 else 16_000_000))
            return null
        if (!compact || maxOf(w, h) <= EDGE) return w to h
        val scale = EDGE.toDouble() / maxOf(w, h)
        return (w * scale).roundToInt().coerceAtLeast(1) to (h * scale).roundToInt().coerceAtLeast(1)
    }

    /** 部分系统只把 APNG、HEIF 序列当成第一帧，也可能忽略 JPEG 后面附着的视频。遇到这些文件保留原件。 */
    internal fun safeContainer(file: File): Boolean = RandomAccessFile(file, "r").use { input ->
        val size = input.length()
        if (size !in 8L..(64L shl 20)) return false
        val first = input.readInt()
        val second = input.readInt()
        when {
            first ushr 8 == 0xffd8ff -> {
                input.seek(size - 2)
                input.readUnsignedShort() == 0xffd9
            }
            first == 0x89504e47.toInt() && second == 0x0d0a1a0a -> staticPng(input, size)
            first == 0x52494646 && size >= 21 && Integer.reverseBytes(second) + 8L == size &&
                input.readInt() == 0x57454250 -> when (input.readInt()) { // RIFF / WEBP
                0x56503820, 0x5650384c -> true // VP8 / VP8L
                0x56503858 -> input.readInt() == 0x0a000000 && input.readUnsignedByte() and 0x0a == 0 // VP8X：动画、EXIF
                else -> false
            }
            second == 0x66747970 && first in 16..4096 && first <= size && first % 4 == 0 -> { // ftyp
                val brands = ByteArray(first - 8).also(input::readFully).toString(Charsets.ISO_8859_1).chunked(4)
                brands.any { it in setOf("avif", "heic", "heix") } &&
                    brands.none { it in setOf("avis", "msf1", "hevc", "hevx", "hevs") }
            }
            else -> false // GIF 和无法确认的格式
        }
    }

    private fun staticPng(input: RandomAccessFile, size: Long): Boolean {
        // 方向信息可能放在最后一段 IDAT 之后。只读块头和位深，不把元数据或像素读进内存。
        var pixels = false
        repeat(1024) {
            if (input.filePointer + 12 > size) return false
            val length = input.readInt()
            val type = input.readInt()
            val next = input.filePointer + length + 4
            if (length < 0 || next > size) return false
            if (it == 0) {
                if (type != 0x49484452 || length != 13) return false // IHDR
                input.seek(input.filePointer + 8)
                if (input.readUnsignedByte() > 8) return false // 转成 WebP 会丢失更高的位深
            }
            if (type == 0x6163544c || type == 0x65584966) return false // acTL、eXIf（旧系统可能忽略方向）
            if (type == 0x49444154) pixels = true // IDAT
            if (type == 0x49454e44) return pixels && length == 0 && next == size // IEND
            input.seek(next)
        }
        return false
    }

    @JvmStatic
    @Synchronized
    @Suppress("DEPRECATION") // Android 10 的 WEBP 质量小于 100 时即为有损编码
    fun encode(src: String, dest: String, jpeg: Boolean, compact: Boolean): Boolean {
        val file = File(src)
        return try {
            if (!safeContainer(file)) return false
            // ImageDecoder 按 EXIF 方向解码，缩小的图片不需要保留方向标签。
            val bitmap = ImageDecoder.decodeBitmap(ImageDecoder.createSource(file)) { decoder, info, _ ->
                require(!info.isAnimated && info.colorSpace?.isWideGamut != true)
                val (w, h) = requireNotNull(outputSize(info.size.width, info.size.height, compact))
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                decoder.setTargetSize(w, h)
            }
            try {
                // WebP 保留透明度。相册的动态照片只接受 JPEG，透明图保留图片与视频两份。
                if (jpeg && bitmap.hasAlpha() || Build.VERSION.SDK_INT >= 34 && bitmap.hasGainmap()) return false
                val format = when {
                    jpeg -> Bitmap.CompressFormat.JPEG
                    Build.VERSION.SDK_INT >= 30 -> Bitmap.CompressFormat.WEBP_LOSSY
                    else -> Bitmap.CompressFormat.WEBP
                }
                File(dest).outputStream().buffered().use { bitmap.compress(format, if (compact) 82 else 95, it) }
            } finally {
                bitmap.recycle()
            }
        } catch (_: Exception) {
            false
        } catch (_: OutOfMemoryError) {
            false
        }
    }
}
