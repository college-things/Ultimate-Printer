package dev.ultimateprinter.eye

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.hardware.camera2.CaptureResult
import android.os.BatteryManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.view.Gravity
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Lives as long as the process: the lock, the STOP count and the server outlast the screen being rebuilt. */
object Eye {
    lateinit var camera: Camera
        private set
    lateinit var cable: Cable
        private set
    private lateinit var app: Context
    private val lamp by lazy { app.getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "eye:page") }

    /** The processor stays awake for as long as a page is written, whatever the screen does. */
    val plotter = Plotter { on -> if (on) lamp.acquire(6 * 3_600_000L) else if (lamp.isHeld) lamp.release() }

    private val born = SystemClock.elapsedRealtime()

    fun start(context: Context) {
        if (::camera.isInitialized) return
        app = context.applicationContext
        camera = Camera(app)
        cable = Cable(app, plotter)
        Server(camera, plotter, ::status).start()
    }

    private val store get() = app.getSharedPreferences("eye", Context.MODE_PRIVATE)

    // Kept on the phone, so a press is not forgotten if the app dies before the Mac asks.
    val stops get() = store.getInt("stops", 0)

    @Synchronized fun stop() { plotter.halt(); store.edit().putInt("stops", stops + 1).commit() }

    fun status(): JSONObject {
        val battery = app.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        fun battery(name: String) = battery?.getIntExtra(name, -1) ?: -1
        val seen = camera.lastResult
        val held = camera.held
        val gains = held?.gains ?: seen?.get(CaptureResult.COLOR_CORRECTION_GAINS)
        val exposure = held?.exposureNs ?: seen?.get(CaptureResult.SENSOR_EXPOSURE_TIME)
        return JSONObject()
            .put("app", "eye-android")
            .put("version", BuildConfig.VERSION_NAME)
            .put("uptime_s", (SystemClock.elapsedRealtime() - born) / 1000)
            .put("in_front", camera.inFront)
            .put("camera_ready", camera.state != "closed")
            .put("camera", camera.state)
            .put("trouble", camera.trouble ?: JSONObject.NULL)
            .put("focus_locked", held != null)
            .put("lens_position", (seen?.get(CaptureResult.LENS_FOCUS_DISTANCE) ?: held?.focus)?.toDouble() ?: JSONObject.NULL)
            .put("lens_unit", "dioptres")
            .put("exposure_locked", held != null)
            .put("exposure_ms", exposure?.let { it / 1e6 } ?: JSONObject.NULL)
            .put("iso", held?.iso ?: seen?.get(CaptureResult.SENSOR_SENSITIVITY) ?: JSONObject.NULL)
            .put("white_balance_locked", held != null)
            .put("white_balance_gains", gains?.let {
                JSONArray(listOf(it.red, it.greenEven, it.greenOdd, it.blue).map { g -> g.toDouble() })
            } ?: JSONObject.NULL)
            .put("torch", camera.torch)
            .put("zoom", (seen?.get(CaptureResult.CONTROL_ZOOM_RATIO) ?: 1f).toDouble())
            .put("image_width", camera.width)
            .put("image_height", camera.height)
            .put("viewers", camera.watching)
            .put("battery_percent", battery(BatteryManager.EXTRA_LEVEL) * 100 / maxOf(1, battery(BatteryManager.EXTRA_SCALE)))
            .put("plugged_in", battery(BatteryManager.EXTRA_PLUGGED) > 0)
            .put("temperature_c", battery(BatteryManager.EXTRA_TEMPERATURE) / 10.0)
            .put("thermal_state", THERMAL.getOrElse(app.getSystemService(PowerManager::class.java).currentThermalStatus) { "unknown" })
            .put("stop_pressed", stops)
            .put("plotter", cable.trouble ?: plotter.words() ?: JSONObject.NULL)
    }

    private val THERMAL = listOf("none", "light", "moderate", "severe", "critical", "emergency", "shutdown")
}

class MainActivity : Activity(), SurfaceHolder.Callback {
    private lateinit var state: TextView
    private lateinit var stop: Button
    private lateinit var picture: SurfaceView
    private var surfaceReady = false
    private var resumed = false
    private val main = Handler(Looper.getMainLooper())
    private val refresh = object : Runnable {
        override fun run() { plug(); describe(); main.postDelayed(this, 1000) }
    }

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        Eye.start(this)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        picture = object : SurfaceView(this) {
            override fun onMeasure(w: Int, h: Int) {
                val wide = MeasureSpec.getSize(w)
                setMeasuredDimension(wide, wide * 4 / 3)
            }
        }
        picture.holder.setFixedSize(1280, 960)
        picture.holder.addCallback(this)
        picture.setOnClickListener { Thread { runCatching { Eye.camera.wake() } }.start() }

        state = TextView(this).apply {
            setTextColor(Color.LTGRAY)
            textSize = 14f
            setPadding(32, 16, 32, 16)
        }
        stop = Button(this).apply {
            setTextColor(Color.WHITE)
            textSize = 64f
            typeface = Typeface.DEFAULT_BOLD
            background = GradientDrawable().apply { setColor(Color.rgb(200, 24, 24)); cornerRadius = 48f }
            setOnClickListener { Eye.stop(); describe() }
        }
        val page = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            fitsSystemWindows = true
            setBackgroundColor(Color.BLACK)
            addView(picture)
            addView(state, LinearLayout.LayoutParams(-1, -2))
            addView(stop, LinearLayout.LayoutParams(-1, 0, 1f).apply { setMargins(32, 8, 32, 32) })
        }
        setContentView(page)
        if (!allowed()) requestPermissions(arrayOf(Manifest.permission.CAMERA), 1)
    }

    private fun allowed() = checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

    private var kept = false

    private fun plug() {
        val there = Eye.cable.look()
        if (there == kept) return
        // Only from the front may this service start, which is where the app is when the plotter is plugged in.
        val service = Intent(this, Keep::class.java)
        if (there) kept = runCatching { startForegroundService(service) }.isSuccess
        else { stopService(service); kept = false }
    }

    private fun describe() {
        val s = Eye.status()
        val lens = s.optDouble("lens_position", Double.NaN)
        state.text = buildString {
            append(s.opt("trouble").takeIf { it != JSONObject.NULL } ?: "camera ${s["camera"]}")
            append(if (s.getBoolean("focus_locked")) "  ·  LOCKED" else "  ·  auto")
            if (!lens.isNaN()) append(" %.2f dpt".format(lens))
            append("  ·  viewers ${s["viewers"]}  ·  ${s["battery_percent"]}%  ${s["temperature_c"]}°C")
            if (!s.isNull("plotter")) append("\nplotter: ${s["plotter"]}")
        }
        stop.text = if (Eye.stops == 0) "STOP" else "STOP\n${Eye.stops}"
        glow(if (Eye.camera.state == "running") 0.2f else 0.03f)
    }

    /**
     * A USB hub gives 500 mA, less than this phone uses with its screen lit, so while the camera rests the screen is only
     * just bright enough to find STOP. Only this window: the phone's own brightness is left alone.
     */
    private fun glow(level: Float) {
        if (window.attributes.screenBrightness == level) return
        window.attributes = window.attributes.apply { screenBrightness = level }
    }

    private fun openIfReady() {
        if (!resumed || !surfaceReady) return
        if (allowed()) Eye.camera.open(this, picture.holder.surface) else Eye.camera.refuse("the camera permission is missing")
    }

    override fun onResume() { super.onResume(); resumed = true; openIfReady(); main.post(refresh) }

    override fun onPause() {
        super.onPause()
        resumed = false
        main.removeCallbacks(refresh)
        Eye.camera.close(this)
    }

    override fun onRequestPermissionsResult(code: Int, names: Array<String>, results: IntArray) = openIfReady()

    override fun surfaceCreated(holder: SurfaceHolder) {}

    override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) {
        if (width != 1280 || surfaceReady) return           // the first call can come before the fixed size takes hold
        surfaceReady = true
        openIfReady()
    }

    override fun surfaceDestroyed(holder: SurfaceHolder) { surfaceReady = false; Eye.camera.close(this) }
}
