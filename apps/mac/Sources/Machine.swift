import AppKit
import SceneKit
import simd

/// The plotter, the notebook and the straps, built from boxes, rods and two meshes that bend.
@MainActor
final class Machine {
    static let shared = Machine()

    let scene = SCNScene()
    let eye = SCNNode()
    let script = Script()

    private let bed = SCNNode(), gantry = SCNNode(), head = SCNNode()
    private let notebook = SCNNode(), sheet = SCNNode(), ink = SCNNode(), check = SCNNode()
    private let key = SCNNode()
    private let straps = Size.straps.map { _ in SCNNode() }
    private let paper: [SCNMaterial], rubber: SCNMaterial
    private var inkRows: [SCNNode] = []
    private var last: Pose?

    init() {
        paper = [Self.paper(Paper.picture(script: script)), Self.paper(Paper.picture(script: nil, back: true))]
        rubber = Self.material(NSColor(srgbRed: 0.50, green: 0.66, blue: 0.82, alpha: 1), rough: 0.35)
        rubber.transparent.contents = NSColor(white: 1, alpha: 0.72)

        frame()
        table()
        lights()
        book()
        mark()
        bed.addChildNode(sheet)
        straps.forEach(bed.addChildNode)
        scene.rootNode.addChildNode(bed)
        scene.rootNode.addChildNode(gantry)

        eye.camera = SCNCamera()
        eye.camera?.zNear = 1
        eye.camera?.zFar = 300
        scene.rootNode.addChildNode(eye)
        look(.page, wide: 1.4)
        show(Pose())
    }

    // MARK: Moving

    func show(_ pose: Pose) {
        guard pose != last else { return }
        SCNTransaction.begin()
        SCNTransaction.disableActions = true
        bed.position.z = pose.bed
        gantry.position.y = pose.head.y
        head.position.x = pose.head.x
        notebook.eulerAngles.z = -pose.tilt
        notebook.position.y = pose.lift

        let writing = pose.written < 1
        ink.isHidden = !writing
        sheet.isHidden = writing
        if writing { reveal(pose.written) }
        if !writing, last?.turn != pose.turn || last?.tilt != pose.tilt || last?.lift != pose.lift || sheet.geometry == nil {
            sheet.geometry = Mesh.sheet(Sheet.points(turn: pose.turn, tilt: pose.tilt, lift: pose.lift), materials: paper)
        }
        if last?.pull != pose.pull || last?.open != pose.open || straps[0].geometry == nil {
            let band = Mesh.band(Strap.line(pull: pose.pull, open: pose.open), wide: Strap.wide, thick: Strap.thick, material: rubber)
            for (strap, x) in zip(straps, Size.straps) { strap.geometry = band; strap.position.x = x }
        }
        check.isHidden = pose.check <= 0
        let pop = pose.check * (1 + 0.25 * sin(.pi * pose.check))
        check.scale = SCNVector3(pop, pop, pop)
        SCNTransaction.commit()
        last = pose
    }

    /// The lines written so far; the pencil stands at the end of the last one.
    private func reveal(_ progress: Double) {
        let at = script.point(at: progress), line = script.line(at: progress)
        for (row, node) in inkRows.enumerated() {
            let wide = row < line ? Size.pageWide : row == line && progress > 0 ? min(at.x + 0.02, Size.pageWide) : 0
            node.isHidden = wide <= 0
            guard wide > 0, let plane = node.geometry as? SCNPlane, plane.width != wide else { continue }
            plane.width = wide
            plane.firstMaterial?.diffuse.contentsTransform = SCNMatrix4MakeScale(wide / Size.pageWide, 1, 1)
            node.position.x = Size.spine + wide / 2
        }
    }

    // MARK: Looking

    enum View { case page, writing }

    /// `wide` is the picture's width over its height; a narrow picture is taken from further away.
    func look(_ view: View, wide: Double) {
        let target: SIMD3<Double>, from: SIMD3<Double>, need: Double, least: Double
        switch view {
        case .page: (target, from, need, least) = ([-3.0, 2.9, -2.0], [0.30, 0.78, 0.86], 46, 33)
        case .writing: (target, from, need, least) = ([0, 0.6, -12.5], [0.30, 0.90, 0.86], 43, 32)
        }
        let field = 26.0
        eye.camera?.fieldOfView = field
        eye.camera?.projectionDirection = .vertical
        let tall = max(need / max(wide, 0.4), least)
        let at = target + simd_normalize(from) * (tall / 2 / tan(field / 2 * .pi / 180))
        eye.position = SCNVector3(at.x, at.y, at.z)
        eye.look(at: SCNVector3(target.x, target.y, target.z), up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
        check.orientation = eye.orientation
    }

    func dark(_ dark: Bool) {
        scene.lightingEnvironment.intensity = dark ? 0.62 : 0.80
        key.light?.intensity = dark ? 430 : 560
    }

    // MARK: Building

    private func lights() {
        let light = SCNLight()
        light.type = .directional
        light.castsShadow = true
        light.shadowMode = .forward
        light.shadowColor = NSColor(white: 0, alpha: 0.32)
        light.shadowRadius = 12
        light.shadowSampleCount = 32
        light.shadowMapSize = CGSize(width: 2048, height: 2048)
        light.automaticallyAdjustsShadowProjection = false
        light.orthographicScale = 34
        light.zNear = 1
        light.zFar = 140
        light.shadowBias = 2
        key.light = light
        key.position = SCNVector3(-26, 52, 22)
        key.look(at: SCNVector3(0, 0, -6), up: SCNVector3(0, 1, 0), localFront: SCNVector3(0, 0, -1))
        scene.rootNode.addChildNode(key)
        scene.lightingEnvironment.contents = Paper.room()
        dark(false)
    }

    /// The table is not drawn, only the shadows on it, so the picture stands on the window's own colour.
    private func table() {
        let plane = SCNPlane(width: 200, height: 200)
        let material = SCNMaterial()
        material.lightingModel = .shadowOnly
        plane.materials = [material]
        let floor = SCNNode(geometry: plane)
        floor.eulerAngles.x = -.pi / 2
        floor.position.y = Size.floor
        floor.castsShadow = false
        scene.rootNode.addChildNode(floor)
    }

    /// The notebook under the written sheet, with the next page still empty, and the lines of the page being written.
    private func book() {
        let middle = Size.pageBack + Size.pageLong / 2
        notebook.addChildNode(Self.box(Size.pageWide, Size.notebook, Size.pageLong, Self.material(NSColor(white: 0.90, alpha: 1), rough: 0.9),
                                       round: 0.05, at: [Size.pageWide / -2, Size.notebook / 2, middle]))
        let next = SCNPlane(width: Size.pageWide - 0.04, height: Size.pageLong - 0.04)
        next.materials = [Self.paper(Paper.picture(script: nil))]
        let page = SCNNode(geometry: next)
        page.eulerAngles.x = -.pi / 2
        page.position = SCNVector3(Size.pageWide / -2, Size.notebook + 0.006, middle)
        notebook.addChildNode(page)
        notebook.position.x = Size.spine + Size.pageWide
        bed.addChildNode(notebook)

        for row in 0..<Script.lines {
            let material = SCNMaterial()
            material.lightingModel = .constant
            material.diffuse.contents = Paper.ink(script: script, row: row)
            material.diffuse.mipFilter = .linear
            material.diffuse.maxAnisotropy = 16
            material.writesToDepthBuffer = false
            let plane = SCNPlane(width: 0.01, height: Paper.rowTall)
            plane.materials = [material]
            let node = SCNNode(geometry: plane)
            node.castsShadow = false
            node.eulerAngles.x = -.pi / 2
            let base = Script.first + Double(row) * Script.pitch
            node.position = SCNVector3(0, Size.notebook + 0.02, Size.pageBack + base + Paper.rowTall / 2 - Paper.rowUp)
            inkRows.append(node)
            ink.addChildNode(node)
        }
        bed.addChildNode(ink)
    }

    private func frame() {
        let steel = Self.material(NSColor(white: 0.78, alpha: 1), rough: 0.22, metal: 1)
        let dark = Self.material(NSColor(white: 0.24, alpha: 1), rough: 0.55)
        let blue = Self.material(NSColor(srgbRed: 0.10, green: 0.42, blue: 0.62, alpha: 1), rough: 0.5)
        let body = Self.material(NSColor(white: 0.15, alpha: 1), rough: 0.45)

        // What stands still: the feet, the rails for the plate, the portal.
        let fixed = scene.rootNode
        for x in [-6.5, 6.5] {
            fixed.addChildNode(Self.rod(0.45, 48, steel, at: [x, -3.4, -12], along: .z))
            fixed.addChildNode(Self.box(3.0, 4.6, 2.2, blue, round: 0.35, at: [x, -4.7, 11.6]))
            fixed.addChildNode(Self.box(3.0, 4.6, 2.2, blue, round: 0.35, at: [x, -4.7, -36]))
        }
        fixed.addChildNode(Self.rod(0.4, 17, steel, at: [0, -5.6, 11.6], along: .x))
        for x in [-1.0, 1.0] {
            fixed.addChildNode(Self.box(3.2, 34, 1.0, dark, round: 0.12, at: [x * 18.2, 10, Size.gantry - 3.4]))
            fixed.addChildNode(Self.box(4.2, 4.2, 4.2, body, round: 0.3, at: [x * 15.1, -4.9, Size.gantry]))
            fixed.addChildNode(Self.rod(0.4, 30, steel, at: [x * 14.1, 11, Size.gantry], along: .y))
            fixed.addChildNode(Self.rod(0.4, 30, steel, at: [x * 16.2, 11, Size.gantry], along: .y))
        }
        fixed.addChildNode(Self.box(39.6, 3.4, 1.0, dark, round: 0.12, at: [0, 28.5, Size.gantry - 3.4]))
        fixed.addChildNode(Self.box(39.6, 2.4, 1.0, dark, round: 0.12, at: [0, -5.8, Size.gantry - 3.4]))

        // What goes up and down: the rods with the head, at a height where the pencil's tip is y 0.
        for y in [4.6, 9.1] { gantry.addChildNode(Self.rod(0.4, 30, steel, at: [0, y, Size.gantry], along: .x)) }
        gantry.addChildNode(Self.box(30, 0.6, 0.12, body, round: 0, at: [0, 6.9, Size.gantry]))
        for x in [-1.0, 1.0] { gantry.addChildNode(Self.box(4.4, 6.8, 2.6, blue, round: 0.4, at: [x * 15.1, 6.9, Size.gantry])) }
        head.addChildNode(Self.box(5.0, 6.4, 1.3, blue, round: 0.3, at: [0, 6.9, Size.gantry + 1.0]))
        head.addChildNode(Self.box(3.0, 4.6, 1.2, body, round: 0.25, at: [0, 6.2, Size.gantry + 2.1]))
        head.addChildNode(Self.box(1.7, 1.0, 1.7, body, round: 0.25, at: [0, 4.6, Size.gantry + Size.tip]))
        head.addChildNode(Self.box(1.7, 1.0, 1.7, body, round: 0.25, at: [0, 7.8, Size.gantry + Size.tip]))
        head.addChildNode(pencil())
        gantry.addChildNode(head)

        // The plate on its springs and carriage.
        let aluminium = Self.material(NSColor(white: 0.88, alpha: 1), rough: 0.38, metal: 0.7)
        bed.addChildNode(Self.box(Size.plate, Size.plateThick, Size.plate, aluminium, round: 0.12, at: [0, -Size.plateThick / 2, 0]))
        bed.addChildNode(Self.box(18, 0.8, 18, dark, round: 0.2, at: [0, -1.9, 0]))
        for x in [-1.0, 1.0] {
            for z in [-1.0, 1.0] {
                bed.addChildNode(Self.rod(0.38, 1.4, steel, at: [x * 10.2, -1.0, z * 10.2], along: .y))
                bed.addChildNode(Self.rod(0.30, 0.12, steel, at: [x * 10.2, 0.05, z * 10.2], along: .y))
                bed.addChildNode(Self.box(3.4, 0.8, 3.0, dark, round: 0.2, at: [x * 9.0, -1.9, z * 9.2]))
            }
            bed.addChildNode(Self.box(2.4, 1.6, 9, body, round: 0.2, at: [x * 6.5, -3.0, 0]))
        }
    }

    private func pencil() -> SCNNode {
        let paint = Self.material(NSColor(srgbRed: 0.93, green: 0.62, blue: 0.10, alpha: 1), rough: 0.35)
        let wood = Self.material(NSColor(srgbRed: 0.85, green: 0.68, blue: 0.48, alpha: 1), rough: 0.8)
        let lead = Self.material(NSColor(white: 0.16, alpha: 1), rough: 0.4)
        let stick = SCNCylinder(radius: 0.37, height: 11)
        stick.radialSegmentCount = 6
        let parts: [(SCNGeometry, Double, [SCNMaterial])] = [
            (stick, 7.35, [paint, wood, wood]),
            (SCNCone(topRadius: 0.37, bottomRadius: 0.09, height: 1.5), 1.10, [wood]),
            (SCNCone(topRadius: 0.09, bottomRadius: 0.02, height: 0.35), 0.175, [lead]),
        ]
        let node = SCNNode()
        for (shape, y, materials) in parts {
            shape.materials = materials
            let part = SCNNode(geometry: shape)
            part.position.y = y
            node.addChildNode(part)
        }
        node.position.z = Size.gantry + Size.tip
        return node
    }

    private func mark() {
        let circle = NSBezierPath(ovalIn: NSRect(x: -2.6, y: -2.6, width: 5.2, height: 5.2))
        circle.flatness = 0.01
        let disc = SCNShape(path: circle, extrusionDepth: 0.4)
        disc.chamferRadius = 0.12
        disc.materials = [Self.material(NSColor(srgbRed: 0.16, green: 0.70, blue: 0.36, alpha: 1), rough: 0.5)]
        let path = NSBezierPath()
        for (index, p) in [(-1.35, -0.10), (-0.92, 0.33), (-0.35, -0.25), (1.02, 1.13), (1.45, 0.70), (-0.35, -1.11)].enumerated() {
            let point = NSPoint(x: p.0, y: p.1)
            if index == 0 { path.move(to: point) } else { path.line(to: point) }
        }
        path.close()
        let tick = SCNShape(path: path, extrusionDepth: 0.3)
        let white = SCNMaterial()
        white.lightingModel = .constant
        white.diffuse.contents = NSColor.white
        tick.materials = [white]
        let front = SCNNode(geometry: tick)
        front.position.z = 0.2
        check.addChildNode(SCNNode(geometry: disc))
        check.addChildNode(front)
        check.position = SCNVector3(0, 5.2, 0)
        bed.addChildNode(check)
    }

    // MARK: Pieces

    private enum Axis { case x, y, z }

    private static func material(_ colour: NSColor, rough: Double, metal: Double = 0) -> SCNMaterial {
        let material = SCNMaterial()
        material.lightingModel = .physicallyBased
        material.diffuse.contents = colour
        material.roughness.contents = rough
        material.metalness.contents = metal
        return material
    }

    private static func paper(_ picture: CGImage) -> SCNMaterial {
        let material = material(.white, rough: 0.95)
        material.diffuse.contents = picture
        material.diffuse.mipFilter = .linear
        material.diffuse.maxAnisotropy = 16
        return material
    }

    private static func box(_ x: Double, _ y: Double, _ z: Double, _ material: SCNMaterial, round: Double, at: SIMD3<Double>) -> SCNNode {
        let shape = SCNBox(width: x, height: y, length: z, chamferRadius: round)
        shape.chamferSegmentCount = 4
        shape.materials = [material]
        let node = SCNNode(geometry: shape)
        node.position = SCNVector3(at.x, at.y, at.z)
        return node
    }

    private static func rod(_ radius: Double, _ long: Double, _ material: SCNMaterial, at: SIMD3<Double>, along: Axis) -> SCNNode {
        let shape = SCNCylinder(radius: radius, height: long)
        shape.radialSegmentCount = 28
        shape.materials = [material]
        let node = SCNNode(geometry: shape)
        node.position = SCNVector3(at.x, at.y, at.z)
        if along == .x { node.eulerAngles.z = .pi / 2 } else if along == .z { node.eulerAngles.x = .pi / 2 }
        return node
    }
}

/// Meshes made anew for every picture while something bends.
@MainActor
private enum Mesh {
    static func sheet(_ points: [SIMD3<Double>], materials: [SCNMaterial]) -> SCNGeometry {
        let wide = Sheet.across + 1, tall = Sheet.along + 1
        var places: [SIMD3<Float>] = [], normals: [SIMD3<Float>] = [], texture: [SIMD2<Float>] = []
        for side in [1.0, -1.0] {
            for row in 0..<tall {
                for column in 0..<wide {
                    let right = points[row * wide + min(column + 1, wide - 1)] - points[row * wide + max(column - 1, 0)]
                    let near = points[min(row + 1, tall - 1) * wide + column] - points[max(row - 1, 0) * wide + column]
                    let normal = simd_normalize(simd_cross(near, right)) * side
                    places.append(SIMD3<Float>(points[row * wide + column] + normal * 0.004))
                    normals.append(SIMD3<Float>(normal))
                    let u = Float(column) / Float(wide - 1)
                    texture.append([side > 0 ? u : 1 - u, Float(row) / Float(tall - 1)])
                }
            }
        }
        func triangles(_ offset: Int, turned: Bool) -> [Int32] {
            var out: [Int32] = []
            for row in 0..<tall - 1 {
                for column in 0..<wide - 1 {
                    let a = Int32(offset + row * wide + column), b = a + 1, c = a + Int32(wide), d = c + 1
                    out += turned ? [a, b, c, b, d, c] : [a, c, b, b, c, d]
                }
            }
            return out
        }
        let geometry = SCNGeometry(sources: [source(places, .vertex), source(normals, .normal), source(texture, .texcoord)],
                                   elements: [SCNGeometryElement(indices: triangles(0, turned: false), primitiveType: .triangles),
                                              SCNGeometryElement(indices: triangles(wide * tall, turned: true), primitiveType: .triangles)])
        geometry.materials = materials
        return geometry
    }

    /// A band with a rectangular section along a line in the (z, y) plane.
    static func band(_ line: [SIMD2<Double>], wide: Double, thick: Double, material: SCNMaterial) -> SCNGeometry {
        var places: [SIMD3<Float>] = [], normals: [SIMD3<Float>] = [], indices: [Int32] = []
        let half = wide / 2, deep = thick / 2
        // Four faces, each with its own points, so the edges stay sharp.
        let faces: [(SIMD2<Double>, SIMD2<Double>, SIMD2<Double>)] = [([-half, deep], [half, deep], [0, 1]), ([half, -deep], [-half, -deep], [0, -1]),
                                                                       ([half, deep], [half, -deep], [1, 0]), ([-half, -deep], [-half, deep], [-1, 0])]
        for (from, to, out) in faces {
            let start = Int32(places.count)
            for i in line.indices {
                let way = simd_normalize(line[min(i + 1, line.count - 1)] - line[max(i - 1, 0)])
                let up = SIMD2(-way.y, way.x)                        // as (z, y)
                for corner in [from, to] {
                    let at = line[i] + up * corner.y
                    places.append([Float(corner.x), Float(at.y), Float(at.x)])
                    normals.append([Float(out.x), Float(up.y * out.y), Float(up.x * out.y)])
                }
                if i > 0 {
                    let a = start + Int32(i - 1) * 2
                    indices += [a, a + 2, a + 1, a + 1, a + 2, a + 3]
                }
            }
        }
        let geometry = SCNGeometry(sources: [source(places, .vertex), source(normals, .normal)],
                                   elements: [SCNGeometryElement(indices: indices, primitiveType: .triangles)])
        geometry.materials = [material]
        return geometry
    }

    private static func source<V: SIMD>(_ values: [V], _ semantic: SCNGeometrySource.Semantic) -> SCNGeometrySource where V.Scalar == Float {
        SCNGeometrySource(data: values.withUnsafeBytes { Data($0) }, semantic: semantic, vectorCount: values.count, usesFloatComponents: true,
                          componentsPerVector: V.scalarCount, bytesPerComponent: 4, dataOffset: 0, dataStride: MemoryLayout<V>.stride)
    }
}

/// The page's squares and the strokes on it, drawn once.
enum Paper {
    static let rowTall = 1.25, rowUp = 0.8               // a line's picture reaches this far above its base
    private static let dots = 90.0                        // to a centimetre

    static func picture(script: Script?, back: Bool = false) -> CGImage {
        let context = canvas(Size.pageWide, Size.pageLong)
        context.setFillColor(CGColor(srgbRed: 0.985, green: 0.982, blue: 0.970, alpha: 1))
        context.fill(CGRect(x: 0, y: 0, width: Size.pageWide, height: Size.pageLong))
        context.setStrokeColor(CGColor(srgbRed: 0.52, green: 0.62, blue: 0.80, alpha: 0.62))
        context.setLineWidth(0.022)
        for x in stride(from: 0.25, to: Size.pageWide, by: 0.5) { context.addLines(between: [CGPoint(x: x, y: 0), CGPoint(x: x, y: Size.pageLong)]) }
        for y in stride(from: 0.5, to: Size.pageLong, by: 0.5) { context.addLines(between: [CGPoint(x: 0, y: y), CGPoint(x: Size.pageWide, y: y)]) }
        context.strokePath()
        let margin = back ? 2.0 : Size.pageWide - 2.0
        context.setStrokeColor(CGColor(srgbRed: 0.88, green: 0.36, blue: 0.38, alpha: 0.75))
        context.setLineWidth(0.035)
        context.addLines(between: [CGPoint(x: margin, y: 0), CGPoint(x: margin, y: Size.pageLong)])
        context.strokePath()
        if let script { draw(script.strokes.map(\.points), in: context) }
        return context.makeImage()!
    }

    static func ink(script: Script, row: Int) -> CGImage {
        let context = canvas(Size.pageWide, rowTall)
        context.translateBy(x: 0, y: rowUp - Script.first - Double(row) * Script.pitch)
        draw(script.strokes.filter { $0.line == row }.map(\.points), in: context)
        return context.makeImage()!
    }

    private static func draw(_ strokes: [[SIMD2<Double>]], in context: CGContext) {
        context.setStrokeColor(CGColor(srgbRed: 0.17, green: 0.18, blue: 0.21, alpha: 0.88))
        context.setLineWidth(0.046)
        context.setLineCap(.round)
        context.setLineJoin(.round)
        for stroke in strokes { context.addLines(between: stroke.map { CGPoint(x: $0.x, y: $0.y) }); context.strokePath() }
    }

    /// Centimetres from the top left corner.
    private static func canvas(_ wide: Double, _ tall: Double) -> CGContext {
        let context = bitmap(Int(wide * dots), Int(tall * dots))
        context.translateBy(x: 0, y: tall * dots)
        context.scaleBy(x: dots, y: -dots)
        return context
    }

    private static func bitmap(_ wide: Int, _ tall: Int) -> CGContext {
        CGContext(data: nil, width: wide, height: tall, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    }

    /// What the metal reflects: a bright room with two soft lamps.
    static func room() -> CGImage {
        let context = bitmap(512, 256)
        let greys = [CGColor(gray: 0.42, alpha: 1), CGColor(gray: 0.62, alpha: 1), CGColor(gray: 0.92, alpha: 1)] as CFArray
        context.drawLinearGradient(CGGradient(colorsSpace: nil, colors: greys, locations: [0, 0.5, 1])!, start: .zero, end: CGPoint(x: 0, y: 256), options: [])
        context.setShadow(offset: .zero, blur: 24, color: CGColor(gray: 1, alpha: 1))
        context.setFillColor(CGColor(gray: 1, alpha: 1))
        context.fill(CGRect(x: 60, y: 160, width: 110, height: 50))
        context.fill(CGRect(x: 320, y: 170, width: 90, height: 40))
        return context.makeImage()!
    }
}
