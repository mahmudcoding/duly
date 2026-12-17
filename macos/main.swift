// Duly.app: shows Duly in its own window.
//
// Duly normally runs in the background from login on (macos/agent.sh installs it as a LaunchAgent),
// so it reads every source and sends reminders with no window open; the app only shows it then.
// Without that service, the app runs the Python server from the project folder as a child process
// (stopped with the app). Either way it makes sure Ollama (Gemma 4 on this Mac) is running.

import AppKit
import Security
import WebKit

let port = 8010
let appURL = URL(string: "http://127.0.0.1:\(port)/")!
let healthURL = URL(string: "http://127.0.0.1:\(port)/api/overview")!
let ollamaURL = URL(string: "http://127.0.0.1:11434/api/tags")!
let heroLoginURL = URL(string: "https://newuzbekistan.hero.study/login")!
let heroTokenURL = URL(string: "http://127.0.0.1:\(port)/api/hero/token")!
let agentLabel = "app.duly.server"  // the background service (macos/agent.sh)
let agentPlist = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/LaunchAgents/\(agentLabel).plist")

func htmlEscape(_ s: String) -> String {
    s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;").replacingOccurrences(of: ">", with: "&gt;")
}

func reachable(_ url: URL, _ done: @escaping (Bool) -> Void) {
    var request = URLRequest(url: url)
    request.timeoutInterval = 1
    URLSession.shared.dataTask(with: request) { _, response, _ in
        let ok = (response as? HTTPURLResponse)?.statusCode == 200
        DispatchQueue.main.async { done(ok) }
    }.resume()
}

/// The HeRo login, kept in the Keychain only if the student ticks "Remember on this Mac".
enum HeroKeychain {
    static let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                       kSecAttrService as String: "Duly HeRo", kSecAttrAccount as String: "login"]

    static func save(_ creds: [String: String]) {
        guard let data = try? JSONSerialization.data(withJSONObject: creds) else { return }
        SecItemDelete(query as CFDictionary)
        var item = query
        item[kSecValueData as String] = data
        SecItemAdd(item as CFDictionary, nil)
    }

    static func load() -> [String: String]? {
        var q = query
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let data = out as? Data else { return nil }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: String]
    }

    static func delete() { SecItemDelete(query as CFDictionary) }
}

/// HeRo's own login page in a window. The saved login is filled in; the student presses HeRo's Log in
/// button (HeRo checks it with reCAPTCHA). Once HeRo stores its session token, it goes to Duly.
final class HeroLogin: NSObject, WKNavigationDelegate, NSWindowDelegate {
    let window: NSWindow
    let web: WKWebView
    var timer: Timer?
    let finished: (String?) -> Void

    init(creds: [String: String]?, finished: @escaping (String?) -> Void) {
        self.finished = finished
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()  // a fresh login every time: no old session is picked up
        if let creds, let data = try? JSONSerialization.data(withJSONObject: creds), let json = String(data: data, encoding: .utf8) {
            let fill = """
            (function(){ const c = \(json); let n = 0;
              const set = (el, v) => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, v);
                ['input', 'change', 'blur'].forEach(t => el.dispatchEvent(new Event(t, {bubbles: true}))); };
              const t = setInterval(() => {
                const pw = document.querySelector('input[type=password]');
                const pick = sels => sels.map(q => document.querySelector(q)).find(Boolean);  // HeRo's field first, then common ones
                const user = pick(['input#email', 'input[type=email]', 'input[name=email]', 'input[name=login]',
                                   'input[formcontrolname=email]', 'input[formcontrolname=login]'])
                  || (pw && [...(pw.closest('form') || document).querySelectorAll('input[type=text], input[type=email]')].pop());
                if (pw && user) { if (!user.value) set(user, c.login); if (!pw.value) set(pw, c.password); clearInterval(t); }
                if (++n > 80) clearInterval(t);
              }, 400); })();
            """
            config.userContentController.addUserScript(WKUserScript(source: fill, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        }
        web = WKWebView(frame: .zero, configuration: config)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 980, height: 760),
                          styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        super.init()
        window.title = "Log in to HeRo"
        window.contentView = web
        window.delegate = self
        window.isReleasedWhenClosed = false
        window.center()
        web.navigationDelegate = self
        web.load(URLRequest(url: heroLoginURL))
        window.makeKeyAndOrderFront(nil)
        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in self?.poll() }
    }

    func poll() {
        web.evaluateJavaScript("localStorage.getItem('ng2-ui-auth_token')") { [weak self] result, _ in
            guard let self, let token = result as? String, !token.isEmpty else { return }
            self.timer?.invalidate()
            self.timer = nil
            self.finished(token)
            self.window.close()
        }
    }

    func windowWillClose(_ notification: Notification) {
        if timer != nil { timer?.invalidate(); timer = nil; finished(nil) }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?
    var ownsServer = false
    var stopping = false
    var heroLogin: HeroLogin?
    let logURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Duly/server.log")
    lazy var projectDir: URL = {
        let raw = Bundle.main.object(forInfoDictionaryKey: "DulyProjectDir") as? String ?? "~/Projects/duly"
        return URL(fileURLWithPath: (raw as NSString).expandingTildeInPath)
    }()

    // MARK: start and stop

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        buildWindow()
        showStatus("Starting Duly", detail: "Starting Gemma 4 on this Mac...")
        startOllama()
        if FileManager.default.fileExists(atPath: agentPlist.path) {
            waitForAgent(until: Date().addingTimeInterval(20))  // right after login the service may still be starting
        } else {
            startServer()
        }
    }

    /// The background service runs the server: show it once it answers (start one only if it never does).
    func waitForAgent(until deadline: Date) {
        reachable(healthURL) { up in
            if up { self.ownsServer = false; self.openApp(); return }
            if Date() > deadline { self.startServer(); return }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.waitForAgent(until: deadline) }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) { stopServer() }

    /// Gemma 4 runs in Ollama; open the Ollama app in the background if its server is not up.
    func startOllama() {
        reachable(ollamaURL) { up in
            guard !up else { return }
            if let ollama = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.electron.ollama")
                ?? NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.ollama.ollama") {
                let config = NSWorkspace.OpenConfiguration()
                config.activates = false
                config.hides = true
                NSWorkspace.shared.openApplication(at: ollama, configuration: config)
            } else if FileManager.default.isExecutableFile(atPath: "/opt/homebrew/bin/ollama") {
                let p = Process()
                p.executableURL = URL(fileURLWithPath: "/opt/homebrew/bin/ollama")
                p.arguments = ["serve"]
                p.standardOutput = FileHandle.nullDevice
                p.standardError = FileHandle.nullDevice
                try? p.run()
            }
        }
    }

    func startServer() {
        stopping = false
        reachable(healthURL) { up in
            if up {  // already running, e.g. started from Terminal: just show it
                self.ownsServer = false
                self.openApp()
            } else {
                self.launchServer()
            }
        }
    }

    func launchServer() {
        let python = projectDir.appendingPathComponent(".venv/bin/python")
        guard FileManager.default.isExecutableFile(atPath: python.path) else {
            showStatus("Duly is not set up", detail: "No Python environment in \(projectDir.path).\nOpen Terminal in that folder and run:  uv sync", isError: true)
            return
        }
        try? FileManager.default.createDirectory(at: logURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        let log = try? FileHandle(forWritingTo: logURL)

        let p = Process()
        p.executableURL = python
        p.arguments = ["-u", "-m", "duly"]
        p.currentDirectoryURL = projectDir
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        env["DULY_PORT"] = String(port)
        env["DULY_APP_PID"] = String(ProcessInfo.processInfo.processIdentifier)  // the server stops if the app dies
        p.environment = env
        p.standardOutput = log
        p.standardError = log
        p.terminationHandler = { proc in
            DispatchQueue.main.async {
                guard !self.stopping else { return }
                self.server = nil
                self.showStatus("Duly stopped", detail: "The server exited (code \(proc.terminationStatus)). End of the log:\n\n" + self.logTail(lines: 25), isError: true)
            }
        }
        do {
            try p.run()
        } catch {
            showStatus("Could not start Duly", detail: error.localizedDescription, isError: true)
            return
        }
        server = p
        ownsServer = true
        waitForServer(until: Date().addingTimeInterval(60))
    }

    func waitForServer(until deadline: Date) {
        reachable(healthURL) { up in
            if up { self.openApp(); return }
            guard self.server?.isRunning == true else { return }  // the termination handler shows why
            if Date() > deadline {
                self.showStatus("Duly is taking too long to start", detail: self.logTail(lines: 25), isError: true)
                return
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { self.waitForServer(until: deadline) }
        }
    }

    func stopServer() {
        stopping = true
        guard ownsServer, let p = server, p.isRunning else { return }
        p.terminate()
        let deadline = Date().addingTimeInterval(3)
        while p.isRunning && Date() < deadline { usleep(50_000) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
        server = nil
    }

    func logTail(lines: Int) -> String {
        guard let text = try? String(contentsOf: logURL, encoding: .utf8) else { return "" }
        return text.split(separator: "\n", omittingEmptySubsequences: true).suffix(lines).joined(separator: "\n")
    }

    // MARK: window and pages

    func buildWindow() {
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "duly")  // the page asks the app to open HeRo's login
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1360, height: 860),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Duly"
        window.contentView = web
        window.minSize = NSSize(width: 980, height: 620)
        window.center()
        window.setFrameAutosaveName("DulyMain")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func openApp() { web.load(URLRequest(url: appURL)) }

    func showStatus(_ title: String, detail: String, isError: Bool = false) {
        let body = isError
            ? "<pre>\(htmlEscape(detail))</pre><p>Fix the problem, then choose <b>Duly &rsaquo; Restart Server</b> (&#8679;&#8984;R).</p>"
            : "<div class=spin></div><p>\(htmlEscape(detail))</p>"
        let html = """
        <!doctype html><html><head><meta charset="utf-8"><style>
        body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;background:#f6f6f8;color:#15161a;
             font:15px -apple-system,Helvetica,sans-serif}
        .box{max-width:760px;padding:32px;text-align:center}
        h1{font-size:28px;margin:0 0 10px;letter-spacing:-.02em}
        p{color:#6a6c76} pre{text-align:left;white-space:pre-wrap;background:#fff;border:1px solid #e8e8ee;color:#2c2d33;padding:14px;
             border-radius:10px;font-size:12px;max-height:55vh;overflow:auto}
        .spin{width:26px;height:26px;border:3px solid #eef0ff;border-top-color:#4f46e5;border-radius:50%;margin:20px auto;
             animation:s .9s linear infinite} @keyframes s{to{transform:rotate(360deg)}}
        </style></head><body><div class="box"><h1>\(htmlEscape(title))</h1>\(body)</div></body></html>
        """
        web.loadHTMLString(html, baseURL: nil)
    }

    // MARK: HeRo login

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any], body["action"] as? String == "heroLogin" else { return }
        var creds = HeroKeychain.load()
        if let login = body["login"] as? String, let password = body["password"] as? String, !login.isEmpty {
            creds = ["login": login, "password": password]
            if body["remember"] as? Bool == true { HeroKeychain.save(creds!) } else { HeroKeychain.delete() }
        }
        heroLogin = HeroLogin(creds: creds) { [weak self] token in
            guard let self else { return }
            self.heroLogin = nil
            guard let token else { return }
            self.sendHeroToken(token)
        }
    }

    func sendHeroToken(_ token: String) {
        var request = URLRequest(url: heroTokenURL)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONSerialization.data(withJSONObject: ["token": token])
        URLSession.shared.dataTask(with: request) { data, response, _ in
            let ok = (response as? HTTPURLResponse)?.statusCode == 200
            let detail = (data.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any])?["detail"] as? String
            DispatchQueue.main.async {
                if ok {
                    self.web.evaluateJavaScript("typeof render === 'function' && render()", completionHandler: nil)
                } else {
                    let alert = NSAlert()
                    alert.messageText = "HeRo login did not work"
                    alert.informativeText = detail ?? "Duly could not use the HeRo session."
                    alert.beginSheetModal(for: self.window, completionHandler: nil)
                }
            }
        }.resume()
    }

    // MARK: menu

    func buildMenu() {
        let main = NSMenu()
        func item(_ title: String, _ action: Selector, _ key: String, _ mods: NSEvent.ModifierFlags = .command, target: AnyObject? = nil) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
            i.keyEquivalentModifierMask = mods
            i.target = target
            return i
        }
        func submenu(_ title: String, _ items: [NSMenuItem]) -> NSMenu {
            let top = NSMenuItem()
            let menu = NSMenu(title: title)
            items.forEach { menu.addItem($0) }
            top.submenu = menu
            main.addItem(top)
            return menu
        }
        _ = submenu("Duly", [
            item("About Duly", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), ""),
            .separator(),
            item("Restart Server", #selector(restartServer), "r", [.command, .shift], target: self),
            item("Open in Browser", #selector(openInBrowser), "b", target: self),
            item("Show Server Log", #selector(showLog), "l", target: self),
            .separator(),
            item("Hide Duly", #selector(NSApplication.hide(_:)), "h"),
            item("Quit Duly", #selector(NSApplication.terminate(_:)), "q"),
        ])
        _ = submenu("Edit", [
            item("Undo", Selector(("undo:")), "z"),
            item("Redo", Selector(("redo:")), "z", [.command, .shift]),
            .separator(),
            item("Cut", #selector(NSText.cut(_:)), "x"),
            item("Copy", #selector(NSText.copy(_:)), "c"),
            item("Paste", #selector(NSText.paste(_:)), "v"),
            item("Select All", #selector(NSText.selectAll(_:)), "a"),
        ])
        _ = submenu("View", [
            item("Reload", #selector(reload), "r", target: self),
            .separator(),
            item("Zoom In", #selector(zoomIn), "+", target: self),
            item("Zoom Out", #selector(zoomOut), "-", target: self),
            item("Actual Size", #selector(zoomReset), "0", target: self),
            .separator(),
            item("Enter Full Screen", #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control]),
        ])
        let windowMenu = submenu("Window", [
            item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
            item("Zoom", #selector(NSWindow.performZoom(_:)), ""),
        ])
        NSApp.mainMenu = main
        NSApp.windowsMenu = windowMenu
    }

    @objc func restartServer() {
        if !ownsServer && FileManager.default.fileExists(atPath: agentPlist.path) {  // the background service: launchd restarts it
            showStatus("Restarting Duly", detail: "Starting the server again...")
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
            p.arguments = ["kickstart", "-k", "gui/\(getuid())/\(agentLabel)"]
            try? p.run()
            p.waitUntilExit()
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.waitForAgent(until: Date().addingTimeInterval(30)) }
            return
        }
        stopServer()
        showStatus("Restarting Duly", detail: "Starting the server again...")
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.startServer() }
    }

    @objc func openInBrowser() { NSWorkspace.shared.open(appURL) }
    @objc func showLog() { NSWorkspace.shared.open(logURL) }
    @objc func reload() {
        if web.url?.host == nil { startServer() } else { web.reload() }  // on a status page: try the server again
    }
    @objc func zoomIn() { web.pageZoom = min(web.pageZoom + 0.1, 2.0) }
    @objc func zoomOut() { web.pageZoom = max(web.pageZoom - 0.1, 0.5) }
    @objc func zoomReset() { web.pageZoom = 1.0 }

    // MARK: web view: outside links, dialogs

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, let host = url.host, host != "127.0.0.1", host != "localhost", action.navigationType == .linkActivated {
            NSWorkspace.shared.open(url)  // other sites open in the normal browser
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    /// Links meant for a new window ("Open in HeRo", "Open in Gmail", ...) open in the normal browser.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
