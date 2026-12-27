package com.livephoto.studio

import org.junit.Assert.*
import org.junit.Test
import kotlin.math.abs

class DimensionsTest {
    @Test fun originalKeepsOrientationAndScalesToPreset() {
        assertEquals(Dimensions(1080, 1920), Dimensions(2160, 3840).crop(Aspect.ORIGINAL, Quality.COMPAT.limit))
        assertEquals(Dimensions(1280, 720), Dimensions(1280, 720).crop(Aspect.ORIGINAL, Quality.HIGH.limit))
        assertEquals(Dimensions(1080, 1080), Dimensions(1920, 1080).crop(Aspect.SQUARE, Quality.HIGH.limit))
    }

    @Test fun cropFitsAndHasEvenEdges() {
        for (quality in Quality.entries) for (aspect in Aspect.entries) {
            for (input in listOf(Dimensions(4031, 3023), Dimensions(1080, 1920), Dimensions(7680, 4320))) {
                val result = input.crop(aspect, quality.limit)
                assertEquals(0, result.width % 2)
                assertEquals(0, result.height % 2)
                assertTrue(result.width in 2..quality.limit && result.height in 2..quality.limit)
                assertTrue(abs(result.ratio - (aspect.ratio ?: input.ratio)) < 0.002)
            }
        }
    }
}
