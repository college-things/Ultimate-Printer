import AVFoundation
import CoreImage
import UIKit

struct Still {
    let jpeg: Data
    let facts: [String: String]
}

/// What `lock` found, as plain numbers, so it can be put back after the camera was closed.
private struct Held {
    let lens: Float
    let exposure: CMTime
    let iso: Float
    let gains: AVCaptureDevice.WhiteBalanceGains
}

/// The main back camera at 1x: a full-size photo output and small frames for viewers. The sensor sleeps when unused.
final class Camera: NSObject {
    let session = AVCaptureSession()
    let device = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back)

    private let photos = AVCapturePhotoOutput()
    private let video = AVCaptureVideoDataOutput()
    private let queue = DispatchQueue(label: "camera")          // the session is touched only here
    private let frames = DispatchQueue(label: "frames")
    private let oneAtATime = NSLock()                           // still, lock and unlock never overlap
    private let monitor = NSCondition()                         // guards and announces everything below
    private var configured = false
    private var held: Held?
    private var trouble: String?
    private var front = false
    private var viewers = 0
    private var wantedUntil = Date.distantPast
    private var picture = Data()
    private var pictureNumber = 0
    private var due = 0.0
    private var photoSize = CMVideoDimensions(width: 0, height: 0)
    private var waiting: [Int64: PhotoTaker] = [:]
    private let painter = CIContext(options: [.cacheIntermediates: false])

    private static let restAfter = 30.0                         // seconds from the last request until the sensor sleeps

    var inFront: Bool { monitor.withLock { front } }

    override init() {
        super.init()
        queue.setSpecific(key: Self.mark, value: true)
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now() + 1, repeating: 1)
        timer.setEventHandler { [weak self] in self?.restIfIdle() }
        timer.resume()
        idle = timer
        NotificationCenter.default.addObserver(forName: AVCaptureSession.wasInterruptedNotification, object: session, queue: nil) { [weak self] note in
            let why = (note.userInfo?[AVCaptureSessionInterruptionReasonKey] as? Int).flatMap(AVCaptureSession.InterruptionReason.init)
            self?.say(why == .videoDeviceNotAvailableWithMultipleForegroundApps
                ? "the camera needs the app full screen" : "iPadOS took the camera away")
        }
        NotificationCenter.default.addObserver(forName: AVCaptureSession.interruptionEndedNotification, object: session, queue: nil) { [weak self] _ in
            self?.say(nil)
        }
    }
    private var idle: DispatchSourceTimer?

    private func say(_ text: String?) {
        monitor.withLock { trouble = text; monitor.broadcast() }
    }

    // MARK: opening and closing, called when the app comes and goes

    func open() {
        monitor.withLock { front = true }
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized: arrive()
        case .notDetermined:
            say("the camera permission is not given yet: tap Allow on the iPad")
            AVCaptureDevice.requestAccess(for: .video) { [weak self] yes in
                if yes { self?.arrive() } else { self?.say(Self.refused) }
            }
        default: say(Self.refused)
        }
    }

    private static let refused = "the camera permission was refused: iPad Settings, Apps, Printer Eye, Camera"

    private func arrive() {
        queue.async { [self] in
            if !configured { configure() }
            if configured { say(nil); try? wake() }
        }
    }

    /// Not yet in front, not in the background either. A camera already running goes on.
    func covered() {
        monitor.withLock { if !front { trouble = "something covers the app: look at the iPad's screen and answer it" } }
    }

    func close() {
        monitor.withLock { front = false; trouble = nil; monitor.broadcast() }
        queue.async { [self] in session.stopRunning() }
    }

    private func configure() {
        guard let device, let input = try? AVCaptureDeviceInput(device: device) else { return say("this device has no back camera") }
        session.beginConfiguration()
        session.sessionPreset = .photo                          // full-size photos, screen-size frames
        guard session.canAddInput(input), session.canAddOutput(photos), session.canAddOutput(video) else {
            session.commitConfiguration()
            return say("the camera refused its outputs")
        }
        session.addInput(input)
        session.addOutput(photos)
        session.addOutput(video)
        video.alwaysDiscardsLateVideoFrames = true
        video.setSampleBufferDelegate(self, queue: frames)
        if session.isMultitaskingCameraAccessSupported { session.isMultitaskingCameraAccessEnabled = true }
        // Files always come as the sensor sees them, whichever way the iPad is turned.
        for output in [photos, video] as [AVCaptureOutput] {
            if let c = output.connection(with: .video), c.isVideoRotationAngleSupported(0) { c.videoRotationAngle = 0 }
        }
        photos.maxPhotoQualityPrioritization = .balanced
        session.commitConfiguration()
        let sizes = device.activeFormat.supportedMaxPhotoDimensions
        if let largest = sizes.max(by: { $0.width < $1.width }) {
            photos.maxPhotoDimensions = largest
            monitor.withLock { photoSize = largest }
        }
        if (try? device.lockForConfiguration()) != nil {
            device.videoZoomFactor = 1
            let slow = CMTime(value: 1, timescale: 10)          // 10 frames a second is plenty and keeps the iPad cool
            if device.activeFormat.videoSupportedFrameRateRanges.contains(where: { $0.minFrameRate <= 10 && $0.maxFrameRate >= 10 }) {
                device.activeVideoMinFrameDuration = slow
                device.activeVideoMaxFrameDuration = slow
            }
            device.unlockForConfiguration()
        }
        monitor.withLock { configured = true }
    }

    // MARK: running and resting

    private func restIfIdle() {
        let rest = monitor.withLock { viewers == 0 && Date() > wantedUntil }
        guard rest, session.isRunning, oneAtATime.try() else { return }
        session.stopRunning()
        oneAtATime.unlock()
    }

    private func stayAwake() { monitor.withLock { wantedUntil = Date() + Self.restAfter } }

    /// Starts the sensor if it rests and puts the locked values back. Throws when there is no camera to wake.
    func wake() throws {
        try ready()
        stayAwake()
        if session.isRunning { return }
        let start = { [self] in
            session.startRunning()
            if let held = monitor.withLock({ held }) { apply(held) }
        }
        // `arrive` is already on the queue; everyone else has to go through it.
        if DispatchQueue.getSpecific(key: Self.mark) == true { start() } else { queue.sync(execute: start) }
    }
    private static let mark = DispatchSpecificKey<Bool>()

    private func ready() throws {
        try monitor.withLock {
            if !front { throw EyeError(503, trouble ?? "the app is not in front") }
            if let trouble { throw EyeError(503, trouble) }
            if !configured { throw EyeError(503, "the camera is not ready") }
        }
    }

    private func apply(_ held: Held) {
        guard let device, (try? device.lockForConfiguration()) != nil else { return }
        let done = DispatchSemaphore(value: 0)
        device.setFocusModeLocked(lensPosition: held.lens) { _ in done.signal() }
        device.setExposureModeCustom(duration: held.exposure, iso: held.iso) { _ in done.signal() }
        device.setWhiteBalanceModeLocked(with: held.gains) { _ in done.signal() }
        device.unlockForConfiguration()
        for _ in 0..<3 { _ = done.wait(timeout: .now() + 2) }
    }

    private func settle(_ limit: Double) -> Bool {
        let until = Date() + limit
        Thread.sleep(forTimeInterval: 0.25)                     // the "adjusting" flags rise a moment after the request
        while let device, Date() < until {
            if !device.isAdjustingFocus && !device.isAdjustingExposure && !device.isAdjustingWhiteBalance { return true }
            Thread.sleep(forTimeInterval: 0.03)
        }
        return false
    }

    // MARK: what the API offers

    func lock() throws {
        oneAtATime.lock()
        defer { oneAtATime.unlock() }
        try wake()
        guard let device else { return }
        let before = monitor.withLock { held }
        try device.lockForConfiguration()
        if device.isFocusModeSupported(.autoFocus) { device.focusMode = .autoFocus }
        device.exposureMode = .continuousAutoExposure
        device.whiteBalanceMode = .continuousAutoWhiteBalance
        device.unlockForConfiguration()
        guard settle(6) else {
            if let before { apply(before) } else { follow() }
            throw EyeError(409, "the camera did not settle: is the light steady?")
        }
        let most = device.maxWhiteBalanceGain
        var gains = device.deviceWhiteBalanceGains
        gains.redGain = min(max(1, gains.redGain), most)
        gains.greenGain = min(max(1, gains.greenGain), most)
        gains.blueGain = min(max(1, gains.blueGain), most)
        let format = device.activeFormat
        let now = Held(lens: device.lensPosition,
                       exposure: min(max(device.exposureDuration, format.minExposureDuration), format.maxExposureDuration),
                       iso: min(max(device.iso, format.minISO), format.maxISO), gains: gains)
        apply(now)
        monitor.withLock { held = now }
        stayAwake()
    }

    func unlock() throws {
        oneAtATime.lock()
        defer { oneAtATime.unlock() }
        monitor.withLock { held = nil }
        follow()
    }

    private func follow() {
        guard let device, (try? device.lockForConfiguration()) != nil else { return }
        if device.isFocusModeSupported(.continuousAutoFocus) { device.focusMode = .continuousAutoFocus }
        device.exposureMode = .continuousAutoExposure
        device.whiteBalanceMode = .continuousAutoWhiteBalance
        device.unlockForConfiguration()
    }

    func still() throws -> Still {
        oneAtATime.lock()
        defer { oneAtATime.unlock() }
        let slept = !session.isRunning
        try wake()
        if monitor.withLock({ held == nil }), slept || device?.isAdjustingFocus == true { _ = settle(3) }
        let settings = AVCapturePhotoSettings(format: [AVVideoCodecKey: AVVideoCodecType.jpeg,
                                                       AVVideoCompressionPropertiesKey: [AVVideoQualityKey: 0.95]])
        settings.maxPhotoDimensions = photos.maxPhotoDimensions
        settings.flashMode = .off
        settings.photoQualityPrioritization = .balanced
        let taker = PhotoTaker()
        monitor.withLock { waiting[settings.uniqueID] = taker }     // the output does not keep its delegate alive for us
        defer { monitor.withLock { _ = waiting.removeValue(forKey: settings.uniqueID) } }
        queue.sync { photos.capturePhoto(with: settings, delegate: taker) }
        guard taker.done.wait(timeout: .now() + 8) == .success else { throw EyeError(503, "the camera took no photo in 8 s") }
        stayAwake()
        guard let jpeg = taker.jpeg else { throw EyeError(503, "the camera dropped the photo: \(taker.error ?? "no data")") }
        let locked = monitor.withLock { held != nil }
        return Still(jpeg: jpeg, facts: [
            "X-Lens-Position": "\(device?.lensPosition ?? -1)",
            "X-Exposure-Ms": "\((device?.exposureDuration.seconds ?? 0) * 1000)",
            "X-Iso": "\(device?.iso ?? 0)",
            "X-Zoom": "\(device?.videoZoomFactor ?? 0)",
            "X-Focus-Locked": "\(locked)",
        ])
    }

    func watch() throws {
        try wake()
        monitor.withLock { viewers += 1 }
    }

    func unwatch() {
        monitor.withLock { viewers -= 1; wantedUntil = Date() + Self.restAfter }
    }

    /// The next small frame after the given one; waits for it.
    func frame(after old: Int?) throws -> (Int, Data) {
        monitor.lock()
        defer { monitor.unlock() }
        let from = old ?? pictureNumber
        let until = Date() + 4
        while pictureNumber == from {
            if !front { throw EyeError(503, "the app is not in front") }
            if !monitor.wait(until: until) { throw EyeError(503, trouble ?? "the camera gives no frames") }
        }
        return (pictureNumber, picture)
    }

    func report() -> [String: Any] {
        let (held, trouble, front, viewers, size, ready) = monitor.withLock {
            (self.held, self.trouble, self.front, self.viewers, photoSize, configured)
        }
        let running = session.isRunning
        let ok = ready && front && trouble == nil
        let gains = device?.deviceWhiteBalanceGains
        return [
            "in_front": front,
            "camera_ready": ok,
            "camera": !ok ? "closed" : running ? "running" : "resting",
            "trouble": trouble ?? NSNull() as Any,
            "focus_locked": held != nil,
            "lens_position": Double(held?.lens ?? device?.lensPosition ?? 0),
            "lens_unit": "0 near to 1 far",
            "exposure_locked": held != nil,
            "exposure_ms": (held?.exposure ?? device?.exposureDuration ?? .zero).seconds * 1000,
            "iso": Double(held?.iso ?? device?.iso ?? 0),
            "white_balance_locked": held != nil,
            "white_balance_gains": gains.map { [Double($0.redGain), Double($0.greenGain), Double($0.blueGain)] } ?? NSNull() as Any,
            "zoom": Double(device?.videoZoomFactor ?? 1),
            "image_width": Int(size.width),
            "image_height": Int(size.height),
            "viewers": viewers,
        ]
    }
}

// MARK: small frames

extension Camera: AVCaptureVideoDataOutputSampleBufferDelegate {
    func captureOutput(_ output: AVCaptureOutput, didOutput sample: CMSampleBuffer, from connection: AVCaptureConnection) {
        let now = CACurrentMediaTime()
        guard monitor.withLock({ viewers > 0 }), now > due - 0.01, let pixels = CMSampleBufferGetImageBuffer(sample) else { return }
        due = max(due + 0.1, now)                               // 10 a second on average, whatever the sensor runs at
        let image = CIImage(cvPixelBuffer: pixels)
        let scale = min(1, 1280 / max(image.extent.width, image.extent.height))
        let small = image.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
        let quality = CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String)
        guard let jpeg = painter.jpegRepresentation(of: small, colorSpace: CGColorSpace(name: CGColorSpace.sRGB)!,
                                                    options: [quality: 0.7]) else { return }
        monitor.withLock { picture = jpeg; pictureNumber += 1; monitor.broadcast() }
    }
}

private final class PhotoTaker: NSObject, AVCapturePhotoCaptureDelegate {
    let done = DispatchSemaphore(value: 0)
    var jpeg: Data?
    var error: String?

    func photoOutput(_ output: AVCapturePhotoOutput, didFinishProcessingPhoto photo: AVCapturePhoto, error: Error?) {
        jpeg = photo.fileDataRepresentation()
        self.error = error?.localizedDescription
    }

    func photoOutput(_ output: AVCapturePhotoOutput, didFinishCaptureFor settings: AVCaptureResolvedPhotoSettings, error: Error?) {
        if let error { self.error = error.localizedDescription }
        done.signal()
    }
}
