import Foundation

let port: UInt16 = 8765

/// Says why a request cannot be served; the text goes to the caller as it is.
struct EyeError: Error {
    let code: Int
    let text: String
    init(_ code: Int, _ text: String) { self.code = code; self.text = text }
}

/// The whole HTTP API on a plain socket bound to 127.0.0.1: only the USB cable (usbmuxd) and this iPad can reach it.
final class Server {
    private let camera: Camera
    private let status: () -> [String: Any]
    private let guarded = NSLock()
    private var listener: Int32 = -1

    init(camera: Camera, status: @escaping () -> [String: Any]) {
        self.camera = camera
        self.status = status
    }

    func start() {
        guarded.withLock {
            guard listener < 0 else { return }
            let socket = Darwin.socket(AF_INET, SOCK_STREAM, 0)
            var yes: Int32 = 1
            setsockopt(socket, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))
            var address = sockaddr_in()
            address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
            address.sin_family = sa_family_t(AF_INET)
            address.sin_port = port.bigEndian
            address.sin_addr.s_addr = inet_addr("127.0.0.1")
            let bound = withUnsafePointer(to: &address) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    bind(socket, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
            guard bound == 0, listen(socket, 16) == 0 else { close(socket); return }
            listener = socket
            Thread.detachNewThread { [weak self] in
                while true {
                    let client = accept(socket, nil, nil)
                    if client < 0 { if errno == EINTR { continue } else { return } }        // closed by stop()
                    Thread.detachNewThread { self?.serve(Client(client)) }
                }
            }
        }
    }

    func stop() {
        guarded.withLock {
            if listener >= 0 { shutdown(listener, SHUT_RDWR); close(listener) }
            listener = -1
        }
    }

    private func serve(_ client: Client) {
        defer { client.close() }
        guard let head = client.readHead(), let first = head.first else { return }
        let words = first.split(separator: " ")
        guard words.count >= 2 else { return }
        let request = "\(words[0]) \(words[1].split(separator: "?")[0])"
        // A web page open on this iPad could reach the port through a made-up host name; its Host gives it away.
        let host = head.first { $0.lowercased().hasPrefix("host:") }?.dropFirst(5)
            .trimmingCharacters(in: .whitespaces).split(separator: ":").first.map(String.init)
        let fromPage = head.contains { $0.lowercased().hasPrefix("origin:") }
        do {
            if fromPage || (host != "127.0.0.1" && host != "localhost") { throw EyeError(403, "local callers only") }
            switch request {
            case "GET /status": json(client, 200, status())
            case "GET /still.jpg":
                let still = try camera.still()
                client.reply(200, "image/jpeg", still.jpeg, still.facts)
            case "GET /preview.mjpg": try preview(client)
            case "POST /lock": try camera.lock(); json(client, 200, status())
            case "POST /unlock": try camera.unlock(); json(client, 200, status())
            default: throw EyeError(404, "no such request: \(request)")
            }
        } catch let error as EyeError {
            json(client, error.code, ["error": error.text, "in_front": camera.inFront])
        } catch {
            json(client, 500, ["error": "\(error)", "in_front": camera.inFront])
        }
    }

    private func json(_ client: Client, _ code: Int, _ body: [String: Any]) {
        client.reply(code, "application/json", (try? JSONSerialization.data(withJSONObject: body)) ?? Data())
    }

    private func preview(_ client: Client) throws {
        try camera.watch()
        defer { camera.unwatch() }
        var (number, frame) = try camera.frame(after: nil)      // before the header, so a camera that is off is a plain error
        guard client.write(Data(("HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=frame\r\n"
            + "Cache-Control: no-store\r\nConnection: close\r\n\r\n").utf8)) else { return }
        while true {
            var part = Data("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: \(frame.count)\r\n\r\n".utf8)
            part.append(frame)
            part.append(Data("\r\n".utf8))
            guard client.write(part), let next = try? camera.frame(after: number) else { return }
            (number, frame) = next
        }
    }
}

private final class Client {
    private let socket: Int32

    init(_ socket: Int32) {
        self.socket = socket
        var yes: Int32 = 1
        setsockopt(socket, SOL_SOCKET, SO_NOSIGPIPE, &yes, socklen_t(MemoryLayout<Int32>.size))
        setsockopt(socket, IPPROTO_TCP, TCP_NODELAY, &yes, socklen_t(MemoryLayout<Int32>.size))
        var limit = timeval(tv_sec: 10, tv_usec: 0)
        setsockopt(socket, SOL_SOCKET, SO_RCVTIMEO, &limit, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(socket, SOL_SOCKET, SO_SNDTIMEO, &limit, socklen_t(MemoryLayout<timeval>.size))
    }

    func close() { Darwin.close(socket) }

    func readHead() -> [String]? {
        var got = Data()
        var byte: UInt8 = 0
        while !got.suffix(4).elementsEqual([13, 10, 13, 10]) {
            guard got.count < 8192, recv(socket, &byte, 1, 0) == 1 else { return nil }
            got.append(byte)
        }
        return String(decoding: got, as: UTF8.self).components(separatedBy: "\r\n").filter { !$0.isEmpty }
    }

    func write(_ data: Data) -> Bool {
        data.withUnsafeBytes { bytes in
            var sent = 0
            while sent < bytes.count {
                let n = send(socket, bytes.baseAddress! + sent, bytes.count - sent, 0)
                if n <= 0 { return false }
                sent += n
            }
            return true
        }
    }

    func reply(_ code: Int, _ type: String, _ body: Data, _ extra: [String: String] = [:]) {
        var head = "HTTP/1.1 \(code) \(code == 200 ? "OK" : "Error")\r\nContent-Type: \(type)\r\n"
            + "Content-Length: \(body.count)\r\nCache-Control: no-store\r\nConnection: close\r\n"
        for (name, value) in extra { head += "\(name): \(value)\r\n" }
        if write(Data((head + "\r\n").utf8)) { _ = write(body) }
    }
}
