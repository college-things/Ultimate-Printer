package dev.ultimateprinter.eye

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCaptureSession.CaptureCallback
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CameraMetadata
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.CaptureResult
import android.hardware.camera2.TotalCaptureResult
import android.hardware.camera2.params.ColorSpaceTransform
import android.hardware.camera2.params.OutputConfiguration
import android.hardware.camera2.params.RggbChannelVector
import android.hardware.camera2.params.SessionConfiguration
import android.media.Image
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.view.Surface
import java.io.ByteArrayOutputStream
import java.io.Closeable
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

private const val REST_AFTER_MS = 30_000L           // the sensor sleeps this long after the last request
private const val FRAME_NS = 100_000_000L           // 10 frames a second is plenty and keeps the phone cool
private const val CREEP_MS = 1500L                 // measured: the picture shifts by 0.7 px in the first second after a lock
private const val LONGEST_NS = 300_000_000L         // the machine stands still for a photo: longer light rather than grain
private const val HUM_NS = 10_000_000L              // mains light flickers at 100 Hz
private const val PREVIEW_W = 1280
private const val PREVIEW_H = 960

class Still(val jpeg: ByteArray, val facts: Map<String, String>)

/** What `lock` found, as plain numbers. Sent with every request, so it also survives the camera being closed. */
class Held(
    val focus: Float, val exposureNs: Long, val iso: Int,
    val gains: RggbChannelVector, val transform: ColorSpaceTransform,
)

/**
 * The main back camera at 1x. One session with three outputs: the screen, small frames for viewers, full-size stills.
 * The picture never moves on its own: no optical or video stabilisation, zoom always 1.
 */
class Camera(context: Context) {
    private val manager = context.getSystemService(CameraManager::class.java)
    private val id = manager.cameraIdList.first {
        manager.getCameraCharacteristics(it)[CameraCharacteristics.LENS_FACING] == CameraMetadata.LENS_FACING_BACK
    }
    private val facts = manager.getCameraCharacteristics(id)
    private val turn = facts[CameraCharacteristics.SENSOR_ORIENTATION] ?: 90
    private val size = facts[CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP]!!
        .getOutputSizes(ImageFormat.JPEG).maxBy { it.width * it.height }
    private val slowest = facts[CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES]!!
        .minWith(compareBy({ it.upper }, { it.lower }))

    // The file is always upright for the phone held in portrait, whichever way the phone hangs.
    val width = if (turn % 180 == 90) size.height else size.width
    val height = if (turn % 180 == 90) size.width else size.height

    private val handler = Handler(HandlerThread("camera").apply { start() }.looper)
    private val encoder = Handler(HandlerThread("encoder").apply { start() }.looper)

    private val oneAtATime = ReentrantLock()        // still, lock and unlock never overlap
    private val monitor = Object()                  // guards and announces everything below
    private var owner: Any? = null
    private var screen: Surface? = null
    private var device: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    private var stills: ImageReader? = null
    private var small: ImageReader? = null
    private var generation = 0                      // tells callbacks of a camera already closed from the present one
    private var running = false
    private var frames = 0                          // finished since the last change of settings
    private var last: TotalCaptureResult? = null
    private var viewers = 0
    private var wantedUntil = 0L
    private var picture: ByteArray? = null
    private var pictureNumber = 0L
    private var due = 0L
    private var focusing = false
    private var keep: Float? = null                 // the focus to stay at while only the light is measured anew
    private var steadyFrom = 0L                     // when the lens has stopped creeping

    @Volatile var held: Held? = null
        private set
    /** The lamp beside the lens. It burns only while the sensor runs, and is forgotten when the sensor goes to rest. */
    @Volatile var torch = false
        private set
    @Volatile var trouble: String? = null
        private set
    @Volatile var inFront = false
        private set

    val state get() = synchronized(monitor) {
        when { session == null -> "closed"; running -> "running"; else -> "resting" }
    }
    val watching get() = synchronized(monitor) { viewers }
    val lastResult: CaptureResult? get() = synchronized(monitor) { last }

    init { handler.postDelayed(::tick, 1000) }

    // ---- opening and closing, called by the activity

    @SuppressLint("MissingPermission")              // the activity asks before it calls this
    fun open(by: Any, surface: Surface) = synchronized(monitor) {
        shut()
        owner = by
        screen = surface
        inFront = true
        trouble = null
        wantedUntil = SystemClock.elapsedRealtime() + REST_AFTER_MS
        val mine = generation
        try {
            manager.openCamera(id, handler::post, object : CameraDevice.StateCallback() {
                override fun onOpened(camera: CameraDevice) = begin(camera, mine)
                override fun onDisconnected(camera: CameraDevice) = lost(camera, mine, "another app took the camera")
                override fun onError(camera: CameraDevice, error: Int) = lost(camera, mine, "camera error $error")
            })
        } catch (e: Exception) {
            trouble = "the camera did not open: ${e.message}"
        }
    }

    /** Android may tear the old window down after the new one is up: only the one that opened the camera closes it. */
    fun close(by: Any) = synchronized(monitor) {
        if (by !== owner) return@synchronized
        inFront = false
        shut()
    }

    fun refuse(reason: String) { trouble = reason }

    private fun shut() = synchronized(monitor) {
        generation++
        running = false
        torch = false
        session = null
        device?.close(); device = null
        stills?.close(); stills = null
        small?.close(); small = null
        monitor.notifyAll()
    }

    private fun lost(camera: CameraDevice, from: Int, reason: String) = synchronized(monitor) {
        camera.close()
        if (from == generation) { trouble = reason; shut() }
    }

    private fun begin(camera: CameraDevice, from: Int): Unit = synchronized(monitor) {
        if (from != generation) { camera.close(); return }
        device = camera
        steadyFrom = SystemClock.elapsedRealtime() + CREEP_MS
        stills = ImageReader.newInstance(size.width, size.height, ImageFormat.JPEG, 2)
        small = ImageReader.newInstance(PREVIEW_W, PREVIEW_H, ImageFormat.YUV_420_888, 3).apply {
            setOnImageAvailableListener({ reader -> runCatching { reader.acquireLatestImage()?.use(::encode) } }, encoder)
        }
        val outputs = listOf(screen!!, small!!.surface, stills!!.surface).map { OutputConfiguration(it) }
        camera.createCaptureSession(SessionConfiguration(SessionConfiguration.SESSION_REGULAR, outputs, handler::post,
            object : CameraCaptureSession.StateCallback() {
                override fun onConfigured(ready: CameraCaptureSession) = synchronized(monitor) {
                    if (from == generation) { session = ready; run() }
                    monitor.notifyAll()
                }
                override fun onConfigureFailed(failed: CameraCaptureSession) = lost(camera, from, "the camera refused its outputs")
            }))
    }

    // ---- running and resting

    private fun tick() {
        synchronized(monitor) {
            if (running && viewers == 0 && SystemClock.elapsedRealtime() > wantedUntil && !oneAtATime.isLocked) {
                runCatching { session?.stopRepeating() }
                running = false
                torch = false
            }
        }
        handler.postDelayed(::tick, 1000)
    }

    /** Sends the present settings to the sensor and starts counting frames again. */
    private fun run() = synchronized(monitor) {
        val session = session ?: return@synchronized
        val request = request(CameraDevice.TEMPLATE_PREVIEW)
        request.addTarget(screen!!)
        if (viewers > 0) request.addTarget(small!!.surface)
        frames = 0
        last = null
        try {
            session.setRepeatingRequest(request.build(), Watcher(generation), handler)
            running = true
        } catch (e: Exception) {
            trouble = "the camera stopped: ${e.message}"
            shut()
        }
    }

    private inner class Watcher(val from: Int) : CaptureCallback() {
        override fun onCaptureCompleted(session: CameraCaptureSession, request: CaptureRequest, result: TotalCaptureResult) =
            synchronized(monitor) {
                if (from == generation) { frames++; last = result; monitor.notifyAll() }
            }
    }

    /** Wakes the sensor if it rests. Throws when there is no camera to wake. */
    fun wake() = synchronized(monitor) {
        val until = SystemClock.elapsedRealtime() + 4000
        while (session == null) {
            if (!inFront) throw EyeException(503, "the app is not in front")
            trouble?.let { throw EyeException(503, it) }
            val left = until - SystemClock.elapsedRealtime()
            if (left <= 0) throw EyeException(503, "the camera is not ready")
            monitor.wait(left)
        }
        wantedUntil = SystemClock.elapsedRealtime() + REST_AFTER_MS
        if (!running) run()
    }

    private fun request(template: Int): CaptureRequest.Builder = device!!.createCaptureRequest(template).apply {
        set(CaptureRequest.CONTROL_ZOOM_RATIO, 1f)
        set(CaptureRequest.LENS_OPTICAL_STABILIZATION_MODE, CameraMetadata.LENS_OPTICAL_STABILIZATION_MODE_OFF)
        set(CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE, CameraMetadata.CONTROL_VIDEO_STABILIZATION_MODE_OFF)
        set(CaptureRequest.FLASH_MODE, if (torch) CameraMetadata.FLASH_MODE_TORCH else CameraMetadata.FLASH_MODE_OFF)
        val now = held
        if (now == null) {
            val stay = keep
            if (stay != null) {
                set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_OFF)
                set(CaptureRequest.LENS_FOCUS_DISTANCE, stay)
            } else {
                set(CaptureRequest.CONTROL_AF_MODE, if (focusing) CameraMetadata.CONTROL_AF_MODE_AUTO
                    else CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_PICTURE)
            }
            set(CaptureRequest.CONTROL_AE_MODE, CameraMetadata.CONTROL_AE_MODE_ON)
            set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, slowest)
            set(CaptureRequest.CONTROL_AWB_MODE, CameraMetadata.CONTROL_AWB_MODE_AUTO)
        } else {                                    // numbers, not the "lock" flags: those are lost when the camera closes
            set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_OFF)
            set(CaptureRequest.LENS_FOCUS_DISTANCE, now.focus)
            set(CaptureRequest.CONTROL_AE_MODE, CameraMetadata.CONTROL_AE_MODE_OFF)
            set(CaptureRequest.SENSOR_EXPOSURE_TIME, now.exposureNs)
            set(CaptureRequest.SENSOR_SENSITIVITY, now.iso)
            set(CaptureRequest.SENSOR_FRAME_DURATION, maxOf(FRAME_NS, now.exposureNs))
            set(CaptureRequest.CONTROL_AWB_MODE, CameraMetadata.CONTROL_AWB_MODE_OFF)
            set(CaptureRequest.COLOR_CORRECTION_MODE, CameraMetadata.COLOR_CORRECTION_MODE_TRANSFORM_MATRIX)
            set(CaptureRequest.COLOR_CORRECTION_GAINS, now.gains)
            set(CaptureRequest.COLOR_CORRECTION_TRANSFORM, now.transform)
        }
    }

    /** Waits until a finished frame satisfies `good`; false when it takes too long. */
    private fun settle(limitMs: Long, good: (TotalCaptureResult) -> Boolean): Boolean = synchronized(monitor) {
        val until = SystemClock.elapsedRealtime() + limitMs
        while (true) {
            if (session == null) throw EyeException(503, trouble ?: "the app is not in front")
            last?.let { if (frames >= 4 && good(it)) return true }
            val left = until - SystemClock.elapsedRealtime()
            if (left <= 0) return false
            monitor.wait(left)
        }
        @Suppress("UNREACHABLE_CODE") false
    }

    /** The lens still creeps a little after it reports that it stands. */
    private fun outlastCreep() {
        val left = steadyFrom - SystemClock.elapsedRealtime()
        if (left > 0) Thread.sleep(left)
    }

    private fun atRest(result: CaptureResult) =
        result[CaptureResult.LENS_STATE] != CameraMetadata.LENS_STATE_MOVING

    /** Frames still on their way from the fixed settings come first, up to a second of them in the dark, and say nothing. */
    private fun lit(result: CaptureResult) =
        result[CaptureResult.CONTROL_AE_MODE] != CameraMetadata.CONTROL_AE_MODE_OFF &&
            result[CaptureResult.CONTROL_AE_STATE] != CameraMetadata.CONTROL_AE_STATE_INACTIVE &&
            result[CaptureResult.CONTROL_AE_STATE] != CameraMetadata.CONTROL_AE_STATE_SEARCHING &&
            result[CaptureResult.CONTROL_AWB_STATE] != CameraMetadata.CONTROL_AWB_STATE_SEARCHING

    // ---- what the API offers

    /** Measures the light once more and leaves the focus where it is: the focus sets the scale of the picture. */
    fun relight() = oneAtATime.withLock {
        val before = held ?: throw EyeException(409, "nothing is locked yet")
        keep = before.focus
        held = null
        try {
            wake()
            run()
            settle(4000) { atRest(it) && lit(it) }
            held = hold(synchronized(monitor) { last } ?: throw EyeException(503, "the camera gave no frame"), before.focus)
        } catch (e: EyeException) {
            held = before
            throw e
        } finally {
            keep = null
            run()
        }
    }

    /** Lamp on or off. Settings that are held were measured in the other light, so the light is measured again. */
    fun light(on: Boolean) = oneAtATime.withLock {
        if (on && facts[CameraCharacteristics.FLASH_INFO_AVAILABLE] != true) throw EyeException(501, "this phone has no lamp")
        wake()
        if (torch == on) return@withLock
        torch = on
        run()
        try {
            if (held != null) relight()
        } catch (e: EyeException) {
            torch = false
            run()
            throw e
        }
    }

    /** What the automatic exposure found, for fixed settings. Its digital brightening is not in the exposure and the ISO;
     *  a scene that stands still can have longer light instead, and only what is left over is made up by the ISO. */
    private fun hold(seen: CaptureResult, focus: Float): Held {
        val iso = seen[CaptureResult.SENSOR_SENSITIVITY]!!
        val exposure = seen[CaptureResult.SENSOR_EXPOSURE_TIME]!!
        val boost = (seen[CaptureResult.CONTROL_POST_RAW_SENSITIVITY_BOOST] ?: 100) / 100.0
        val range = facts[CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE]!!
        val light = exposure * boost * iso
        val longer = if (boost <= 1.01) exposure
            else maxOf(exposure, minOf(LONGEST_NS, (exposure * boost).toLong()) / HUM_NS * HUM_NS)
        return Held(focus, longer, (light / longer).toInt().coerceIn(range.lower, range.upper),
            seen[CaptureResult.COLOR_CORRECTION_GAINS]!!, seen[CaptureResult.COLOR_CORRECTION_TRANSFORM]!!)
    }

    fun lock() = oneAtATime.withLock {
        val before = held
        held = null
        focusing = true
        try {
            wake()
            run()
            settle(3000, ::lit)
            var sharp = false
            for (attempt in 1..2) {
                synchronized(monitor) {
                    val session = session ?: throw EyeException(503, "the app is not in front")
                    val trigger = request(CameraDevice.TEMPLATE_PREVIEW)
                    trigger.addTarget(screen!!)
                    trigger.set(CaptureRequest.CONTROL_AF_TRIGGER, CameraMetadata.CONTROL_AF_TRIGGER_START)
                    session.capture(trigger.build(), Watcher(generation), handler)
                    frames = 0
                }
                settle(5000) {
                    val af = it[CaptureResult.CONTROL_AF_STATE]
                    sharp = af == CameraMetadata.CONTROL_AF_STATE_FOCUSED_LOCKED
                    sharp || af == CameraMetadata.CONTROL_AF_STATE_NOT_FOCUSED_LOCKED
                }
                if (sharp) break
            }
            if (!sharp) throw EyeException(409, "nothing sharp to focus on: put a page under the camera, with light")
            settle(3000) { atRest(it) && lit(it) }
            val seen = synchronized(monitor) { last } ?: throw EyeException(503, "the camera gave no frame")
            held = hold(seen, seen[CaptureResult.LENS_FOCUS_DISTANCE] ?: throw EyeException(500, "the lens does not say where it is"))
            focusing = false
            run()
            steadyFrom = SystemClock.elapsedRealtime() + CREEP_MS
            settle(6000, ::atRest)                   // four frames, and each may take 0.3 s
            outlastCreep()
        } catch (e: EyeException) {
            held = before
            throw e
        } finally {
            focusing = false
            if (held == null || held === before) run()
        }
    }

    fun unlock() = oneAtATime.withLock {
        held = null
        synchronized(monitor) { if (running) run() }
    }

    fun still(): Still = oneAtATime.withLock {
        wake()
        if (held != null) outlastCreep()
        val ok = settle(6000) {
            atRest(it) && (held != null || (lit(it) && it[CaptureResult.CONTROL_AF_STATE] in SETTLED))
        }
        if (!ok && held != null) throw EyeException(503, "the lens did not come to rest")
        val bytes = CompletableFuture<ByteArray>()
        val result = CompletableFuture<TotalCaptureResult>()
        synchronized(monitor) {
            val session = session ?: throw EyeException(503, "the app is not in front")
            val reader = stills!!
            generateSequence { reader.acquireNextImage() }.forEach { it.close() }     // one left by a request that timed out
            reader.setOnImageAvailableListener({ from ->
                from.acquireNextImage()?.use { image ->
                    val buffer = image.planes[0].buffer
                    bytes.complete(ByteArray(buffer.remaining()).also(buffer::get))
                }
            }, encoder)
            val request = request(CameraDevice.TEMPLATE_STILL_CAPTURE)
            request.addTarget(reader.surface)
            request.set(CaptureRequest.JPEG_QUALITY, 95)
            request.set(CaptureRequest.JPEG_ORIENTATION, turn)
            session.capture(request.build(), object : CaptureCallback() {
                override fun onCaptureCompleted(s: CameraCaptureSession, r: CaptureRequest, done: TotalCaptureResult) {
                    result.complete(done)
                }
                override fun onCaptureFailed(s: CameraCaptureSession, r: CaptureRequest, f: android.hardware.camera2.CaptureFailure) {
                    result.completeExceptionally(EyeException(503, "the camera dropped the photo"))
                }
            }, handler)
        }
        try {
            val done = result.get(8, TimeUnit.SECONDS)
            val jpeg = bytes.get(8, TimeUnit.SECONDS)
            synchronized(monitor) { wantedUntil = SystemClock.elapsedRealtime() + REST_AFTER_MS }
            Still(jpeg, mapOf(
                "X-Lens-Position" to "${done[CaptureResult.LENS_FOCUS_DISTANCE]}",
                "X-Exposure-Ms" to "${(done[CaptureResult.SENSOR_EXPOSURE_TIME] ?: 0) / 1e6}",
                "X-Iso" to "${done[CaptureResult.SENSOR_SENSITIVITY]}",
                "X-Zoom" to "${done[CaptureResult.CONTROL_ZOOM_RATIO]}",
                "X-Focus-Locked" to "${held != null}"))
        } catch (e: TimeoutException) {
            throw EyeException(503, "the camera took no photo in 8 s")
        } catch (e: java.util.concurrent.ExecutionException) {
            throw e.cause as? EyeException ?: EyeException(500, "${e.cause}")
        }
    }

    // ---- small frames for viewers

    inner class View : Closeable {
        private var seen = synchronized(monitor) { pictureNumber }

        fun next(): ByteArray = synchronized(monitor) {
            val until = SystemClock.elapsedRealtime() + 4000
            while (pictureNumber == seen) {
                if (session == null) throw EyeException(503, trouble ?: "the app is not in front")
                val left = until - SystemClock.elapsedRealtime()
                if (left <= 0) throw EyeException(503, "the camera gives no frames")
                monitor.wait(left)
            }
            seen = pictureNumber
            picture!!
        }

        override fun close() = synchronized(monitor) {
            viewers--
            wantedUntil = SystemClock.elapsedRealtime() + REST_AFTER_MS
            if (viewers == 0 && running) run()      // without viewers no small frames are made
        }
    }

    fun watch(): View {
        wake()
        return synchronized(monitor) {
            viewers++
            if (viewers == 1) run()
            View()
        }
    }

    private fun encode(image: Image) {
        val now = SystemClock.elapsedRealtime()
        if (now < due - 10) return                  // 10 a second on average, also from a sensor running at 15
        due = maxOf(due + 100, now)
        val nv21 = turned(image)
        val out = ByteArrayOutputStream(300_000)
        val (w, h) = if (turn % 180 == 90) image.height to image.width else image.width to image.height
        YuvImage(nv21, ImageFormat.NV21, w, h, null).compressToJpeg(Rect(0, 0, w, h), 80, out)
        synchronized(monitor) {
            picture = out.toByteArray()
            pictureNumber++
            monitor.notifyAll()
        }
    }

    /** The frame as NV21, turned like the stills so both show the bed the same way round. */
    private fun turned(image: Image): ByteArray {
        val w = image.width
        val h = image.height
        val out = ByteArray(w * h * 3 / 2)
        copyTurned(image.planes[0], w, h, out, 0, 1)
        copyTurned(image.planes[2], w / 2, h / 2, out, w * h, 2)
        copyTurned(image.planes[1], w / 2, h / 2, out, w * h + 1, 2)
        return out
    }

    private fun copyTurned(plane: Image.Plane, w: Int, h: Int, out: ByteArray, start: Int, step: Int) {
        val source = ByteArray(plane.buffer.remaining()).also { plane.buffer.get(it) }
        val row = plane.rowStride
        val pixel = plane.pixelStride
        var at = start
        val (columns, rows) = if (turn % 180 == 90) h to w else w to h
        for (y in 0 until rows) for (x in 0 until columns) {
            val index = when (turn) {
                90 -> (h - 1 - x) * row + y * pixel
                180 -> (h - 1 - y) * row + (w - 1 - x) * pixel
                270 -> x * row + (w - 1 - y) * pixel
                else -> y * row + x * pixel
            }
            out[at] = source[index]
            at += step
        }
    }

    private companion object {
        val SETTLED = setOf(CameraMetadata.CONTROL_AF_STATE_PASSIVE_FOCUSED, CameraMetadata.CONTROL_AF_STATE_PASSIVE_UNFOCUSED,
            CameraMetadata.CONTROL_AF_STATE_FOCUSED_LOCKED, CameraMetadata.CONTROL_AF_STATE_NOT_FOCUSED_LOCKED)
    }
}
