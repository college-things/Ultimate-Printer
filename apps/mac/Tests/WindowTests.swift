import Foundation
import simd
import Testing

/// The engine's answer, as docs/PAGES.md gives it, with a few things changed.
private func state(_ stage: String, written: Int = 1, sees: String? = nil, hint: String = "", error: String = "") throws -> EngineState {
    let swap = sees.map { #"{"sees": "\#($0)", "steady": 1, "steady_needed": 3, "ready_in": null, "hint": "\#(hint)"}"# } ?? "null"
    let json = """
    {"stage": "\(stage)", "error": "\(error)", "said": "", "plotter": {"connected": true, "homed": true}, "phone": {"connected": false}, "calibrated": true,
     "pencil": "learned", "lift_speed": 10, "page": null, "report": null, "job": {"state": "idle"}, "pictures": {"swap": 1.5},
     "pages": {"now": 2, "total": 4, "written": \(written), "rest_characters": 1240, "minutes_left": 22, "rest_text": ""}, "swap": \(swap)}
    """
    return try JSONDecoder().decode(EngineState.self, from: Data(json.utf8))
}

/// Everything said while one state after another holds for some seconds.
private func listen(_ story: [(EngineState, Double)]) -> [(at: Double, news: Herald.News)] {
    var herald = Herald(), said: [(Double, Herald.News)] = [], now = 0.0
    for (state, seconds) in story {
        for _ in 0..<Int(seconds * 2) {
            if let news = herald.hear(state, at: now) { said.append((now, news)) }
            now += 0.5
        }
    }
    return said
}

@Suite struct Speaking {
    @Test func anEngineWithoutPagesIsUnderstood() throws {
        let old = #"{"stage": "homed", "error": "", "said": "", "plotter": {"connected": true, "homed": true}, "phone": {"connected": false}, "calibrated": true, "job": {"state": "idle"}, "pictures": {}}"#
        #expect(try JSONDecoder().decode(EngineState.self, from: Data(old.utf8)).pages == nil)
    }

    @Test func aWholeRunIsToldOnce() throws {
        let said = listen([(try state("write", written: 0), 5), (try state("swap", sees: "same"), 6), (try state("swap", sees: "hand"), 8), (try state("swap", sees: "new"), 3),
                           (try state("look", sees: "new"), 3), (try state("starting", sees: "new"), 5), (try state("write"), 5), (try state("finished", written: 2), 60)])
        #expect(said.map(\.news) == [.swap(page: 1, of: 4), .starting, .finished(pages: 2)])
    }

    @Test func theRequestComesBackEveryHalfMinuteFiveTimes() throws {
        let said = listen([(try state("write", written: 0), 1), (try state("swap", sees: "same"), 600)])
        #expect(said.map(\.news) == [.swap(page: 1, of: 4)] + Array(repeating: .waiting, count: 5))
        #expect(zip(said, said.dropFirst()).allSatisfy { $1.at - $0.at == 30 })
    }

    @Test func aHandMayTurnThePageInPeace() throws {
        let said = listen([(try state("write", written: 0), 1), (try state("swap", sees: "same"), 5), (try state("swap", sees: "hand"), 11)])
        #expect(said.count == 1)
    }

    @Test func complaintsKeepTwentySecondsApartAndEnd() throws {
        let said = listen([(try state("write", written: 0), 1), (try state("swap", sees: "hand"), 5), (try state("swap", sees: "crooked"), 900)])
        let complaints = said.filter { $0.news == .crooked }
        #expect(complaints.count == 5)
        #expect(zip(complaints, complaints.dropFirst()).allSatisfy { $1.at - $0.at >= 20 })
        #expect(said.count <= 1 + 5 + 5)
    }

    @Test func theSamePageIsNamedOnlyAfterAHand() throws {
        let said = listen([(try state("write", written: 0), 1), (try state("swap", sees: "same"), 10), (try state("swap", sees: "hand"), 4), (try state("swap", sees: "same"), 5)])
        #expect(said.map(\.news) == [.swap(page: 1, of: 4), .same])
    }

    @Test func aRefusedPageAndALostPhoneAreNamed() throws {
        let start = [(try state("write", written: 0), 1.0), (try state("swap", sees: "hand"), 6)]
        #expect(listen(start + [(try state("swap", sees: "new", hint: "No free rows"), 3)]).last?.news == .refused("No free rows"))
        #expect(listen(start + [(try state("swap", sees: "unsure", hint: "the phone is not plugged in"), 6)]).last?.news == .blind)
    }

    @Test func troubleIsToldOnceAndOnlyWhileWriting() throws {
        let broken = try state("page", error: "no answer to G1")
        #expect(listen([(broken, 5)]).isEmpty)
        #expect(listen([(try state("write"), 2), (broken, 60)]).map(\.news) == [.trouble("no answer to G1")])
    }

    @Test func everyLanguageSaysEverything() {
        let news: [Herald.News] = [.swap(page: 1, of: 4), .waiting, .hand, .same, .empty, .crooked, .dark, .full, .unsure, .refused("x"), .blind, .starting, .finished(pages: 3), .trouble("x")]
        for tongue in Tongue.allCases {
            let lines = news.map(tongue.say)
            #expect(Set(lines).count == news.count && lines.allSatisfy { $0.count > 10 })
        }
        #expect(Tongue.ru.say(.swap(page: 1, of: 4)).hasPrefix("Страница 1 из 4 готова."))
    }
}

@Suite struct Moving {
    /// Every tenth of a second of the loop.
    private var moments: [Pose] { stride(from: 0, to: Pose.loop, by: 0.1).map(Pose.swap) }

    @Test func theSheetNeitherStretchesNorGoesThroughThePlate() {
        for pose in moments {
            let points = Sheet.points(turn: pose.turn, tilt: pose.tilt, lift: pose.lift), wide = Sheet.across + 1
            for row in 0...Sheet.along {
                let line = points[row * wide..<(row + 1) * wide]
                let length = zip(line, line.dropFirst()).reduce(0) { $0 + simd_distance($1.0, $1.1) }
                #expect(abs(length - Size.pageWide) < 1e-6)
            }
            #expect(points.allSatisfy { abs($0.x) > Size.plate / 2 || $0.y >= 0 }, "turn \(pose.turn)")
            #expect(points.allSatisfy { $0.y > Size.floor })
        }
    }

    @Test func nothingJumps() {
        let all = moments
        for (a, b) in zip(all, all.dropFirst()) {
            let from = Sheet.points(turn: a.turn, tilt: a.tilt, lift: a.lift), to = Sheet.points(turn: b.turn, tilt: b.tilt, lift: b.lift)
            #expect(zip(from, to).allSatisfy { simd_distance($0, $1) < 8 })
        }
    }

    @Test func thePageOnlyMovesWithTheStrapsOff() {
        for pose in moments where (pose.turn > 0.01 && pose.turn < 1.99) || pose.tilt > 0.01 { #expect(pose.open > 0.99 && pose.pull > 0.99) }
    }

    @Test func aHookedStrapHoldsBothEdges() {
        let line = Strap.line(pull: 0, open: 0), edge = Size.plate / 2
        #expect(line.first!.y < -Size.plateThick && line.last!.y < -Size.plateThick)
        #expect(line.first!.x > -edge && line.last!.x < edge)
        #expect(Strap.line(pull: 1, open: 0).last!.x > edge)
    }

    @Test func thePencilStaysOnThePageAndGoesDown() {
        let script = Script()
        var before = 0.0
        for k in 0...1000 {
            let at = script.point(at: Double(k) / 1000)
            #expect(at.x > 1.5 && at.x < Size.pageWide - 1.4 && at.y > 0.5 && at.y < Size.pageLong - 0.5)
            #expect(at.y > before - 1)
            before = max(before, at.y)
        }
    }
}
