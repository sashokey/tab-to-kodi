import Foundation

struct Runtime {
    enum Error: Swift.Error {
        case ffmpegMissing
        case pythonMissing
    }

    let python: URL
    let ffmpeg: URL
    let environment: [String: String]

    static func locate(
        environment: [String: String],
        isExecutable: (String) -> Bool = FileManager.default.isExecutableFile
    ) throws -> Self {
        let configured = (environment["PATH"] ?? "").split(separator: ":").map(String.init)
        var seen = Set<String>()
        let paths = (configured + ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"])
            .filter { $0.hasPrefix("/") && seen.insert($0).inserted }
        func tool(_ name: String) -> URL? {
            paths.lazy.map { $0 + "/" + name }.first(where: isExecutable)
                .map { URL(fileURLWithPath: $0) }
        }
        guard let ffmpeg = tool("ffmpeg") else { throw Error.ffmpegMissing }
        guard let python = tool("python3") else { throw Error.pythonMissing }
        var runtimeEnvironment = environment
        runtimeEnvironment["PATH"] = paths.joined(separator: ":")
        return Runtime(python: python, ffmpeg: ffmpeg, environment: runtimeEnvironment)
    }
}

enum StartupReply: Equatable {
    case ready(URL)
    case failed(String)
    case invalid
}

struct StartupResponse {
    private struct Fields: Decodable {
        let url: URL?
        let error: String?
    }

    private var buffer = Data()

    mutating func read(_ data: Data) -> StartupReply? {
        guard buffer.count + data.count <= 4096 else { return .invalid }
        buffer.append(data)
        guard let newline = buffer.firstIndex(of: 10) else { return nil }
        guard let response = try? JSONDecoder().decode(Fields.self, from: Data(buffer[..<newline])) else {
            return .invalid
        }
        if let message = response.error { return .failed(message) }
        guard let url = response.url, url.scheme == "http", url.host == "127.0.0.1",
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil,
              let port = url.port, (1...65535).contains(port), url.path == "/" else {
            return .invalid
        }
        return .ready(url)
    }
}
