package com.livephoto.studio

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.input.pointer.changedToUpIgnoreConsumed
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import java.util.Locale
import kotlin.math.abs
import kotlin.math.min
import kotlin.math.roundToLong

fun seconds(ms: Long, decimals: Int = 1) = String.format(Locale.US, "%.${decimals}fs", ms / 1000.0)

private enum class Region { LEFT, RIGHT, BODY, OUTSIDE }

// Reserve a minimum grip width even when a few seconds occupy less than a pixel.
// Scale travel by the remaining time, so the two ends still land exactly on the bounds.
private class Track(val width: Float, val pad: Float, val clip: Clip, val total: Long) {
    val rail = (width - 2 * pad).coerceAtLeast(1f)
    private val span = (rail * clip.durationMs / total).coerceIn(min(rail, pad * 1.6f), rail)
    private val travel = rail - span
    val left = pad + travel * clip.startMs / maxOf(1L, total - clip.durationMs)
    val right = left + span
    fun region(x: Float) = when {
        x in left..right -> Region.BODY
        x in (left - pad * 1.3f)..left -> Region.LEFT
        x in right..(right + pad * 1.3f) -> Region.RIGHT
        else -> Region.OUTSIDE
    }
    fun center(x: Float) = ClipRangeMath.center(clip, ((x - pad) / rail * total).roundToLong(), total)
    fun drag(region: Region, dx: Float): Clip {
        val edgeDelta = (dx * min(total, 15_000L) / rail).roundToLong()
        return when (region) {
            Region.LEFT -> ClipRangeMath.left(clip, clip.startMs + edgeDelta)
            Region.RIGHT -> ClipRangeMath.right(clip, clip.endMs + edgeDelta, total)
            else -> ClipRangeMath.slide(clip,
                clip.startMs + (dx * (total - clip.durationMs) / maxOf(1f, travel)).roundToLong(), total)
        }
    }
}

@Composable
fun RangeTimeline(clip: Clip, total: Long, position: Long, change: (Clip, Long) -> Unit) {
    val current by rememberUpdatedState(clip)
    val onChange by rememberUpdatedState(change)
    fun action(label: String, result: Clip, end: Boolean = false) =
        CustomAccessibilityAction(label) {
            change(result, if (end) result.endMs else result.startMs)
            true
        }
    Canvas(Modifier.fillMaxWidth().height(68.dp)
        .semantics {
            contentDescription = "剪辑范围 ${seconds(clip.startMs, 2)} 至 ${seconds(clip.endMs, 2)}"
            customActions = listOf(
                action("起点提前", ClipRangeMath.left(clip, clip.startMs - 100)),
                action("起点延后", ClipRangeMath.left(clip, clip.startMs + 100)),
                action("终点提前", ClipRangeMath.right(clip, clip.endMs - 100, total), true),
                action("终点延后", ClipRangeMath.right(clip, clip.endMs + 100, total), true),
                action("前移片段", ClipRangeMath.slide(clip, clip.startMs - 500, total)),
                action("后移片段", ClipRangeMath.slide(clip, clip.startMs + 500, total))
            )
        }
        .pointerInput(total) {
            awaitEachGesture {
                val down = awaitFirstDown(requireUnconsumed = false)
                val track = Track(size.width.toFloat(), 22.dp.toPx(), current, total)
                val part = track.region(down.position.x)
                var dragging = false
                while (true) {
                    val event = awaitPointerEvent()
                    val pointer = event.changes.firstOrNull { it.id == down.id } ?: break
                    if (pointer.isConsumed || event.changes.size > 1) break
                    val delta = pointer.position - down.position
                    if (!dragging && abs(delta.y) > viewConfiguration.touchSlop && abs(delta.y) > abs(delta.x)) break
                    if (pointer.changedToUpIgnoreConsumed()) {
                        if (!dragging && part == Region.OUTSIDE) {
                            val next = track.center(pointer.position.x)
                            onChange(next, next.startMs)
                        }
                        pointer.consume()
                        break
                    }
                    if (!dragging && abs(delta.x) <= viewConfiguration.touchSlop) continue
                    dragging = true
                    pointer.consume()
                    val next = if (part == Region.OUTSIDE) track.center(pointer.position.x)
                        else track.drag(part, delta.x)
                    onChange(next, if (part == Region.RIGHT) next.endMs else next.startMs)
                }
            }
        }
    ) {
        val pad = 22.dp.toPx()
        val track = Track(size.width, pad, clip, total)
        val left = track.left
        val right = track.right
        val y = center.y
        val h = 19.dp.toPx()
        val grip = 20.dp.toPx()
        val radius = CornerRadius(10.dp.toPx())
        drawRoundRect(Color(0xFFEDEBF7), Offset(0f, y - h), Size(size.width, h * 2), radius)
        drawRoundRect(Brush.horizontalGradient(listOf(Color(0xFF6051DD), Color(0xFFA16BF6)), left, right),
            Offset(left - grip / 2, y - h), Size(right - left + grip, h * 2), radius)
        for (i in 0..44) {
            val x = pad + track.rail * i / 44
            val tick = if (i % 4 == 0) 9.dp.toPx() else 4.dp.toPx()
            drawLine(if (x in left..right) Color.White.copy(.37f) else Color(0xFFBCB6D5),
                Offset(x, y - tick), Offset(x, y + tick), 1.5.dp.toPx(), StrokeCap.Round)
        }
        val head = when {
            position < clip.startMs -> pad + (left - pad) * position / maxOf(1L, clip.startMs)
            position > clip.endMs -> right + (size.width - pad - right) *
                (position - clip.endMs) / maxOf(1L, total - clip.endMs)
            else -> left + (right - left) * (position - clip.startMs) / clip.durationMs
        }
        drawLine(Color(0xFF2D2456), Offset(head, y - h - 5.dp.toPx()), Offset(head, y + h + 5.dp.toPx()),
            2.dp.toPx(), StrokeCap.Round)
        for (x in listOf(left - grip/2, right + grip/2)) {
            drawRoundRect(Color(0xFF5036C5), Offset(x - grip/2, y - h - 5.dp.toPx()),
                Size(grip, 2 * h + 10.dp.toPx()), radius)
            drawLine(Color.White, Offset(x, y - 8.dp.toPx()), Offset(x, y + 8.dp.toPx()),
                3.dp.toPx(), StrokeCap.Round)
        }
    }
}
