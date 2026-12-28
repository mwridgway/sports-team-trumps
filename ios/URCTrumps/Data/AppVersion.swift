import Foundation

extension Bundle {
    /// The version people see: "Version 1.1.0 (42)".
    var versionLine: String {
        let info = infoDictionary ?? [:]
        return "Version \(info["CFBundleShortVersionString"] as? String ?? "?") (\(info["CFBundleVersion"] as? String ?? "?"))"
    }
}
