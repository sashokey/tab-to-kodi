import AppKit

@main
@MainActor
enum TabToKodiApp {
    static func main() {
        let app = NSApplication.shared
        let launcher = Launcher()
        app.delegate = launcher
        withExtendedLifetime(launcher) {
            app.run()
        }
    }
}

@MainActor
final class Launcher: NSObject, NSApplicationDelegate {
    private lazy var controlMenu = ControlMenu(
        open: { [weak self] address in self?.openControlPage(at: address) },
        quit: { NSApplication.shared.terminate(nil) }
    )
    private var statusItem: NSStatusItem?
    private let backend = BackendProcess()
    private var quitting = false
    private var failureShown = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = IconArtwork.menuImage()
        item.button?.setAccessibilityLabel("Tab to Kodi")
        item.menu = controlMenu.menu
        statusItem = item
        do {
            let runtime = try Runtime.locate(environment: ProcessInfo.processInfo.environment)
            guard let script = Bundle.main.url(forResource: "tab_to_kodi", withExtension: "py", subdirectory: "backend") else {
                fail("Startup Failed", "Reinstall Tab to Kodi to restore the missing server files.")
                return
            }
            try backend.start(runtime: runtime, script: script) { [weak self] in self?.handle($0) }
            DispatchQueue.main.asyncAfter(deadline: .now() + 8) { [weak self] in
                guard let self, !self.controlMenu.isReady, !self.failureShown, !self.quitting else { return }
                self.backend.stop()
                self.fail("Startup Failed", "The local server did not start in time.")
            }
        } catch Runtime.Error.ffmpegMissing {
            fail("FFmpeg Not Found", "Install FFmpeg separately and reopen Tab to Kodi.")
        } catch Runtime.Error.pythonMissing {
            fail("Python Not Found", "Install Python 3.9 or later and reopen Tab to Kodi.")
        } catch {
            fail("Startup Failed", "The local server could not be started.")
        }
    }

    private func openControlPage(at address: URL) {
        guard let chrome = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.google.Chrome") else {
            showAlert("Google Chrome Not Found", "Open \(address.absoluteString) in Google Chrome after installing it.")
            return
        }
        NSWorkspace.shared.open([address], withApplicationAt: chrome, configuration: NSWorkspace.OpenConfiguration()) {
            _, error in
            if error != nil {
                DispatchQueue.main.async {
                    self.showAlert("Could Not Open Chrome", "Open \(address.absoluteString) manually.")
                }
            }
        }
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard backend.isRunning else { return .terminateNow }
        quitting = true
        backend.stop()
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak self] in
            self?.backend.forceStop()
        }
        return .terminateLater
    }

    private func handle(_ event: BackendProcess.Event) {
        if quitting {
            if case .stopped = event { NSApplication.shared.reply(toApplicationShouldTerminate: true) }
            return
        }
        switch event {
        case .startup(.ready(let url)):
            guard !failureShown else { return }
            controlMenu.ready(at: url)
            openControlPage(at: url)
        case .startup(.failed(let message)):
            fail("Startup Failed", message)
        case .startup(.invalid):
            backend.stop()
            fail("Startup Failed", "The local server returned an invalid address.")
        case .stopped:
            if !controlMenu.isReady {
                fail("Startup Failed", "The local server closed before it was ready. Check Python 3.9+.")
            } else {
                fail("Local Server Stopped", "Quit and reopen Tab to Kodi to start another capture.")
            }
        }
    }

    private func fail(_ title: String, _ detail: String) {
        guard !failureShown else { return }
        failureShown = true
        controlMenu.fail(with: title)
        showAlert(title, detail)
    }

    private func showAlert(_ title: String, _ detail: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = detail
        alert.alertStyle = .warning
        if #available(macOS 14, *) {
            NSApplication.shared.activate()
        } else {
            NSApplication.shared.activate(ignoringOtherApps: true)
        }
        alert.runModal()
    }
}
