// The one thing the phone keeps: what it needs to reach your Mac.
import Foundation
import Security

enum Keychain {
    private static var item: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "jarvis.pairing",
         kSecAttrAccount as String: "mac"]
    }

    static func load() -> Pairing? {
        var query = item
        query[kSecReturnData as String] = true
        var result: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess, let data = result as? Data else {
            return nil
        }
        return Pairing.read(String(decoding: data, as: UTF8.self))
    }

    @discardableResult
    static func save(_ pairing: Pairing) -> Bool {
        forget()
        guard let data = try? JSONEncoder().encode(pairing) else { return false }
        var value = item
        value[kSecValueData as String] = data
        // Not in backups, not on other devices, and not readable while the phone is locked.
        value[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        return SecItemAdd(value as CFDictionary, nil) == errSecSuccess
    }

    static func forget() {
        SecItemDelete(item as CFDictionary)
    }
}
