import AppKit
import Foundation

@main
struct LauncherTests {
    @MainActor
    static func main() throws {
        try locatesExternalDependenciesOutsideFinderPath()
        try missingFFmpegIsAnEarlyError()
        try startupWaitsForAWholeLine()
        try rejectsNonLoopbackAddresses()
        try startsAndStopsBackend()
        menuCanReopenThePageAfterStartup()
    }

    private static func locatesExternalDependenciesOutsideFinderPath() throws {
        let executables: Set<String> = ["/usr/bin/python3", "/opt/homebrew/bin/ffmpeg"]
        let runtime = try Runtime.locate(environment: ["PATH": "/usr/bin"], isExecutable: executables.contains)
        precondition(runtime.python.path == "/usr/bin/python3")
        precondition(runtime.ffmpeg.path == "/opt/homebrew/bin/ffmpeg")
        precondition(runtime.environment["PATH"]?.contains("/opt/homebrew/bin") == true)
    }

    private static func missingFFmpegIsAnEarlyError() throws {
        do {
            _ = try Runtime.locate(environment: ["PATH": "/usr/bin"]) { $0 == "/usr/bin/python3" }
            preconditionFailure("An external FFmpeg must be present")
        } catch Runtime.Error.ffmpegMissing {
            return
        }
    }

    private static func startupWaitsForAWholeLine() throws {
        var startup = StartupResponse()
        precondition(startup.read(Data("{\"url\":\"http://127.".utf8)) == nil)
        let result = startup.read(Data("0.0.1:8090/\"}\n".utf8))
        precondition(result == .ready(URL(string: "http://127.0.0.1:8090/")!))
    }

    private static func rejectsNonLoopbackAddresses() throws {
        var startup = StartupResponse()
        let result = startup.read(Data("{\"url\":\"https://example.com/\"}\n".utf8))
        precondition(result == .invalid)
    }

    @MainActor
    private static func startsAndStopsBackend() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: directory) }
        let entry = directory.appendingPathComponent("server.py")
        try """
        import signal
        import time

        print('{"url":"http://127.0.0.1:8090/"}', flush=True)
        time.sleep(20)
        """.write(to: entry, atomically: true, encoding: .utf8)
        let environment = ProcessInfo.processInfo.environment
        let runtime = try Runtime.locate(environment: environment)
        let backend = BackendProcess()
        var sawReady = false
        var sawExit = false
        try backend.start(runtime: runtime, script: entry) { event in
            switch event {
            case .startup(.ready):
                sawReady = true
                backend.stop()
            case .stopped:
                sawExit = true
            default:
                break
            }
        }
        let deadline = Date().addingTimeInterval(5)
        while !sawExit && Date() < deadline {
            RunLoop.main.run(until: Date().addingTimeInterval(0.01))
        }
        backend.forceStop()
        precondition(sawReady && sawExit, "The launcher must start and stop its backend")
    }

    @MainActor
    private static func menuCanReopenThePageAfterStartup() {
        NSApplication.shared.setActivationPolicy(.prohibited)
        let address = URL(string: "http://127.0.0.1:8090/")!
        var opened: [URL] = []
        let control = ControlMenu(open: { opened.append($0) }, quit: {})
        let menu = control.menu
        let appName = menu.items[3]
        precondition(appName.title == "Tab to Kodi" && !appName.isEnabled, "Expected the app name without a version")
        func checkMenu(statusTitle: String) {
            let titles: [String?] = menu.items.map { $0.isSeparatorItem ? nil : $0.title }
            guard titles == [statusTitle, "Open Tab to Kodi", nil, "Tab to Kodi", "Quit"] else {
                print("Unexpected menu items \(titles)")
                exit(1)
            }
        }
        checkMenu(statusTitle: "Starting…")
        let status = menu.items[0]
        let reopen = menu.items[1]
        precondition(status.title == "Starting…" && !reopen.isEnabled)

        control.ready(at: address)
        precondition(status.title == "Ready" && reopen.isEnabled)
        checkMenu(statusTitle: "Ready")
        menu.performActionForItem(at: 1)
        menu.performActionForItem(at: 1)
        precondition(opened == [address, address])

        control.fail(with: "Local Server Stopped")
        precondition(status.title == "Local Server Stopped" && !reopen.isEnabled)
        checkMenu(statusTitle: "Local Server Stopped")
    }
}
