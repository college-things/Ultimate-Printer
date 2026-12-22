import AVFoundation
import Combine
import SwiftUI

@main
struct EyeApp: App {
    @Environment(\.scenePhase) private var phase

    init() { Eye.shared.begin() }

    var body: some Scene {
        WindowGroup { Screen() }
            .onChange(of: phase, initial: true) { _, now in
                // iPadOS closes the camera and the port of an app that leaves the front, so both are opened again.
                switch now {
                case .active: Eye.shared.appear()
                case .background: Eye.shared.disappear()
                default: Eye.shared.covered()               // a system question on top: the Mac should hear about it
                }
            }
    }
}

/// Lives as long as the process: the lock, the STOP count and the server outlast the window.
final class Eye {
    static let shared = Eye()
    let camera = Camera()
    private lazy var server = Server(camera: camera, status: { [unowned self] in status() })
    private let born = Date()
    private let guardStops = NSLock()

    /// Kept on disk, so a press is not forgotten if the app dies before the Mac asks.
    var stops: Int { UserDefaults.standard.integer(forKey: "stops") }

    func stop() {
        guardStops.withLock { UserDefaults.standard.set(stops + 1, forKey: "stops") }
    }

    func begin() {
        UIDevice.current.isBatteryMonitoringEnabled = true
        UIApplication.shared.isIdleTimerDisabled = true
    }

    func appear() {
        UIApplication.shared.isIdleTimerDisabled = true
        server.start()
        camera.open()
    }

    func covered() {
        server.start()
        camera.covered()
    }

    func disappear() {
        camera.close()
        server.stop()
    }

    func status() -> [String: Any] {
        let seen = camera.report()
        let battery = UIDevice.current.batteryLevel
        let thermal = ["nominal", "fair", "serious", "critical"]
        let state = ProcessInfo.processInfo.thermalState.rawValue
        var all: [String: Any] = [
            "app": "eye-ios",
            "version": Bundle.main.infoDictionary?["CFBundleShortVersionString"] ?? "",
            "uptime_s": Int(Date().timeIntervalSince(born)),
            "battery_percent": battery < 0 ? NSNull() : Int((battery * 100).rounded()) as Any,
            "plugged_in": UIDevice.current.batteryState != .unplugged,
            "temperature_c": NSNull(),                  // iPadOS tells only the state below
            "thermal_state": thermal.indices.contains(state) ? thermal[state] : "unknown",
            "stop_pressed": stops,
        ]
        all.merge(seen) { _, new in new }
        return all
    }
}

struct Screen: View {
    @State private var line = ""
    @State private var stops = Eye.shared.stops
    private let clock = Timer.publish(every: 1, on: .main, in: .common).autoconnect()

    var body: some View {
        GeometryReader { space in
            let wide = space.size.width > space.size.height
            let layout = wide ? AnyLayout(HStackLayout(spacing: 16)) : AnyLayout(VStackLayout(spacing: 16))
            layout {
                VStack(spacing: 8) {
                    Preview(camera: Eye.shared.camera)
                        .onTapGesture { DispatchQueue.global().async { try? Eye.shared.camera.wake() } }
                    Text(line).font(.callout.monospacedDigit()).foregroundStyle(.white.opacity(0.7))
                }
                Button {
                    Eye.shared.stop()
                    stops = Eye.shared.stops
                } label: {
                    Text(stops == 0 ? "STOP" : "STOP\n\(stops)")
                        .font(.system(size: 80, weight: .heavy)).multilineTextAlignment(.center)
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(Color(red: 0.78, green: 0.1, blue: 0.1), in: .rect(cornerRadius: 32))
                }
                .frame(width: wide ? space.size.width * 0.34 : nil, height: wide ? nil : space.size.height * 0.34)
            }
        }
        .padding(16)
        .background(.black)
        .persistentSystemOverlays(.hidden)
        .onReceive(clock) { _ in describe() }
    }

    private func describe() {
        let s = Eye.shared.status()
        let lens = (s["lens_position"] as? Double).map { String(format: " %.3f", $0) } ?? ""
        let battery = (s["battery_percent"] as? Int).map { "\($0)%" } ?? "–"
        line = "\((s["trouble"] as? String) ?? "camera \(s["camera"] ?? "")")  ·  "
            + ((s["focus_locked"] as? Bool) == true ? "LOCKED" : "auto") + lens
            + "  ·  viewers \(s["viewers"] ?? 0)  ·  \(battery)  \(s["thermal_state"] ?? "")"
        stops = Eye.shared.stops
    }
}

/// The live picture, kept upright for whoever stands at the iPad. The files are not turned.
struct Preview: UIViewRepresentable {
    let camera: Camera

    final class Layered: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var layerOnScreen: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
        private var turner: AVCaptureDevice.RotationCoordinator?
        private var watch: NSKeyValueObservation?
        private var started: NSObjectProtocol?

        func follow(_ device: AVCaptureDevice) {
            let turner = AVCaptureDevice.RotationCoordinator(device: device, previewLayer: layerOnScreen)
            watch = turner.observe(\.videoRotationAngleForHorizonLevelPreview, options: [.initial, .new]) { [weak self] turner, _ in
                self?.turn(turner.videoRotationAngleForHorizonLevelPreview)
            }
            self.turner = turner
            // The layer has no connection to turn until the camera has started for the first time.
            started = NotificationCenter.default.addObserver(forName: AVCaptureSession.didStartRunningNotification, object: nil,
                                                             queue: .main) { [weak self] _ in self?.setNeedsLayout() }
        }

        private func turn(_ angle: CGFloat) {
            guard let connection = layerOnScreen.connection, connection.isVideoRotationAngleSupported(angle) else { return }
            connection.videoRotationAngle = angle
        }

        override func layoutSubviews() {
            super.layoutSubviews()
            if let turner { turn(turner.videoRotationAngleForHorizonLevelPreview) }
        }
    }

    func makeUIView(context: Context) -> Layered {
        let view = Layered()
        view.layerOnScreen.videoGravity = .resizeAspect
        view.layerOnScreen.session = camera.session
        if let device = camera.device { view.follow(device) }
        return view
    }

    func updateUIView(_ view: Layered, context: Context) {}
}
