package com.livephoto.studio

import android.graphics.*
import android.text.TextPaint
import android.text.TextUtils
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

enum class CoverFilter(val title: String) {
    NONE("原图"), VIVID("鲜明通透"), FUJI("富士 NC"), KODAK("柯达金 200"),
    MONO("银盐黑白"), WARM("日落暖阳")
}

enum class CoverFrame(val title: String) {
    NONE("无相框"), POLAROID("拍立得"), FILM("35mm 胶片"), MINIMAL("极简画廊")
}

data class FrameLayout(
    val outW: Int, val outH: Int, val innerX: Int, val innerY: Int, val innerW: Int, val innerH: Int
) {
    val scaleX get() = innerW.toFloat() / outW
    val scaleY get() = innerH.toFloat() / outH
    val translateX get() = (2 * innerX + innerW - outW).toFloat() / outW
    // Canvas measures from the top. GL measures up from the centre.
    val translateY get() = (outH - 2 * innerY - innerH).toFloat() / outH

    fun window() = Rect(innerX, innerY, innerX + innerW, innerY + innerH)

    // Some H.264 encoders round the canvas to multiples of 8 or 16, or downscale
    // to a supported size. Absorb any rounding in the mat, never stretch the image.
    internal fun fitEncoder(width: Int, height: Int): FrameLayout {
        if (width == outW && height == outH) return this
        require(width >= 8 && height >= 8 && width % 2 == 0 && height % 2 == 0)
        val scale = min(width.toFloat() / outW, height.toFloat() / outH)
        fun evenInset(pixels: Float) = max(1, (pixels / 2).roundToInt()) * 2
        val x = evenInset((width - innerW * scale) / 2)
        val extraY = (height - outH * scale) / 2
        val y = evenInset(extraY + innerY * scale)
        val bottom = evenInset(extraY + (outH - innerH - innerY) * scale)
        return FrameLayout(width, height, x, y, width - 2 * x, height - y - bottom)
    }
}

fun computeFrameLayout(innerW: Int, innerH: Int, frame: CoverFrame): FrameLayout {
    require(innerW > 0 && innerH > 0)
    val w = innerW + innerW % 2
    val h = innerH + innerH % 2
    val short = min(w, h)
    // Align both edges of the cutout with 4:2:0 chroma samples.
    fun inset(fraction: Float) = max(1, (short * fraction / 2).roundToInt()) * 2
    val margin = when (frame) {
        CoverFrame.NONE -> 0
        CoverFrame.POLAROID -> inset(.047f)
        CoverFrame.FILM, CoverFrame.MINIMAL -> inset(.078f)
    }
    val bottom = if (frame == CoverFrame.POLAROID) max(margin + 2, inset(.19f)) else margin
    return FrameLayout(w + 2 * margin, h + margin + bottom, margin, margin, w, h)
}

internal fun frameLabel(frame: CoverFrame, caption: String, date: LocalDate): String =
    if (frame == CoverFrame.POLAROID && caption.isBlank())
        date.format(DateTimeFormatter.ofPattern("yyyy年M月d日"))
    else caption

object CoverEffects {
    // Pillow uses Rec. 601 luma for desaturation and the image mean for contrast.
    internal fun matrix(filter: CoverFilter, mean: Float = 128f): FloatArray {
        fun tone(saturation: Float, low: IntArray, high: IntArray): FloatArray {
            val luma = floatArrayOf(.299f, .587f, .114f)
            val m = FloatArray(20)
            for (i in 0..2) {
                val gain = (high[i] - low[i]) / 255f
                for (j in 0..2) {
                    m[i * 5 + j] = gain * (luma[j] * (1 - saturation) + if (i == j) saturation else 0f)
                }
                m[i * 5 + 4] = low[i].toFloat()
            }
            m[18] = 1f
            return m
        }
        return when (filter) {
            CoverFilter.NONE -> tone(1f, IntArray(3), IntArray(3) { 255 })
            CoverFilter.VIVID -> tone(1.30f, IntArray(3) { -12 }, IntArray(3) { 272 })
            CoverFilter.FUJI -> tone(.84f, intArrayOf(9,17,23), intArrayOf(243,255,248))
            CoverFilter.KODAK -> tone(1.15f, intArrayOf(17,8,2), intArrayOf(268,253,224))
            CoverFilter.WARM -> tone(1.05f, intArrayOf(24,5,8), intArrayOf(282,241,209))
            CoverFilter.MONO -> tone(0f, IntArray(3), IntArray(3) { 255 }).apply {
                for (i in 0..2) {
                    for (j in 0..2) this[i * 5 + j] *= 1.18f
                    this[i * 5 + 4] = -.18f * mean
                }
            }
        }
    }

    internal fun filterMean(filter: CoverFilter, bitmap: Bitmap): Float {
        if (filter != CoverFilter.MONO) return 128f
        val row = IntArray(bitmap.width)
        var sum = 0L
        for (y in 0 until bitmap.height) {
            bitmap.getPixels(row, 0, row.size, 0, y, row.size, 1)
            for (pixel in row) {
                sum += Color.red(pixel) * 299 + Color.green(pixel) * 587 + Color.blue(pixel) * 114
            }
        }
        return sum.toFloat() / bitmap.width / bitmap.height / 1000f
    }

    // The source is already oriented, flattened and fitted to the paired movie.
    // Keep it immutable so the preview can reuse it on every caption keystroke.
    fun render(
        source: Bitmap, filter: CoverFilter, frame: CoverFrame, caption: String, durationMs: Long,
        mean: Float = filterMean(filter, source),
        layout: FrameLayout = computeFrameLayout(source.width, source.height, frame)
    ): Bitmap {
        val output = renderFrameOverlayBitmap(layout, frame, caption, durationMs)
        val paint = Paint(Paint.FILTER_BITMAP_FLAG)
        if (filter != CoverFilter.NONE) {
            paint.colorFilter = ColorMatrixColorFilter(matrix(filter, mean))
        }
        Canvas(output).drawBitmap(source, null, layout.window(), paint)
        return output
    }

    fun renderFrameOverlayBitmap(
        layout: FrameLayout, frame: CoverFrame, caption: String, durationMs: Long
    ): Bitmap {
        val (w, h, margin) = layout
        val output = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        if (frame == CoverFrame.NONE) return output
        val inner = layout.window()
        val short = min(layout.innerW, layout.innerH)
        val bottom = h - inner.bottom
        val film = frame == CoverFrame.FILM
        val canvas = Canvas(output)
        // The new bitmap starts transparent. Even antialiased text must stay outside the window.
        canvas.clipOutRect(inner)
        canvas.drawColor(if (film) 0xff191817.toInt() else Color.WHITE)
        val label = frameLabel(frame, caption, LocalDate.now()).trim().replace(Regex("\\s+"), " ").take(80)
        if (film) {
            val railHeight = inner.top
            val holes = max(4, (w / (railHeight * 1.23f)).roundToInt())
            val rx = max(1f, railHeight * .28f)
            val ry = max(1f, railHeight * .19f)
            val rail = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xfffaf9f6.toInt() }
            val rails = floatArrayOf(railHeight / 2f, h - bottom / 2f)
            for (i in 0 until holes) {
                val x = (i + .5f) * w / holes
                for (y in rails) {
                    canvas.drawRoundRect(x - rx, y - ry, x + rx, y + ry, ry / 3, ry / 3, rail)
                }
            }
            rail.color = 0xffeca450.toInt()
            canvas.drawPath(Path().apply {
                moveTo(margin * .25f, inner.top.toFloat())
                lineTo(margin * .75f, inner.top.toFloat())
                lineTo(margin * .5f, inner.top + rx)
                close()
            }, rail)
            canvas.translate(w - margin / 2f, h / 2f)
            canvas.rotate(90f)
            canvas.label(label.ifEmpty { "35 MM" }, inner.height().toFloat(), margin * .44f, rail.color)
        } else {
            canvas.translate(w / 2f, h - bottom / 2f)
            if (frame == CoverFrame.POLAROID) canvas.label(label, w.toFloat(), short * .055f, 0xff39363f.toInt())
            else canvas.label(label.ifEmpty { "LIVE · ${seconds(durationMs)}" },
                w.toFloat(), short * .032f, 0xff726d79.toInt())
        }
        return output
    }

    private fun Canvas.label(text: String, width: Float, size: Float, color: Int) {
        if (text.isEmpty()) return
        val paint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = size
            this.color = color
            textAlign = Paint.Align.CENTER
        }
        val line = TextUtils.ellipsize(text, paint, width * .78f, TextUtils.TruncateAt.END).toString()
        val bounds = Rect()
        paint.getTextBounds(line, 0, line.length, bounds)
        drawText(line, 0f, -bounds.exactCenterY(), paint)
    }
}
