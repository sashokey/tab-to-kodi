import Darwin
import Foundation

@MainActor
final class BackendProcess {
    enum Event {
        case startup(StartupReply)
        case stopped
    }

    private var child: Process?
    var isRunning: Bool { child?.isRunning == true }

    func start(runtime: Runtime, script: URL, handle: @escaping @MainActor (Event) -> Void) throws {
        let process = Process()
        let pipe = Pipe()
        process.executableURL = runtime.python
        process.arguments = ["-B", script.path, "--ffmpeg", runtime.ffmpeg.path]
        process.environment = runtime.environment
        process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice
        process.standardInput = FileHandle.nullDevice
        try process.run()
        child = process

        DispatchQueue.global(qos: .utility).async { [weak self] in
            var response = StartupResponse()
            let output = pipe.fileHandleForReading
            var reply: StartupReply?
            while reply == nil {
                let data = output.availableData
                if data.isEmpty { break }
                reply = response.read(data)
            }
            if let reply {
                DispatchQueue.main.async { handle(.startup(reply)) }
            }
            process.waitUntilExit()
            DispatchQueue.main.async {
                self?.child = nil
                handle(.stopped)
            }
        }
    }

    func stop() {
        if let child, child.isRunning { child.terminate() }
    }

    func forceStop() {
        if let child, child.isRunning { kill(child.processIdentifier, SIGKILL) }
    }
}
