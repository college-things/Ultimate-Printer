import com.sun.net.httpserver.HttpServer
import dev.ultimateprinter.eye.Plotter
import dev.ultimateprinter.eye.Port
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.Executors
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import org.json.JSONObject

/** Bench <port to answer on> <port of the made-up board>. A POST to /halt is a tap on STOP. */
fun main(given: Array<String>) {
    val plotter = Plotter()
    val wire = Socket("127.0.0.1", given[1].toInt()).apply { tcpNoDelay = true }
    val lines = LinkedBlockingQueue<String>()
    var dead = false
    val port = object : Port {
        override fun write(text: String) { if (dead) throw IOException("out"); wire.getOutputStream().write(text.toByteArray()) }
        override fun readLine() = lines.poll(100, TimeUnit.MILLISECONDS) ?: if (dead) throw IOException("out") else null
        override fun close() = wire.close()
    }
    plotter.plugIn(port)
    Thread {
        runCatching { wire.getInputStream().bufferedReader().forEachLine { lines.put(it) } }
        dead = true
        plotter.pullOut(port)
    }.start()
    HttpServer.create(InetSocketAddress("127.0.0.1", given[0].toInt()), 0).apply {
        executor = Executors.newCachedThreadPool()
        createContext("/plotter") { call ->
            val ask = JSONObject(call.requestBody.readBytes().decodeToString())
            val (code, reply) = try { 200 to plotter.handle(ask) } catch (e: Exception) { 409 to JSONObject().put("error", e.message) }
            val body = reply.toString().toByteArray()
            call.sendResponseHeaders(code, body.size.toLong())
            call.responseBody.use { it.write(body) }
        }
        createContext("/halt") { call -> plotter.halt(); call.sendResponseHeaders(204, -1); call.close() }
        start()
    }
}
