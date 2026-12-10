import AppKit

@MainActor
final class ControlMenu: NSObject {
    let menu = NSMenu()
    private let status = NSMenuItem(title: "Starting…", action: nil, keyEquivalent: "")
    private let reopen = NSMenuItem(title: "Open Tab to Kodi", action: #selector(openPage), keyEquivalent: "")
    private let open: (URL) -> Void
    private let quit: () -> Void
    private var address: URL?

    var isReady: Bool { address != nil }

    init(open: @escaping (URL) -> Void, quit: @escaping () -> Void) {
        self.open = open
        self.quit = quit
        super.init()
        menu.autoenablesItems = false
        status.isEnabled = false
        reopen.target = self
        reopen.isEnabled = false
        let appNameItem = NSMenuItem(title: "Tab to Kodi", action: nil, keyEquivalent: "")
        appNameItem.isEnabled = false
        let quitItem = NSMenuItem(title: "Quit", action: #selector(quitApp), keyEquivalent: "")
        quitItem.target = self
        menu.items = [status, reopen, .separator(), appNameItem, quitItem]
    }

    func ready(at address: URL) {
        self.address = address
        status.title = "Ready"
        reopen.isEnabled = true
    }

    func fail(with title: String) {
        address = nil
        status.title = title
        reopen.isEnabled = false
    }

    @objc private func openPage() {
        if let address { open(address) }
    }

    @objc private func quitApp() {
        quit()
    }
}
