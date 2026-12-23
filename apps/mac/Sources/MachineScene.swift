import SceneKit
import SwiftUI

/// The drawn machine in the window. It moves only while somebody can see it.
struct MachineScene: View {
    enum Mode: Equatable { case swap, writing(Double), still(Pose) }

    let mode: Mode
    var onStep: (Int) -> Void = { _ in }
    @Environment(\.studio) private var studio
    @Environment(\.colorScheme) private var scheme
    @Environment(\.displayScale) private var scale
    @Environment(\.accessibilityReduceMotion) private var still

    var body: some View {
        if studio != nil || isStill {
            GeometryReader { space in
                if space.size.width > 1, space.size.height > 1 {
                    Image(decorative: Drawn.picture(pose, writing: isWriting, size: space.size, scale: scale, dark: scheme == .dark), scale: scale)
                }
            }
            .accessibilityHidden(true)
        } else {
            Moving(mode: mode, onStep: onStep).accessibilityHidden(true)
        }
    }

    private var isWriting: Bool { if case .writing = mode { true } else { false } }
    private var isStill: Bool { if case .still = mode { true } else { still } }
    private var pose: Pose {
        switch mode {
        case .swap: .swap(at: studio?.time ?? 0)
        case let .writing(progress): .writing(progress, on: Machine.shared.script)
        case let .still(pose): pose
        }
    }
}

/// One picture of the machine, for still steps and for pictures of the window.
@MainActor
enum Drawn {
    private static let renderer: SCNRenderer = {
        let renderer = SCNRenderer(device: MTLCreateSystemDefaultDevice())
        renderer.scene = Machine.shared.scene
        renderer.pointOfView = Machine.shared.eye
        return renderer
    }()
    private static var kept: [(key: String, picture: CGImage)] = []

    static func picture(_ pose: Pose, writing: Bool, size: CGSize, scale: Double, dark: Bool) -> CGImage {
        let key = "\(pose) \(writing) \(size) \(scale) \(dark)"
        if let known = kept.first(where: { $0.key == key }) { return known.picture }
        Machine.shared.dark(dark)
        Machine.shared.look(writing ? .writing : .page, wide: size.width / size.height)
        Machine.shared.show(pose)
        let picture = renderer.snapshot(atTime: 0, with: CGSize(width: size.width * scale, height: size.height * scale), antialiasingMode: .multisampling4X)
            .cgImage(forProposedRect: nil, context: nil, hints: nil)!
        kept = kept.suffix(7) + [(key, picture)]
        return picture
    }
}

private struct Moving: NSViewRepresentable {
    let mode: MachineScene.Mode, onStep: (Int) -> Void

    func makeNSView(context: Context) -> MachineView { MachineView(mode: mode) }
    func updateNSView(_ view: MachineView, context: Context) {
        view.onStep = onStep
        view.mode = mode
    }
    static func dismantleNSView(_ view: MachineView, coordinator: ()) { view.rest() }
}

final class MachineView: SCNView {
    var mode: MachineScene.Mode { didSet { if mode.isSwap != oldValue.isSwap { begin() } } }
    var onStep: (Int) -> Void = { _ in }
    private var link: CADisplayLink?
    private var last: CFTimeInterval?
    private var time = 0.0, step = -1, progress = 0.0

    init(mode: MachineScene.Mode) {
        self.mode = mode
        super.init(frame: .zero, options: nil)
        scene = Machine.shared.scene
        pointOfView = Machine.shared.eye
        backgroundColor = .clear
        antialiasingMode = .multisampling4X
        allowsCameraControl = false
        begin()
    }

    @available(*, unavailable) required init?(coder: NSCoder) { fatalError() }

    private func begin() {
        (time, step, last) = (0, -1, nil)
        if case let .writing(done) = mode { progress = done }
        aim()
    }

    private func aim() {
        guard bounds.height > 1 else { return }
        Machine.shared.look(mode.isSwap ? .page : .writing, wide: bounds.width / bounds.height)
    }

    override func layout() { super.layout(); aim() }
    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        Machine.shared.dark(effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua)
    }
    override func hitTest(_ point: NSPoint) -> NSView? { nil }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        rest()
        guard window != nil else { return }
        Machine.shared.dark(effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua)
        aim()
        link = displayLink(target: self, selector: #selector(tick))
        link?.preferredFrameRateRange = CAFrameRateRange(minimum: 30, maximum: 60, preferred: 60)
        link?.add(to: .main, forMode: .common)
    }

    func rest() { link?.invalidate(); link = nil }

    @objc private func tick(_ link: CADisplayLink) {
        guard window?.occlusionState.contains(.visible) == true else { last = nil; return }
        move(by: min(link.timestamp - (last ?? link.timestamp), 0.1))
        last = link.timestamp
    }

    func move(by seconds: Double) {
        switch mode {
        case .swap:
            time = (time + seconds).truncatingRemainder(dividingBy: Pose.loop)
            let pose = Pose.swap(at: time)
            Machine.shared.show(pose)
            alphaValue = pose.visible
            if Pose.step(at: time) != step { step = Pose.step(at: time); onStep(step) }
        case let .writing(done):
            // A percent takes seconds; the pencil glides after it instead of jumping.
            progress = done < progress ? done : progress + (done - progress) * (1 - exp(-seconds / 5))
            Machine.shared.show(.writing(progress, on: Machine.shared.script))
            alphaValue = 1
        case .still: break
        }
    }
}

private extension MachineScene.Mode { var isSwap: Bool { self == .swap } }

extension EnvironmentValues {
    /// Set while pictures of the window are made: the moment of the animation to show, or the still steps.
    @Entry var studio: StudioLight?
}

struct StudioLight: Equatable { var time = 5.0, still = false }
