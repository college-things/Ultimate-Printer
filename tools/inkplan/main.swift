import Foundation
import CoreGraphics

// Command-line bridge to Inkwell. Compiled together with Inkwell's own sources (see build.sh).
//
//   inkplan plan --hand handwriting --text notes.txt --pages grid-a,grid-b --out dir [--seed 1] [--size 1.0] [--no-check]
//       Lays the text out as the app would, and writes for each page the flat ink (PNG, white = ink),
//       where each word went (JSON) and the app's own picture of the page (JPEG).
//   inkplan scan --photo spread.jpg [--crop x,y,w,h] --name left --out dir
//       Finds the printed grid on a photo of one page. Writes its mesh (usable as a page for `plan`),
//       the cut photo, and the ink found on it laid flat.
//   inkplan read --plan page1.json --ink page1.ink.png --out dir
//       Reads the plan's words back from ink and lists those that do not read as written.

func value(_ name: String, _ fallback: String? = nil) -> String? {
    let arguments = CommandLine.arguments
    guard let index = arguments.firstIndex(of: "--" + name), index + 1 < arguments.count else { return fallback }
    return arguments[index + 1]
}

func fail(_ message: String) -> Never {
    FileHandle.standardError.write((message + "\n").data(using: .utf8)!)
    exit(1)
}

func writeJSON(_ object: Any, to url: URL) throws {
    try JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys]).write(to: url)
}

func meshJSON(_ mesh: PageMesh) -> [String: Any] {
    var result: [String: Any] = [
        "xCoefficients": mesh.xCoefficients, "yCoefficients": mesh.yCoefficients,
        "uRange": [mesh.uRange.lowerBound, mesh.uRange.upperBound],
        "vRange": [mesh.vRange.lowerBound, mesh.vRange.upperBound]
    ]
    if let margin = mesh.marginU { result["marginU"] = margin }
    if let step = mesh.rowStep { result["rowStep"] = step }
    return result
}

@main struct InkPlan {
    static func main() throws {
        let gallery = URL(fileURLWithPath: value("gallery", ProcessInfo.processInfo.environment["INKWELL_GALLERY"]
            ?? NSHomeDirectory() + "/Projects/handwriter_ai/Inkwell/Resources/Gallery")!)
        guard CommandLine.arguments.count > 1, let out = value("out") else { fail("usage: inkplan plan|scan ... --out dir") }
        let folder = URL(fileURLWithPath: out)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)

        switch CommandLine.arguments[1] {
        case "plan":
            guard let textPath = value("text") else { fail("--text is required") }
            WordBank.searchDirectory = gallery
            let hand = value("hand", "handwriting")!
            let handURL = hand.hasSuffix(".json") ? URL(fileURLWithPath: hand) : gallery.appendingPathComponent(hand + ".json")
            let style = try JSONDecoder().decode(HandwritingStyle.self, from: Data(contentsOf: handURL))
            let pages = try value("pages", "grid-a,grid-e")!.split(separator: ",").map { name -> PageBackground in
                // A mesh written by `scan` works too: give its path without the extension.
                let base = name.contains("/") ? URL(fileURLWithPath: String(name)) : gallery.appendingPathComponent(String(name))
                return PageBackground(jpegData: try Data(contentsOf: base.appendingPathExtension("jpg")),
                                      mesh: try JSONDecoder().decode(PageMesh.self, from: Data(contentsOf: base.appendingPathExtension("json"))))
            }
            var settings = WritingSettings()
            settings.seed = UInt64(value("seed", "1")!) ?? 1
            settings.writingSize = Double(value("size", "1.0")!) ?? 1
            if CommandLine.arguments.contains("--no-corrections") { settings.corrections = false }

            NotebookRenderer.planObserver = { plan in
                let name = "page\(plan.index + 1)"
                guard let png = InkCorpus.encodeAlpha(plan.ink) else { return }
                try? png.write(to: folder.appendingPathComponent(name + ".ink.png"))
                let area = plan.area
                var page: [String: Any] = [
                    "index": plan.index,
                    "cellPixels": PageScanner.canonicalCell,
                    "u": [area.u.lowerBound, area.u.upperBound], "v": [area.v.lowerBound, area.v.upperBound],
                    "left": area.left, "right": area.right, "top": area.top, "bottom": area.bottom,
                    "marginOnRight": area.marginOnRight,
                    "strokePixels": style.metrics?.strokePixels ?? 6,
                    "words": plan.words.map { word in
                        ["text": word.text, "x": word.x, "baseline": word.baseline, "width": word.width,
                         "height": word.height, "drop": word.drop, "correction": word.isCorrection] as [String: Any]
                    }
                ]
                if let step = area.rowStep { page["rowStep"] = step }
                try? writeJSON(page, to: folder.appendingPathComponent(name + ".json"))
            }
            let result = try NotebookRenderer.generate(text: try String(contentsOfFile: textPath, encoding: .utf8),
                                                       template: NotebookTemplate(name: "plan", pages: pages), style: style,
                                                       settings: settings, checkWords: !CommandLine.arguments.contains("--no-check"))
            for page in result.pages {
                try page.jpegData.write(to: folder.appendingPathComponent("page\(page.index + 1).jpg"))
            }
            try writeJSON(["pages": result.pages.count, "fallbackCharacters": result.fallbackCharacters.sorted(),
                           "doubtfulWords": result.doubtfulWords], to: folder.appendingPathComponent("job.json"))
            print("pages \(result.pages.count), doubtful words \(result.doubtfulWords.count)")

        case "scan":
            // One page per call. The machine knows where each page of the spread lies, so it cuts the photo
            // itself with --crop x,y,width,height (photo pixels) and keeps the offset.
            guard let photo = value("photo"), let data = try? Data(contentsOf: URL(fileURLWithPath: photo)),
                  var image = PageScanner.decode(data, maxPixel: 6_000) else { fail("--photo must be a readable image") }
            var origin = (x: 0, y: 0)
            if let crop = value("crop") {
                let numbers = crop.split(separator: ",").compactMap { Int($0) }
                guard numbers.count == 4, let part = image.cropping(to: CGRect(x: numbers[0], y: numbers[1], width: numbers[2], height: numbers[3])) else {
                    fail("--crop needs x,y,width,height inside the photo")
                }
                image = part
                origin = (numbers[0], numbers[1])
            }
            guard let scan = PageScanner.scan(image: image) else { fail("no page found on the photo") }
            let name = value("name", "page")!
            var mesh = meshJSON(scan.mesh)
            mesh["cropX"] = origin.x
            mesh["cropY"] = origin.y
            mesh["photoWidth"] = image.width
            mesh["photoHeight"] = image.height
            mesh["cellPixels"] = PageScanner.canonicalCell
            // How much of the page already carries writing, so a blank page can be told from a written one.
            mesh["writingCoverage"] = PageScanner.writingCoverage(scan)
            try writeJSON(mesh, to: folder.appendingPathComponent(name + ".json"))
            if let jpeg = NotebookGallery.encodeJPEG(image, quality: 0.92) { try jpeg.write(to: folder.appendingPathComponent(name + ".jpg")) }
            // The pen's ink as it lies on the flat page, printed lines left out: what was really written.
            let flat = PageScanner.flatten(scan.ink, mesh: scan.mesh, u: scan.mesh.uRange, v: scan.mesh.vRange)
            if let png = InkCorpus.encodeAlpha(flat) { try png.write(to: folder.appendingPathComponent(name + ".ink.png")) }
            print("cells \(scan.mesh.uRange) x \(scan.mesh.vRange), written \(mesh["writingCoverage"]!)")

        case "read":
            // Reads each word of a plan back from ink (a photo's, or the plan's own) and lists the ones that do not read.
            guard let planPath = value("plan"), let inkPath = value("ink"),
                  let planData = try? Data(contentsOf: URL(fileURLWithPath: planPath)),
                  let plan = try JSONSerialization.jsonObject(with: planData) as? [String: Any],
                  let words = plan["words"] as? [[String: Any]],
                  let inkData = try? Data(contentsOf: URL(fileURLWithPath: inkPath)), let ink = InkCorpus.decodeAlpha(inkData) else {
                fail("--plan page.json and --ink page.ink.png are required")
            }
            // The ink may cover a different stretch of the grid than the plan: --shift dx,dy in pixels moves plan to ink.
            let shift = (value("shift", "0,0")!).split(separator: ",").compactMap { Double($0) }
            var results: [[String: Any]] = []
            for (index, word) in words.enumerated() {
                guard let text = word["text"] as? String, let x = word["x"] as? Double, let baseline = word["baseline"] as? Double,
                      let width = word["width"] as? Double, let height = word["height"] as? Double, let drop = word["drop"] as? Double else { continue }
                let letters = text.filter(\.isLetter)
                guard letters.count >= 3, letters.count == text.filter({ !$0.isPunctuation }).count else { continue }
                let pad = 6.0
                let x0 = max(0, Int(x + shift[0] - pad)), y0 = max(0, Int(baseline - drop + shift[1] - pad))
                let x1 = min(ink.width, Int(x + shift[0] + width + pad)), y1 = min(ink.height, Int(baseline - drop + shift[1] + height + pad))
                guard x1 - x0 > 8, y1 - y0 > 8 else { continue }
                var crop = Plane(width: x1 - x0, height: y1 - y0)
                for y in y0..<y1 { for px in x0..<x1 { crop[px - x0, y - y0] = ink[px, y] } }
                let label = text.trimmingCharacters(in: .punctuationCharacters)
                let reading = PageReader.reading(crop) ?? ""
                results.append(["index": index, "text": text, "reading": reading,
                                "distance": PageReader.textDistance(reading, label), "matches": PageReader.wordMatches(crop, label: label)])
            }
            try writeJSON(["words": results], to: folder.appendingPathComponent(value("name", "read")! + ".json"))
            let failed = results.filter { !($0["matches"] as? Bool ?? false) }.count
            print("read \(results.count) words, \(failed) did not match")

        default:
            fail("unknown command \(CommandLine.arguments[1])")
        }
    }
}
