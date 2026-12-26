package dev.ultimateprinter.eye

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.usb.UsbConstants
import android.hardware.usb.UsbDevice
import android.hardware.usb.UsbDeviceConnection
import android.hardware.usb.UsbEndpoint
import android.hardware.usb.UsbManager
import android.hardware.usb.UsbRequest
import java.io.IOException
import java.nio.ByteBuffer
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

private const val FTDI = 0x0403
private const val WCH = 0x1a86

/** The USB chip on the plotter's board, at 115200 baud, 8 bits, no parity: an FT232R, as on our MKS Gen, or a CH340, as on
 *  its copies. The numbers are those of usb-serial-for-android. */
class Wire(private val line: UsbDeviceConnection, private val device: UsbDevice, private val gone: (Port) -> Unit) : Port {
    private val lines = LinkedBlockingQueue<String>()
    private val input: UsbEndpoint
    private val output: UsbEndpoint
    @Volatile private var dead = false
    private val header = if (device.vendorId == FTDI) 2 else 0     // an FT232R begins every packet with two bytes about its pins

    init {
        val face = device.getInterface(device.interfaceCount - 1)
        if (!line.claimInterface(face, true)) throw IOException("the plotter's USB port is taken")
        val ends = List(face.endpointCount) { face.getEndpoint(it) }.filter { it.type == UsbConstants.USB_ENDPOINT_XFER_BULK }
        input = ends.first { it.direction == UsbConstants.USB_DIR_IN }
        output = ends.first { it.direction == UsbConstants.USB_DIR_OUT }
        if (device.vendorId == FTDI) ftdi() else ch340()
        Thread(::listen, "plotter").start()
    }

    private fun ftdi() {
        set(0, 0, 1)                                        // reset
        set(2, 0, 1)                                        // no flow control
        set(3, 26, 0)                                       // 3 MHz / 26 = 115385
        set(4, 8, 1)                                        // 8 bits
        set(1, 0x0303, 1)                                   // DTR and RTS, as a computer does: the board starts anew
    }

    private fun ch340() {
        get(0x5f, 0)
        set(0xa1, 0, 0)
        baud()
        get(0x95, 0x2518)
        set(0x9a, 0x2518, 0xc3)                             // receive, send, 8 bits
        get(0x95, 0x0706)
        set(0xa1, 0x501f, 0xd90a)
        baud()
        set(0x9a, 0x2727, 0)                                // no flow control
        set(0xa4, 0x60.inv() and 0xffff, 0)                 // DTR and RTS, as above
    }

    private fun set(request: Int, value: Int, index: Int) {
        if (line.controlTransfer(0x40, request, value, index, null, 0, 2000) < 0) throw IOException("the plotter's USB chip does not answer")
    }

    private fun get(request: Int, value: Int) {
        if (line.controlTransfer(0xc0, request, value, 0, ByteArray(2), 2, 2000) < 0) throw IOException("the plotter's USB chip does not answer")
    }

    private fun baud() {
        val factor = 0x10000 - 1_532_620_800 / 115_200
        set(0x9a, 0x1312, (factor and 0xff00) or 0x83)      // 0x80: hand over at once, not when the buffer is full
        set(0x9a, 0x0f2c, factor and 0xff)
    }

    /** Several requests wait at the chip at once: bulkTransfer with a time limit may lose what comes as it runs out. */
    private fun listen() {
        val requests = List(4) { UsbRequest().apply { initialize(line, input); clientData = ByteBuffer.allocate(input.maxPacketSize) } }
        val text = StringBuilder()
        try {
            requests.forEach { it.queue(it.clientData as ByteBuffer) }
            while (!dead) {
                val done = line.requestWait() ?: break
                val got = done.clientData as ByteBuffer
                got.flip()
                val empty = !got.hasRemaining()
                got.position(minOf(header, got.limit()))
                if (empty && line.controlTransfer(0x80, 0, 0, 0, ByteArray(2), 2, 200) < 0) break
                while (got.hasRemaining()) when (val c = (got.get().toInt() and 0xff).toChar()) {
                    '\n' -> { if (text.isNotEmpty()) lines.put(text.toString()); text.clear() }
                    '\r' -> {}
                    else -> if (text.length < 200) text.append(c)
                }
                got.clear()
                if (!done.queue(got)) break
            }
        } catch (_: Exception) {                            // the connection was closed under it
        }
        requests.forEach { runCatching { it.close() } }
        runCatching { line.close() }
        dead = true
        gone(this)
    }

    /** Lets go by what the board says while it starts. */
    fun settle() { Thread.sleep(2500); lines.clear() }

    override fun write(text: String) {
        val bytes = text.toByteArray(Charsets.US_ASCII)
        var at = 0
        while (at < bytes.size) {
            val sent = if (dead) -1 else line.bulkTransfer(output, bytes, at, bytes.size - at, 2000)
            if (sent <= 0) throw IOException("the plotter's cable is out")
            at += sent
        }
    }

    override fun readLine(): String? = lines.poll(100, TimeUnit.MILLISECONDS) ?: if (dead) throw IOException("the plotter's cable is out") else null

    /** The connection itself is closed by the thread that listens on it. */
    override fun close() { dead = true; runCatching { line.releaseInterface(device.getInterface(device.interfaceCount - 1)) } }
}

/** Finds the plotter on the phone's USB port, asks for leave to use it, and hands it to [plotter]. */
class Cable(private val app: Context, private val plotter: Plotter) {
    private val usb = app.getSystemService(UsbManager::class.java)
    private var known: String? = null                       // the device already asked about or opened
    private var open: Port? = null
    @Volatile var trouble: String? = null
        private set

    init {
        app.registerReceiver(object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) { if (find() == null) lost() }
        }, IntentFilter(UsbManager.ACTION_USB_DEVICE_DETACHED), Context.RECEIVER_NOT_EXPORTED)
    }

    private fun find() = usb.deviceList.values.firstOrNull { it.vendorId == FTDI && it.productId == 0x6001 || it.vendorId == WCH && it.productId == 0x7523 }

    @Synchronized private fun lost() { known = null; trouble = null; open?.let { plotter.pullOut(it) }; open = null }

    /** Called every second while the screen is on. Says whether the plotter is there. */
    @Synchronized fun look(): Boolean {
        val device = find() ?: return false
        if (!usb.hasPermission(device)) {
            if (known != device.deviceName) {
                known = device.deviceName
                val back = Intent("dev.ultimateprinter.eye.USB").setPackage(app.packageName)
                usb.requestPermission(device, PendingIntent.getBroadcast(app, 0, back, PendingIntent.FLAG_MUTABLE))
            }
            trouble = "allow the plotter's USB"
            return true
        }
        if (open != null || trouble == OPENING) return true
        trouble = OPENING
        Thread({
            try {
                val line = usb.openDevice(device) ?: throw IOException("the plotter's USB port did not open")
                val port = try { Wire(line, device) { old -> dropped(old) } } catch (e: Exception) { line.close(); throw e }
                port.settle()
                synchronized(this) { if (find() != null) { open = port; plotter.plugIn(port) } else port.close(); trouble = null }
            } catch (e: Exception) {
                trouble = e.message                         // tried again in a second
            }
        }, "plug").start()
        return true
    }

    @Synchronized private fun dropped(old: Port) { plotter.pullOut(old); if (open === old) open = null }

    private companion object { const val OPENING = "opening the plotter" }
}
