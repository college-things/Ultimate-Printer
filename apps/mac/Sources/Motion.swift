import Foundation
import simd

/// The machine in the picture, in centimetres. x runs right, y up, z towards the person; the plate's top is y 0, its middle x 0, z 0.
enum Size {
    static let plate = 22.0, plateThick = 0.3
    static let pageWide = 16.5, pageLong = 20.5
    static let spine = -8.3                       // the fold lies 27 mm from the plate's left edge
    static let pageBack = -10.3                   // the top of the page, towards the back of the plate
    static let notebook = 0.6                     // folded cover to back
    static let floor = -7.0
    static let gantry = -16.5                     // the X rods, seen from the plate pulled to the front
    static let tip = 3.4                          // the pencil stands this far in front of the rods
    static let straps = [-7.3, 7.3]
}

func ease(_ x: Double) -> Double { let t = min(max(x, 0), 1); return t * t * (3 - 2 * t) }
private func part(_ t: Double, _ from: Double, _ to: Double) -> Double { ease((t - from) / (to - from)) }

/// Where everything in the picture stands at one moment. It knows nothing of the drawing, so it can be checked by itself.
struct Pose: Equatable {
    var bed = 0.0                                 // how far the plate is from its place in front
    var head = SIMD2(10.6, 2.6)                   // the pencil's tip: across, and above the plate
    var pull = 0.0                                // the straps' front hooks, drawn forward off the plate's edge
    var open = 0.0                                // the straps, swung to the back
    var turn = 0.0                                // the sheet: 0 on top, 1 turned over to the left, 2 under the notebook
    var tilt = 0.0                                // the notebook, lifted by its fold, in radians
    var lift = 0.0                                // and taken up whole, so the sheet goes under it
    var check = 0.0
    var visible = 1.0
    var written = 1.0                             // of the page on top, while it is being written

    static let loop = 15.0
    /// When each of the four things to do begins: straps off, turn the page, straps on, hands away.
    static let steps = [0.0, 3.9, 9.2, 11.4]

    static func step(at time: Double) -> Int {
        let t = time.truncatingRemainder(dividingBy: loop)
        return steps.lastIndex { t >= $0 } ?? 0
    }

    static func swap(at time: Double) -> Pose {
        let t = time.truncatingRemainder(dividingBy: loop)
        var pose = Pose()
        pose.bed = -8 * (1 - part(t, 0.1, 1.5))
        pose.pull = part(t, 1.7, 2.2) - part(t, 10.7, 11.2)
        pose.open = part(t, 2.1, 3.8) - part(t, 9.3, 10.9)
        pose.turn = part(t, 4.0, 6.2) + part(t, 6.3, 8.2)
        pose.tilt = 0.72 * (part(t, 5.2, 6.4) - part(t, 7.7, 8.9))
        pose.lift = 3.4 * (part(t, 5.6, 6.8) - part(t, 7.9, 9.1))
        pose.check = part(t, 11.5, 12.0)
        pose.visible = part(t, 0, 0.35) - part(t, loop - 0.4, loop)
        return pose
    }

    /// The four pictures for people who asked the system for less motion.
    static let stills: [Pose] = [
        Pose(pull: 1, open: 0.62),
        Pose(pull: 1, open: 1, turn: 0.56),
        Pose(pull: 0.6, open: 0.16, turn: 2),
        Pose(turn: 2, check: 1),
    ]

    /// The pencil follows the very strokes that are on the page.
    static func writing(_ progress: Double, on script: Script) -> Pose {
        let at = script.point(at: progress)
        var pose = Pose()
        pose.head = [Size.spine + at.x, Size.notebook + (progress >= 1 || progress <= 0 ? 2 : at.lifted ? 0.35 : 0)]
        pose.bed = Size.gantry + Size.tip - (Size.pageBack + at.y)
        pose.written = progress
        return pose
    }
}

/// A sheet that bends as paper does: its length never changes, only the angle along it.
enum Sheet {
    static let across = 40, along = 12

    /// Points of the sheet, row by row from the back of the plate to the front, each row from the fold outwards.
    static func points(turn: Double, tilt: Double, lift: Double = 0) -> [SIMD3<Double>] {
        let step = Size.pageWide / Double(across)
        let fold = foldLine(tilt)
        let over = min(turn, 1), under = max(turn - 1, 0)
        let sag = 0.30 * sin(.pi * min(max(turn - 0.55, 0), 1))
        let below = ease(under * 1.6)
        // At the end the sheet lies under the notebook, at the start on top of it.
        let root = Size.notebook * (1 - below) + 0.012
        var points: [SIMD3<Double>] = []
        points.reserveCapacity((across + 1) * (along + 1))
        for row in 0...along {
            let v = Double(row) / Double(along)
            let late = 0.10 * (1 - v)             // the hand takes the near corner, so the front of the sheet goes first
            var at = SIMD2(fold.x + sin(tilt) * root, fold.y + lift + cos(tilt) * root)
            let z = Size.pageBack + v * Size.pageLong
            points.append([at.x, at.y, z])
            for column in 1...across {
                let u = (Double(column) - 0.5) / Double(across)
                let first = ease(over * 1.75 - 0.65 * (1 - u) - late)
                let second = ease(under * 1.70 - 0.60 * (1 - u) - late)
                let angle = .pi * (first + second) + sag * u * first * (1 - second) - tilt
                at += step * SIMD2(cos(angle), sin(angle))
                points.append([at.x, at.y, z])
            }
        }
        return points
    }

    /// The notebook is lifted by its fold and turns on its outer edge.
    static func foldLine(_ tilt: Double) -> SIMD2<Double> {
        let edge = Size.spine + Size.pageWide
        return [edge - Size.pageWide * cos(tilt), Size.pageWide * sin(tilt)]
    }
}

/// A strap: hooked under the plate's back edge, over the page's margin, hooked under the front edge.
enum Strap {
    static let wide = 0.8, thick = 0.13

    /// The band's middle line, from the hook at the back to the hook at the front, as (z, y).
    static func line(pull: Double, open: Double) -> [SIMD2<Double>] {
        let edge = Size.plate / 2 + 0.1, low = -Size.plateThick - 0.16, top = Size.notebook + 0.1
        let corners: [SIMD2<Double>] = [[-edge + 0.55, low], [-edge, low], [-edge, 0.05], [Size.pageBack - 0.05, top],
                                        [Size.pageBack + Size.pageLong + 0.05, top], [edge, 0.05], [edge, low], [edge - 0.55, low]]
        let anchor = 2                                    // up to here the strap stays hooked
        let whole = zip(corners.dropFirst(anchor), corners.dropFirst(anchor + 1)).reduce(0) { $0 + simd_distance($1.0, $1.1) }
        var line = [corners[0]]
        var gone = 0.0
        for (index, (from, to)) in zip(corners, corners.dropFirst()).enumerated() {
            let long = simd_distance(from, to), pieces = max(2, Int(long / 0.45))
            for _ in 0..<pieces {
                var angle = atan2(to.y - from.y, to.x - from.x)
                var step = long / Double(pieces)
                if index >= anchor {
                    let u = min(gone / whole, 1)
                    angle += ease(open * 1.5 - 0.5 * (1 - u)) * (1.28 + 0.75 * u)
                    if index == 3 { step *= 1 + 0.045 * pull }           // soft rubber: it stretches, and the hook clears the edge
                    gone += long / Double(pieces)
                }
                line.append(line.last! + step * SIMD2(cos(angle), sin(angle)))
            }
        }
        return line
    }
}

/// Strokes that look like quick handwriting without saying anything. Points are centimetres from the page's top left corner.
struct Script {
    struct At { var x: Double, y: Double, lifted: Bool }

    static let pitch = 1.0, first = 1.5, lines = 18
    private(set) var strokes: [(line: Int, points: [SIMD2<Double>])] = []
    private let ends: [Int]                               // points up to the end of each stroke
    private let total: Int

    /// Letters of one x-height, each entered and left near the base line.
    private static let letters: [[SIMD2<Double>]] = [
        [[0, 0.2], [0.18, 1], [0.2, 0.15], [0.42, 0.05], [0.62, 0.95], [0.66, 0.15], [0.85, 0.1]],
        [[0, 0.1], [0.2, 0.9], [0.42, 1.0], [0.18, 0.7], [0.15, 0.2], [0.42, 0], [0.65, 0.3]],
        [[0, 0.35], [0.35, 0.65], [0.32, 1.0], [0.12, 0.75], [0.16, 0.12], [0.42, 0], [0.62, 0.3]],
        [[0.1, 0.4], [0.35, 1], [0.1, 0.75], [0.12, 0.1], [0.38, 0.05], [0.5, 0.95], [0.52, 0.15], [0.74, 0.12]],
        [[0, 0.05], [0.2, 0.7], [0.34, 1], [0.38, 0.1], [0.5, 0.75], [0.66, 1], [0.7, 0.1], [0.82, 0.8], [0.98, 0.95], [1.04, 0.1], [1.2, 0.15]],
        [[0, 0], [0.18, 0.4], [0.36, 1], [0.44, 0.1], [0.62, 0.1]],
        [[0, 0.2], [0.16, 1], [0.2, 0.2], [0.42, 0.2], [0.56, 0.95], [0.46, -0.7], [0.22, -0.9], [0.3, -0.35], [0.72, 0.25]],
        [[0, 0.1], [0.25, 1.2], [0.32, 1.9], [0.14, 1.6], [0.14, 0.2], [0.38, 0.0], [0.46, 0.6], [0.26, 0.85], [0.7, 0.5]],
        [[0.02, 0.3], [0.16, 0.95], [0.08, -0.9], [0.18, 0.5], [0.4, 1], [0.52, 0.5], [0.3, 0.05], [0.7, 0.2]],
        [[0, 0.5], [0.18, 0.95], [0.18, 0.1], [0.18, 0.55], [0.46, 0.55], [0.5, 0.95], [0.5, 0.1], [0.7, 0.12]],
        [[0.3, 1], [0.08, 0.7], [0.14, 0.05], [0.42, 0.1], [0.48, 0.75], [0.3, 1], [0.6, 0.85]],
    ]

    init(seed: UInt64 = 7) {
        var dice = Dice(state: seed)
        var strokes: [(line: Int, points: [SIMD2<Double>])] = []
        for line in 0..<Self.lines {
            var x = 2.0 + (line % 7 == 0 ? 0.9 : 0) + dice.between(0, 0.12)
            let base = Self.first + Double(line) * Self.pitch
            let end = line % 7 == 6 || line == Self.lines - 1 ? Size.pageWide * 0.52 : Size.pageWide - 2.3
            while x < end - 0.6 {
                let height = 0.29 * dice.between(0.92, 1.08), drift = dice.between(-0.03, 0.03)
                var word: [SIMD2<Double>] = []
                for _ in 0..<Int(dice.between(2, 9)) where x < end {
                    let letter = Self.letters[Int(dice.between(0, Double(Self.letters.count) - 0.01))]
                    for p in letter {
                        let q = p + SIMD2(dice.between(-0.04, 0.04), dice.between(-0.05, 0.05))
                        word.append([x + (q.x + 0.28 * q.y) * height * 0.95, base + drift - q.y * height])
                    }
                    x += letter.last!.x * height * 0.95
                }
                strokes.append((line, Self.smooth(word)))
                x += dice.between(0.24, 0.40)
            }
        }
        var sum = 0
        self.strokes = strokes
        ends = strokes.map { sum += $0.points.count; return sum }
        total = sum
    }

    func point(at progress: Double) -> At {
        let index = min(max(Int(progress * Double(total)), 0), total - 1)
        let stroke = ends.firstIndex { index < $0 }!
        let inside = index - (stroke == 0 ? 0 : ends[stroke - 1])
        let p = strokes[stroke].points[inside]
        return At(x: p.x, y: p.y, lifted: inside < 2)
    }

    /// The line the pencil is in.
    func line(at progress: Double) -> Int {
        let index = min(max(Int(progress * Double(total)), 0), total - 1)
        return strokes[ends.firstIndex { index < $0 }!].line
    }

    /// A Catmull-Rom curve through the points.
    private static func smooth(_ points: [SIMD2<Double>]) -> [SIMD2<Double>] {
        var out: [SIMD2<Double>] = []
        for i in 0..<points.count - 1 {
            let a = points[max(i - 1, 0)], b = points[i], c = points[i + 1], d = points[min(i + 2, points.count - 1)]
            for k in 0..<5 {
                let t = Double(k) / 5
                let one = 2 * b, two = (c - a) * t
                let three = (2 * a - 5 * b + 4 * c - d) * (t * t), four = (3 * b - a - 3 * c + d) * (t * t * t)
                out.append(0.5 * (one + two + three + four))
            }
        }
        out.append(points.last!)
        return out
    }
}

/// The same numbers every time, so the page does not change between two pictures.
struct Dice {
    var state: UInt64
    mutating func between(_ low: Double, _ high: Double) -> Double {
        state = state &* 6364136223846793005 &+ 1442695040888963407
        return low + (high - low) * Double(state >> 40) / Double(1 << 24)
    }
}
