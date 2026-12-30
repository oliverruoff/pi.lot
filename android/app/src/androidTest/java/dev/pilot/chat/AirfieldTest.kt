package dev.pilot.chat

import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test

class AirfieldTest {
    @Test fun loopingLayersLeaveTheRunwayAndMastFixed() {
        val scene = Airfield(InstrumentationRegistry.getInstrumentation().targetContext.resources)
        val frame = Bitmap.createBitmap(941, 1672, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(frame)
        fun sample(x: Int, y: Int, w: Int, h: Int) = IntArray(w * h).also {
            frame.getPixels(it, 0, w, x, y, w, h)
        }.contentHashCode()
        fun render(n: Int): List<Int> {
            scene.draw(canvas, 941f, 1672f, n)
            return listOf(sample(773, 1150, 100, 145), sample(400, 325, 210, 100),
                sample(310, 170, 140, 180), sample(905, 1169, 14, 176), sample(250, 1460, 430, 200))
        }
        val first = render(0)
        val poses = (1..24).map { render(it) }
        assertTrue(poses.map { it[0] }.distinct().size > 18)
        assertNotEquals(first[1], poses.last()[1])
        assertNotEquals(first[2], poses.last()[2])
        assertTrue(poses.all { it.takeLast(2) == first.takeLast(2) })
        assertEquals(first, render(Airfield.FRAMES))
    }
}
