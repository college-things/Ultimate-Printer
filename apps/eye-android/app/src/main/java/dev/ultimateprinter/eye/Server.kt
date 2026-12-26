package dev.ultimateprinter.eye

import java.io.BufferedOutputStream
import java.io.DataInputStream
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.Executors
import org.json.JSONException
import org.json.JSONObject

const val PORT = 8765
private const val LARGEST = 8_000_000

/** Says why a request cannot be served; the text goes to the caller as it is. */
class EyeException(val code: Int, message: String) : Exception(message)

/** The whole HTTP API. Bound to 127.0.0.1: only adb (by cable or Wireless debugging) and this phone can reach it. */
class Server(private val camera: Camera, private val plotter: Plotter, private val status: () -> JSONObject) {
    private val pool = Executors.newCachedThreadPool()

    fun start() {
        val socket = ServerSocket(PORT, 16, InetAddress.getByName("127.0.0.1"))
        Thread({
            while (true) {
                val client = socket.accept()
                pool.execute { client.use { runCatching { serve(it) } } }
            }
        }, "server").start()
    }

    private fun serve(client: Socket) {
        client.soTimeout = 10_000
        client.tcpNoDelay = true
        val out = BufferedOutputStream(client.getOutputStream(), 1 shl 16)
        val input = client.getInputStream()
        val head = readHead(input) ?: return
        val (method, path) = head[0].split(' ').let { it[0] to it.getOrElse(1) { "/" }.substringBefore('?') }
        // A web page open on this phone could reach the port through a made-up host name; its Host gives it away.
        val host = head.firstOrNull { it.startsWith("host:", true) }?.substringAfter(':')?.trim()?.substringBefore(':')
        val fromPage = head.any { it.startsWith("origin:", true) }
        try {
            if (fromPage || (host != "127.0.0.1" && host != "localhost")) throw EyeException(403, "local callers only")
            when ("$method $path") {
                "GET /status" -> json(out, 200, status())
                "GET /still.jpg" -> {
                    val still = camera.still()
                    reply(out, 200, "image/jpeg", still.jpeg, still.facts)
                }
                "GET /preview.mjpg" -> preview(out)
                "POST /lock" -> { camera.lock(); json(out, 200, status()) }
                "POST /relight" -> { camera.relight(); json(out, 200, status()) }
                "POST /torch/on" -> { camera.light(true); json(out, 200, status()) }
                "POST /torch/off" -> { camera.light(false); json(out, 200, status()) }
                "POST /plotter" -> json(out, 200, plotter.handle(body(input, head)))
                "POST /unlock" -> { camera.unlock(); json(out, 200, status()) }
                else -> throw EyeException(404, "no such request: $method $path")
            }
        } catch (e: EyeException) {
            json(out, e.code, JSONObject().put("error", e.message).put("in_front", camera.inFront))
        } catch (e: PlotterException) {
            json(out, 409, JSONObject().put("error", e.message))
        } catch (e: JSONException) {
            json(out, 400, JSONObject().put("error", "not a request: ${e.message}"))
        }
    }

    /** All of it or nothing: half a program must not be written. */
    private fun body(input: InputStream, head: List<String>): JSONObject {
        val size = head.firstOrNull { it.startsWith("content-length:", true) }?.substringAfter(':')?.trim()?.toIntOrNull() ?: 0
        if (size !in 1..LARGEST) throw EyeException(413, "the program is empty or too long")
        val bytes = ByteArray(size)
        try { DataInputStream(input).readFully(bytes) } catch (e: EOFException) { throw EyeException(400, "the program did not arrive whole: send it again") }
        return JSONObject(bytes.decodeToString())
    }

    private fun readHead(input: InputStream): List<String>? {
        val text = StringBuilder()
        while (!text.endsWith("\r\n\r\n")) {
            val byte = input.read()
            if (byte < 0 || text.length > 8192) return null
            text.append(byte.toChar())
        }
        return text.trim().split("\r\n")
    }

    private fun json(out: BufferedOutputStream, code: Int, body: JSONObject) =
        reply(out, code, "application/json", body.toString().toByteArray())

    private fun reply(out: BufferedOutputStream, code: Int, type: String, body: ByteArray, extra: Map<String, String> = emptyMap()) {
        val head = StringBuilder("HTTP/1.1 $code ${if (code == 200) "OK" else "Error"}\r\n")
        head.append("Content-Type: $type\r\nContent-Length: ${body.size}\r\nCache-Control: no-store\r\nConnection: close\r\n")
        extra.forEach { (name, value) -> head.append("$name: $value\r\n") }
        out.write(head.append("\r\n").toString().toByteArray())
        out.write(body)
        out.flush()
    }

    private fun preview(out: BufferedOutputStream) {
        camera.watch().use { view ->
            var frame = view.next()                     // before the header, so a camera that is off is a plain error
            out.write(("HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=frame\r\n" +
                "Cache-Control: no-store\r\nConnection: close\r\n\r\n").toByteArray())
            try {
                while (true) {
                    out.write("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ${frame.size}\r\n\r\n".toByteArray())
                    out.write(frame)
                    out.write("\r\n".toByteArray())
                    out.flush()
                    frame = view.next()
                }
            } catch (_: EyeException) {                 // the app went to the background: end the stream
            } catch (_: IOException) {                  // the viewer left
            }
        }
    }
}
