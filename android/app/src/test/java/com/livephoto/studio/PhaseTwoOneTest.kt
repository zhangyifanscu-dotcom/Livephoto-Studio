package com.livephoto.studio

import java.time.LocalDate
import org.junit.Assert.*
import org.junit.Test

class PhaseTwoOneTest {
    private val frames = listOf(CoverFrame.POLAROID, CoverFrame.FILM, CoverFrame.MINIMAL)

    @Test fun frameExtendsAroundAnEvenUncroppedWindow() {
        for (frame in frames) {
            for ((w, h) in listOf(1920 to 1080, 721 to 1281, 1000 to 1000, 2 to 2)) {
                val layout = computeFrameLayout(w, h, frame)
                with(layout) {
                    assertTrue(listOf(outW, outH, innerX, innerY, innerW, innerH).all { it > 0 && it % 2 == 0 })
                    assertTrue(innerW in w..w + 1 && innerH in h..h + 1)
                    assertEquals(innerX, outW - innerX - innerW)
                    val bottom = outH - innerY - innerH
                    if (frame == CoverFrame.POLAROID) assertTrue(bottom > innerY)
                    else assertEquals(innerY, bottom)
                }
            }
        }
        assertEquals(FrameLayout(1280, 720, 0, 0, 1280, 720), computeFrameLayout(1280, 720, CoverFrame.NONE))
    }

    @Test fun polaroidGlCentreMovesUpAndScaleMatchesWindowExactly() {
        val layout = computeFrameLayout(1080, 1920, CoverFrame.POLAROID)
        with(layout) {
            assertEquals(0f, translateX, 0f)
            assertTrue(translateY > 0f)
            assertEquals(1080f / outW, scaleX, 0f)
            assertEquals(1920f / outH, scaleY, 0f)
            assertEquals((outH - innerH - 2 * innerY).toFloat() / outH, translateY, 0f)
        }
    }

    @Test fun glViewportAndMatrixMapAllFourEdgesToCanvasPixels() {
        for (frame in CoverFrame.entries) {
            for (layout in listOf(computeFrameLayout(1080, 1920, frame), computeFrameLayout(3840, 2160, frame))) {
                val placement = FramePlacement(layout)
                val viewport = placement.configure(layout.innerW, layout.innerH)
                assertEquals(layout.outW, viewport.width)
                assertEquals(layout.outH, viewport.height)
                val m = placement.getGlMatrixArray(0)
                fun canvasX(x: Float) = (1 + m[0] * x + m[12]) * viewport.width / 2
                fun canvasY(y: Float) = (1 - m[5] * y - m[13]) * viewport.height / 2
                assertEquals(layout.innerX.toFloat(), canvasX(-1f), .001f)
                assertEquals(layout.innerY.toFloat(), canvasY(1f), .001f)
                assertEquals((layout.innerX + layout.innerW).toFloat(), canvasX(1f), .001f)
                assertEquals((layout.innerY + layout.innerH).toFloat(), canvasY(-1f), .001f)
            }
        }
    }

    @Test fun videoSurfaceRespectsQualityAndReverseLimits() {
        for (size in listOf(Dimensions(4031, 3023), Dimensions(1080, 1920), Dimensions(7680, 4320))) {
            for (limit in listOf(1080, 1920, 2560, 3840)) for (aspect in Aspect.entries) {
                val original = size.crop(aspect, limit)
                val plain = size.videoLayout(aspect, limit, CoverFrame.NONE)
                assertEquals(original, Dimensions(plain.outW, plain.outH))
                for (frame in frames) {
                    val layout = size.videoLayout(aspect, limit, frame)
                    assertTrue(layout.outW <= limit && layout.outH <= limit)
                    assertEquals(aspect.ratio ?: size.ratio, layout.innerW.toFloat() / layout.innerH, .004f)
                    // Rebuilding the still from the cropped source must yield the very same mat.
                    assertEquals(layout, computeFrameLayout(layout.innerW, layout.innerH, frame))
                }
            }
        }
    }

    @Test fun encoderRoundingAndDownscalingKeepTheWindowCentredAndEven() {
        for (frame in frames) {
            val layout = computeFrameLayout(1080, 1920, frame)
            assertSame(layout, layout.fitEncoder(layout.outW, layout.outH))
            for (divisor in 16..32 step 16) {
                val w = (layout.outW / divisor) * 16
                val h = (layout.outH / divisor) * 16
                val adjusted = layout.fitEncoder(w, h)
                assertEquals(w, adjusted.outW)
                assertEquals(h, adjusted.outH)
                assertEquals(0f, adjusted.translateX, 0f)
                assertEquals(frame == CoverFrame.POLAROID, adjusted.translateY > 0)
                assertEquals(1080f / 1920, adjusted.innerW.toFloat() / adjusted.innerH, .004f)
                assertEquals(0, adjusted.innerX % 2)
                assertEquals(0, adjusted.innerY % 2)
                assertEquals(0, adjusted.innerH % 2)
            }
        }
    }

    @Test fun allSixGlFiltersMatchCanvasIncludingNormalizedOffsets() {
        assertEquals(6, CoverFilter.entries.size)
        val samples = listOf(intArrayOf(0, 0, 0), intArrayOf(255, 255, 255), intArrayOf(21, 134, 201),
            intArrayOf(255, 0, 0), intArrayOf(0, 255, 0), intArrayOf(0, 0, 255))
        for (filter in CoverFilter.entries) {
            val effect = VideoColorFilter(filter, 91f)
            val m = effect.getMatrix(0, false)
            assertEquals(16, m.size)
            assertSame(m, effect.getMatrix(1_500_000, false))
            assertTrue(m.all { it.isFinite() })
            assertArrayEquals(floatArrayOf(0f, 0f, 0f, 1f), FloatArray(4) { m[it * 4 + 3] }, 0f)
            val still = CoverEffects.matrix(filter, 91f)
            for (pixel in samples) for (row in 0..2) {
                var expected = still[row * 5 + 4]
                var actual = m[12 + row]
                for (c in 0..2) {
                    expected += still[row * 5 + c] * pixel[c]
                    actual += m[c * 4 + row] * (pixel[c] / 255f)
                }
                assertEquals(filter.name, expected, actual * 255f, .001f)
            }
        }
    }

    @Test fun monoUsesEqualOutputRowsAndTheCoverContrastPivot() {
        val m = VideoColorFilter(CoverFilter.MONO, 100f).getMatrix(0, false)
        for (column in 0..3) {
            val offset = column * 4
            assertEquals(m[offset], m[offset + 1], 0f)
            assertEquals(m[offset], m[offset + 2], 0f)
        }
        assertEquals(.299f * 1.18f, m[0], .00001f)
        assertEquals(-18f / 255f, m[12], .00001f)
    }

    @Test fun polaroidUsesExportDateOnlyForBlankCaptions() {
        val date = LocalDate.of(2026, 12, 28)
        assertEquals("2026年12月28日", frameLabel(CoverFrame.POLAROID, "  ", date))
        assertEquals("旅行", frameLabel(CoverFrame.POLAROID, "旅行", date))
        assertEquals("", frameLabel(CoverFrame.MINIMAL, "", date))
    }
}
