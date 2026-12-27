package com.livephoto.studio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

class ClipRangeMathTest {
    private val range = Clip(4000, 7000, 5500)
    private val math = ClipRangeMath

    @Test fun handlesClampAndKeepOppositeEdge() {
        assertEquals(Clip(1000, 7000, 5500), math.left(range, -999))
        assertEquals(Clip(6500, 7000, 6500), math.left(range, 7100))
        assertEquals(Clip(4000, 4500, 4500), math.right(range, 30, 20000))
        assertEquals(Clip(4000, 10000, 5500), math.right(range, 14000, 20000))
        assertEquals(Clip(4000, 7300, 5500), math.right(range, 14000, 7300))
        assertEquals(0L, math.left(math.initial(4000), -100).startMs)
    }

    @Test fun slidingAndCentering() {
        assertEquals(Clip(0, 3000, 3000), math.slide(range, -20, 11000))
        assertEquals(Clip(8000, 11000, 8000), math.slide(range, 10000, 11000))
        assertEquals(Clip(4500, 7500, 5500), math.center(range, 6000, 11000))
        assertEquals(4000L, range.withCover(0).coverMs)
        assertEquals(7000L, range.withCover(9000).coverMs)
    }

    @Test fun shortSource() {
        assertEquals(Clip(0, 500, 250), math.initial(500))
        assertEquals(Clip(0, 3000, 1500), math.initial(12000))
    }

    @Test(expected = IllegalArgumentException::class)
    fun tooShort() { math.initial(499) }

    @Test fun mixedGesturesKeepInvariants() {
        val random = Random(42)
        for (total in listOf(500L, 501L, 2800L, 6000L, 3600000L)) {
            var c = math.initial(total)
            repeat(1000) {
                val x = random.nextLong(-1000, total + 1000)
                c = when (random.nextInt(4)) {
                    0 -> math.left(c, x)
                    1 -> math.right(c, x, total)
                    2 -> math.slide(c, x, total).also { assertEquals(c.durationMs, it.durationMs) }
                    else -> c.withCover(x)
                }
                assertTrue(c.durationMs in 500L..6000L)
                assertTrue(c.startMs >= 0 && c.endMs <= total && c.coverMs in c.startMs..c.endMs)
            }
        }
    }
}
