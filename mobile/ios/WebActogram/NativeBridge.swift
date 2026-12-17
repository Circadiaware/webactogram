import Foundation
import WebKit

/// WKWebView message bridge implementing the shared mobile JavaScript contract with async Promise resolution.
final class NativeBridge: NSObject, WKScriptMessageHandler {
    weak var webView: WKWebView?
    let store: ObservationStore
    let edition: String
    let lanService: MobileLanService
    private let lanQueue = DispatchQueue(label: "org.webactogram.lan.bridge", qos: .userInitiated)

    init(store: ObservationStore, edition: String) {
        self.store = store
        self.edition = edition
        self.lanService = MobileLanService(store: store)
    }

    func shutdown() { lanService.shutdown() }

    static let bridgeScript = """
    (function () {
      var methods = ['getState','attestSoleUser','setConsent','openUsageAccessSettings','refreshSource','recordInAppTimestamp','getObservationsBetween','exportObservations','saveExport','enableLanShare','disableLanShare','createPairInvite','joinPairInvite','syncNow'];
      var pending = {};
      var seq = 1;
      window.__waNativeResolve = function (id, result) {
        var p = pending[id]; if (!p) return; delete pending[id];
        p.resolve(result);
      };
      window.WebActogramNative = {};
      methods.forEach(function (name) {
        window.WebActogramNative[name] = function () {
          var args = Array.prototype.slice.call(arguments);
          return new Promise(function (resolve, reject) {
            var id = 'p' + (seq++);
            pending[id] = { resolve: resolve, reject: reject };
            try {
              window.webkit.messageHandlers.webactogram.postMessage({ id: id, method: name, args: args });
            } catch (err) { delete pending[id]; reject(err); }
          });
        };
      });
    })();
    """

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any],
              let id = body["id"] as? String,
              let method = body["method"] as? String else { return }
        let args = body["args"] as? [Any] ?? []
        let lanMethods: Set<String> = ["enableLanShare", "disableLanShare", "createPairInvite", "joinPairInvite", "syncNow"]
        if lanMethods.contains(method) {
            lanQueue.async { [weak self] in
                guard let self = self else { return }
                let result = self.handle(method: method, args: args)
                let encoded = self.jsStringLiteral(result)
                DispatchQueue.main.async { [weak self] in
                    self?.webView?.evaluateJavaScript("window.__waNativeResolve(\(self?.jsStringLiteral(id) ?? "\"\""), \(encoded));", completionHandler: nil)
                }
            }
            return
        }
        let result = handle(method: method, args: args)
        let encoded = jsStringLiteral(result)
        DispatchQueue.main.async { [weak self] in
            self?.webView?.evaluateJavaScript("window.__waNativeResolve(\(jsStringLiteral(id)), \(encoded));", completionHandler: nil)
        }
    }

    private func jsStringLiteral(_ value: String) -> String {
        if let data = try? JSONSerialization.data(withJSONObject: [value], options: []),
           let raw = String(data: data, encoding: .utf8) {
            return String(raw.dropFirst().dropLast())
        }
        return "\"\""
    }

    private func augmentedState() -> String {
        let base = store.stateJson(edition: edition)
        if let raw = base.data(using: .utf8), let parsed = try? JSONSerialization.jsonObject(with: raw) as? [String: Any] {
            return jsonString(lanService.augmentState(parsed))
        }
        return base
    }

    private func handle(method: String, args: [Any]) -> String {
        switch method {
        case "getState":
            return augmentedState()
        case "attestSoleUser":
            do { try store.attestSoleUser(); return augmentedState() }
            catch { return error(error.localizedDescription) }
        case "setConsent":
            guard args.count >= 2, let sourceId = args[0] as? String, let action = args[1] as? String else { return error("invalid arguments") }
            do {
                try store.setConsent(sourceId: sourceId, action: action)
                return augmentedState()
            } catch {
                return error(error.localizedDescription)
            }
        case "enableLanShare":
            do {
                let host = args.count >= 1 ? (args[0] as? String) : nil
                let ttl = args.count >= 2 ? (args[1] as? String) : nil
                return jsonString(try lanService.enableLanShare(host: host, ttlSeconds: ttl))
            } catch { return error(error.localizedDescription) }
        case "disableLanShare":
            return jsonString(lanService.disableLanShare())
        case "createPairInvite":
            do { return jsonString(try lanService.createInvite()) }
            catch { return error(error.localizedDescription) }
        case "joinPairInvite":
            guard args.count >= 2, let url = args[0] as? String, let code = args[1] as? String else { return error("invalid arguments") }
            do { return jsonString(try lanService.joinInvite(inviterUrl: url, code: code)) }
            catch { return error(error.localizedDescription) }
        case "syncNow":
            let pairId = (args.first as? String) ?? ""
            do { return jsonString(try lanService.syncNow(pairId: pairId)) }
            catch { return error(error.localizedDescription) }
        case "openUsageAccessSettings":
            return "{\"opened\":false}"
        case "refreshSource":
            guard let sourceId = args.first as? String else { return error("invalid arguments") }
            return jsonString(store.refreshSource(sourceId))
        case "recordInAppTimestamp":
            do { return jsonString(try store.recordInAppTimestamp()) }
            catch { return error(error.localizedDescription) }
        case "getObservationsBetween":
            guard args.count >= 2, let start = int64(args[0]), let end = int64(args[1]) else { return error("invalid arguments") }
            return store.observationsBetween(startMs: start, endMs: end)
        case "exportObservations":
            let format = (args.first as? String) ?? "json"
            if format == "json" { return store.exportJson(edition: edition) }
            if format == "csv" { return store.exportCsv() }
            return ""
        case "saveExport":
            guard args.count >= 3, let filename = args[0] as? String, let content = args[1] as? String else { return error("invalid arguments") }
            let base64 = (args[2] as? Bool) ?? false
            let result = store.saveExport(filename: filename, content: content, base64: base64)
            if let err = result["error"] as? String { return error(err) }
            return jsonString(result)
        default:
            return error("unsupported bridge method")
        }
    }

    private func int64(_ value: Any) -> Int64? {
        if let text = value as? String { return Int64(text) }
        if let number = value as? NSNumber { return number.int64Value }
        return nil
    }

    private func jsonString(_ object: Any) -> String {
        if JSONSerialization.isValidJSONObject(object),
           let raw = try? JSONSerialization.data(withJSONObject: object, options: []),
           let text = String(data: raw, encoding: .utf8) { return text }
        return "{}"
    }

    private func error(_ message: String) -> String {
        return jsonString(["__wa_error": message])
    }
}
