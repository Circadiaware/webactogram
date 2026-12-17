import UIKit
import WebKit

/// Offline WKWebView shell hosting the shared native mobile UI assets from the app bundle's Web folder.
final class ViewController: UIViewController, WKNavigationDelegate {
    private var webView: WKWebView!
    private let store = ObservationStore()
    private var bridge: NativeBridge!
    private var webDirectory: URL?

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = UIColor(red: 0.949, green: 0.933, blue: 0.898, alpha: 1.0)
        let edition = Bundle.main.object(forInfoDictionaryKey: "WebActogramEdition") as? String ?? ""
        let folder = Bundle.main.object(forInfoDictionaryKey: "WebActogramWebFolder") as? String ?? ""
        let expectedFolder = edition == "participant" ? "ParticipantWeb" : (edition == "personal" ? "PersonalWeb" : "")
        guard !expectedFolder.isEmpty, folder == expectedFolder else {
            // Edition/asset mismatch is a build-time failure; refuse to trust mismatched plist values at runtime.
            return
        }
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.addUserScript(WKUserScript(source: NativeBridge.bridgeScript, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        bridge = NativeBridge(store: store, edition: edition)
        config.userContentController.add(bridge, name: "webactogram")
        webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = self
        webView.translatesAutoresizingMaskIntoConstraints = false
        bridge.webView = webView
        view.addSubview(webView)
        NSLayoutConstraint.activate([
            webView.leadingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.trailingAnchor),
            webView.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor),
            webView.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor)
        ])
        guard let webDir = Bundle.main.url(forResource: folder, withExtension: nil),
              let index = Bundle.main.url(forResource: "index", withExtension: "html", subdirectory: folder) else {
            return
        }
        webDirectory = webDir
        webView.loadFileURL(index, allowingReadAccessTo: webDir)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url, let root = webDirectory?.standardizedFileURL else {
            decisionHandler(.cancel)
            return
        }
        let allowed = url.isFileURL && url.standardizedFileURL.path.hasPrefix(root.path)
        decisionHandler(allowed ? .allow : .cancel)
    }

    deinit {
        bridge?.shutdown()
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: "webactogram")
    }
}
