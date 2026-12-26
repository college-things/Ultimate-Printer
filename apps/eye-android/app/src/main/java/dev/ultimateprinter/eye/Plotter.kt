package dev.ultimateprinter.eye

import java.io.IOException
import org.json.JSONArray
import org.json.JSONObject

// Nothing in this file knows of Android: the bench module runs it on a computer against a made-up board.

interface Port {
    /** Both throw IOException once the cable is out. */
    fun write(text: String)
    /** One line without its end, or null when none came within a tenth of a second or so. */
    fun readLine(): String?
    fun close()
}

open class PlotterException(message: String) : Exception(message)
class Stopped(message: String) : PlotterException(message)

/** The computer's side of the serial line, as in writemachine/legacy.py: numbered lines, five on the way at once, a damaged
 *  one sent again, the pen lifted after a stop or an error. */
class Link(private val port: Port, private val replyTimeout: Double = 150.0) {
    var penUp = "G1 Z3.00 F600"
    @Volatile var repeats = 0
        private set

    private val waiting = ArrayDeque<String>()
    private var first = 1L                      // the number of the line that is answered next
    private var last = -1L                      // the one last asked for
    private var stuck = 0
    private var merged = false                  // two lines reached the board as one
    private var asked = false                   // the board was asked which line it waits for

    /** One command, and what came back before its `ok`. */
    fun send(line: String): List<String> {
        port.write(line + "\n")
        val replies = mutableListOf<String>()
        val started = now()
        while (true) {
            val text = port.readLine()
            if (text == null) {
                if (now() - started > replyTimeout) throw PlotterException("no answer to: $line")
            } else if (text == "ok") {
                replies.firstOrNull { it.startsWith("error:") }?.let { fail(line, it) }
                return replies
            } else replies += text
        }
    }

    /** Runs a program. On an error or a stop the pen is lifted first. */
    fun stream(lines: List<String>, progress: (Int) -> Unit, stop: () -> Boolean) {
        waiting.clear(); first = 1; last = -1; stuck = 0; merged = false; asked = false; repeats = 0
        try {
            if (version() < 2_001) throw PlotterException("the plotter's board needs firmware 2.1 or newer")
            val height = Regex("Z(\\S+)").find(penUp)?.groupValues?.get(1) ?: throw PlotterException("no height to lift the pen to")
            send("M810 Z$height S4")            // should this side go silent, the board lifts the pen itself
            countFromZero()
            for ((index, line) in lines.withIndex()) {
                check(stop)
                progress(index)
                if (line.startsWith("; pause")) {
                    while (waiting.isNotEmpty() || asked) answer(stop)
                    send("M400")
                    val until = now() + (line.removePrefix("; pause").trim().toDoubleOrNull() ?: 0.0)
                    while (now() < until) { check(stop); Thread.sleep(20) }
                    continue
                }
                if (line.isEmpty() || line[0] == ';') continue
                while (waiting.size >= WINDOW || asked) answer(stop)
                put(first + waiting.size, line)
                waiting += line
            }
            while (waiting.isNotEmpty() || asked) answer(stop)
            send("M400")
            send("M810 S0")
        } catch (e: Exception) {
            runCatching {
                breakOff()
                send("M108")                    // after its own button the board refuses every move until it is told to go on
                send("G90")                     // the height to lift to is not a distance
                send(penUp)
                send("M810 S0")
            }
            throw e
        }
    }

    private fun now() = System.nanoTime() / 1e9
    private fun check(stop: () -> Boolean) { if (stop()) throw Stopped("stopped") }
    private fun put(number: Long, line: String) = port.write(numbered(number, line) + "\n")

    private fun fail(line: String, said: String): Nothing {
        if ("stopped by button" in said) throw Stopped("stopped with the plotter's button")
        throw PlotterException("$line -> $said")
    }

    /** 2.1 is 2001. */
    private fun version() = send("M115").firstNotNullOfOrNull { Regex("FIRMWARE_VERSION:(\\d+)\\.(\\d+)").find(it) }
        ?.let { it.groupValues[1].toInt() * 1000 + it.groupValues[2].toInt() } ?: 0

    private fun countFromZero() {
        repeat(20) {
            put(0, "M400")
            val started = now()
            while (now() - started < 5) {
                val text = port.readLine() ?: continue
                if (text == "ok") return
                if (text.startsWith("resend:")) break
                if (text.startsWith("error:")) fail("M400", text)
            }
        }
        throw PlotterException(BAD_LINE)
    }

    private fun heard(): String? {
        val text = port.readLine() ?: return null
        if ("Incoming line too long" in text) { merged = true; return null }
        if (merged && text == "ok") { merged = false; return null }
        if (text.startsWith("error:")) fail(waiting.firstOrNull() ?: "nothing", text)
        return text
    }

    private fun taken() {
        if (waiting.isEmpty()) throw PlotterException("the plotter answers more lines than it was sent")
        waiting.removeFirst()
        first++
    }

    private fun wanted(text: String?): Long? = text?.takeIf { it.startsWith("resend:") }?.substring(7)
        ?.takeIf { it.isNotEmpty() && it.all(Char::isDigit) }?.toLongOrNull()?.coerceAtMost(first + waiting.size)

    private fun silent(): Nothing = throw PlotterException("no answer to: ${waiting.firstOrNull() ?: "the last lines"}")

    private fun again(from: Long) {
        var wanted = from
        var quiet = now()
        while (first < wanted || now() - quiet < 0.3) {     // the lines under way are turned down one by one
            val text = heard()
            if (text != null) quiet = now()
            if (text == "ok") taken()
            else wanted(text)?.let { wanted = maxOf(wanted, it) }
            if (now() - quiet > replyTimeout) silent()
        }
        asked = false
        if (waiting.isEmpty()) return                       // it has them all: it was only busy
        repeats++
        stuck = if (first == last) stuck + 1 else 0
        last = first
        if (stuck > 20) throw PlotterException(BAD_LINE)
        waiting.forEachIndexed { i, line -> put(first + i, line) }
    }

    private fun answer(stop: () -> Boolean) {
        val started = now()
        val before = first
        var nudged = started
        while (true) {
            val text = heard()
            if (text == "ok") return taken()
            if (text != null && text.startsWith("resend:")) {
                wanted(text)?.let { again(it); if (first > before || waiting.isEmpty()) return }
                nudged = now()
                continue
            }
            check(stop)
            if (text != null) continue
            if (now() - nudged > if (asked) 10 else 2) {    // a line may have been lost whole
                put(PROBE, "M400")
                asked = true
                nudged = now()
            }
            if (now() - started > replyTimeout) silent()
        }
    }

    private fun breakOff() {                                // the board brakes, forgets what is queued and keeps its place
        port.write("M410\n")
        waiting += "M410"
        val started = now()
        while (waiting.isNotEmpty() && now() - started < 10) if (port.readLine() == "ok") waiting.removeFirst()
    }

    companion object {
        private const val WINDOW = 5                        // the board keeps 8 lines, and its input holds 256 characters
        private const val PROBE = 999_999_999L              // no program is that long
        private const val BAD_LINE = "the line to the plotter is too bad: look at the cable"

        fun numbered(number: Long, line: String): String {
            val body = "N$number $line"
            return "$body*${body.fold(0) { total, c -> (total * 31 + c.code) and 0xFFFF }}"
        }
    }
}

/** Answers what writemachine/daemon.py answers. A program is here whole before its first line goes to the board, so a page
 *  that has begun needs neither the Mac nor the Wi-Fi any more. */
class Plotter(private val awake: (Boolean) -> Unit = {}) {
    private class Job(val lines: List<String>) {
        @Volatile var state = "writing"
        @Volatile var line = 0
        @Volatile var error: String? = null
        @Volatile var seconds = 0.0
        val began = System.nanoTime()
        fun age() = (System.nanoTime() - began) / 1e9
        val percent get() = if (state == "done") 100 else 100 * line / maxOf(1, lines.size)
    }

    private var port: Port? = null
    private var link: Link? = null
    private var job: Job? = null
    private var busy = false                                // somebody talks to the board
    private var slept = false                               // the motors let go: the bed may have been pushed
    @Volatile private var stop = false

    val connected @Synchronized get() = port != null
    val writing get() = job?.state == "writing"

    @Synchronized fun plugIn(fresh: Port) { port?.close(); port = fresh; link = Link(fresh); slept = false }

    /** Only the port given, so that a late word about an old cable does not end a new one. */
    @Synchronized fun pullOut(old: Port) { if (port === old) { old.close(); port = null; link = null } }

    fun halt() { stop = true }

    fun words(): String? = if (!connected) null else job?.let {
        if (it.state == "writing") "writing ${it.percent}%" else "${it.state}${it.error?.let { why -> ": $why" } ?: ""}"
    } ?: "ready"

    fun handle(ask: JSONObject): JSONObject = when (val what = ask.optString("do")) {
        "status" -> status()
        "stop" -> { val was = writing; halt(); JSONObject().put("stopping", was) }
        "send" -> {
            val board = take()
            try { JSONObject().put("replies", JSONArray(texts(ask).map { JSONArray(send(board, it)) })) } finally { leave() }
        }
        "run" -> {
            val lines = texts(ask)
            if (lines.isEmpty() || lines.any { it.length > 150 || '\n' in it }) throw PlotterException("the program is empty or has a line that is too long")
            val up = ask.getString("pen_up")
            val board = take()
            board.penUp = up
            val fresh = Job(lines)
            job = fresh
            Thread({ run(board, fresh) }, "page").start()
            JSONObject().put("started", true)
        }
        else -> throw PlotterException("unknown request $what")
    }

    private fun texts(ask: JSONObject) = ask.getJSONArray("lines").let { all -> List(all.length()) { all.getString(it) } }

    @Synchronized private fun take(): Link {
        val board = link ?: throw PlotterException("the plotter is not plugged into the phone")
        if (writing) throw PlotterException("a job is running: wait or send stop")
        if (busy) throw PlotterException("the plotter is still doing the last command")
        busy = true
        stop = false
        return board
    }

    @Synchronized private fun leave() { busy = false }

    private fun send(board: Link, line: String): List<String> {
        val said = try { board.send(line) } catch (e: IOException) { throw PlotterException("the plotter's cable was pulled out of the phone") }
        if (said.any { "auto-disabled" in it }) slept = true
        if (line.startsWith("G28 Z") || line.startsWith("G92 Z") && line.endsWith("S1")) slept = false
        return said
    }

    private fun run(board: Link, page: Job) {
        awake(true)
        var state = "done"
        try {
            board.stream(page.lines, { page.line = it }, { stop })
        } catch (e: Stopped) {
            state = "stopped"
        } catch (e: IOException) {
            state = "failed"; page.error = "the plotter's cable was pulled out of the phone"
        } catch (e: Exception) {
            state = "failed"; page.error = e.message ?: e.javaClass.simpleName
        }
        page.seconds = page.age()
        leave()
        page.state = state                                  // last: whoever reads it may start the next page at once
        awake(false)
    }

    private fun status(): JSONObject {
        val told = JSONObject().put("state", "idle")
        job?.let {
            told.put("state", it.state).put("line", it.line).put("percent", it.percent).put("repeats", link?.repeats ?: 0)
                .put("seconds", if (it.state == "writing") it.age() else it.seconds)
            it.error?.let { why -> told.put("error", why) }
        }
        return JSONObject().put("job", told).put("slept", slept).put("plotter", connected)
    }
}
