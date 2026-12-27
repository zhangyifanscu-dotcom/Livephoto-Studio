package com.livephoto.studio

import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.RgbMatrix

@androidx.annotation.OptIn(UnstableApi::class)
internal class VideoColorFilter(filter: CoverFilter, meanLuma: Float = 128f) : RgbMatrix {
    // Canvas uses row-major RGBA + byte offsets. Media3 multiplies column-major
    // matrices by (r, g, b, 1) with SDR components in [0, 1].
    private val rgb = FloatArray(16).apply {
        val cover = CoverEffects.matrix(filter, meanLuma)
        for (row in 0..2) {
            for (column in 0..2) this[column * 4 + row] = cover[row * 5 + column]
            this[12 + row] = cover[row * 5 + 4] / 255f
        }
        this[15] = 1f
    }

    override fun getMatrix(presentationTimeUs: Long, useHdr: Boolean): FloatArray = rgb
}
