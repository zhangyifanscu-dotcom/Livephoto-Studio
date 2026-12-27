package com.livephoto.studio

import kotlin.math.min

data class Clip(val startMs: Long, val endMs: Long, val coverMs: Long) {
    val durationMs get() = endMs - startMs
    fun withCover(ms: Long) = copy(coverMs = ms.coerceIn(startMs, endMs))
}

object ClipRangeMath {
    const val MIN = 500L
    const val MAX = 6000L

    fun initial(total: Long): Clip {
        require(total >= MIN) { "请选择至少 0.5 秒的视频" }
        val end = min(3000L, total)
        return Clip(0, end, end / 2)
    }

    fun left(clip: Clip, target: Long): Clip {
        val start = target.coerceIn(maxOf(0, clip.endMs - MAX), clip.endMs - MIN)
        return clip.copy(startMs = start).withCover(clip.coverMs)
    }

    fun right(clip: Clip, target: Long, total: Long): Clip {
        val end = target.coerceIn(clip.startMs + MIN, min(total, clip.startMs + MAX))
        return clip.copy(endMs = end).withCover(clip.coverMs)
    }

    fun slide(clip: Clip, newStart: Long, total: Long): Clip {
        val start = newStart.coerceIn(0, total - clip.durationMs)
        return Clip(start, start + clip.durationMs, clip.coverMs).withCover(clip.coverMs)
    }

    fun center(clip: Clip, at: Long, total: Long) = slide(clip, at - clip.durationMs / 2, total)
}
