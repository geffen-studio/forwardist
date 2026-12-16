// Forwardist's own window: shows the local setup and status page in a normal Mac window
// instead of a browser tab. Everything still runs in gui.py; this only displays it.
//
//   ForwardistWindow <url>             open the window (or bring the open one to the front)
//   ForwardistWindow --selftest <url>  load the page, exit 0 when it loaded (used by CI)
//   ForwardistWindow --set-icon <image> <file>   give a file a Finder icon
import AppKit
import WebKit

let args = CommandLine.arguments
// ForwardistWindow --set-icon <image> <file>: give a file a friendly Finder icon, then exit.
// Used for the reader, which would otherwise show as a black "exec" file in Finder and in Settings.
if args.count == 4, args[1] == "--set-icon" {
    guard let image = NSImage(contentsOfFile: args[2]) else { print("set-icon: cannot read the image"); exit(1) }
    exit(NSWorkspace.shared.setIcon(image, forFile: args[3], options: []) ? 0 : 1)
}
let selfTest = args.contains("--selftest")
func pageURL() -> URL {
    guard let raw = args.last, let u = URL(string: raw), u.scheme == "http", u.host == "127.0.0.1" else {
        FileHandle.standardError.write("usage: ForwardistWindow [--selftest] http://127.0.0.1:PORT/?t=TOKEN\n".data(using: .utf8)!)
        exit(2)
    }
    return u
}
let url = pageURL()

final class App: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    var window: NSWindow!
    var web: WKWebView!

    func applicationDidFinishLaunching(_ note: Notification) {
        // One window only: if another copy is already showing, bring it forward and leave.
        let me = ProcessInfo.processInfo.processIdentifier
        if !selfTest, let other = NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
            .first(where: { $0.processIdentifier != me && $0.executableURL?.lastPathComponent == "ForwardistWindow" }) {
            other.activate(options: [.activateIgnoringOtherApps])
            exit(0)
        }
        NSApp.setActivationPolicy(selfTest ? .prohibited : .regular)   // a normal app with a Dock icon while the window is open
        buildMenu()

        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .nonPersistent()   // nothing kept between openings
        cfg.userContentController.add(self, name: "forwardist")   // the page can ask to come back to the front
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self

        // A normal Mac title bar: drag it to move, drag any edge to resize. Sized to fit the screen
        // (some screens are narrower than the page's ideal width, e.g. a display turned on its side).
        let screen = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1280, height: 800)
        let size = NSSize(width: min(1180, screen.width - 40), height: min(820, screen.height - 40))
        window = NSWindow(contentRect: NSRect(origin: .zero, size: size),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Forwardist"
        window.backgroundColor = .white
        window.minSize = NSSize(width: min(640, size.width), height: min(560, size.height))
        window.contentView = web
        window.delegate = self
        window.setFrameAutosaveName("ForwardistMain")
        if !window.setFrameUsingName("ForwardistMain") || !screen.intersects(window.frame) { window.center() }
        web.load(URLRequest(url: url))
        if !selfTest {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }
        if selfTest {
            DispatchQueue.main.asyncAfter(deadline: .now() + 30) { print("selftest: timed out"); exit(1) }
        }
    }

    func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Hide Forwardist", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit Forwardist", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        let editItem = NSMenuItem(); main.addItem(editItem)   // copy and paste work in the email fields
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        let winItem = NSMenuItem(); main.addItem(winItem)
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        NSApp.mainMenu = main
    }

    // The page says "front" when the browser part of Google sign-in is done: come back to the user.
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard (message.body as? String) == "front" else { return }
        window.orderFrontRegardless()
        NSApp.activate(ignoringOtherApps: true)
        if !NSApp.isActive { NSApp.requestUserAttention(.informationalRequest) }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    // The page is ours; anything else (Google, help pages, GitHub) opens in the default browser.
    @MainActor
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
        if let u = action.request.url, u.host == "127.0.0.1", u.port == url.port { return .allow }
        if let u = action.request.url, ["http", "https", "mailto"].contains(u.scheme ?? "") { NSWorkspace.shared.open(u) }
        return .cancel
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let u = action.request.url { NSWorkspace.shared.open(u) }
        return nil
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if selfTest {
            webView.evaluateJavaScript("document.title") { title, _ in
                print("selftest: loaded \(title ?? "")"); exit(0)
            }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if selfTest { print("selftest: \(error.localizedDescription)"); exit(1) }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if selfTest { print("selftest: \(error.localizedDescription)"); exit(1) }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.run()
