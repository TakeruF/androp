// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AppKit

@MainActor enum BrandLogos {
    private static let files = [
        "OPPO": "oppo.svg", "Xiaomi": "xiaomi.png", "HONOR": "honor.svg",
        "vivo": "vivo.svg", "iQOO": "iqoo.svg", "realme": "realme.svg",
        "OnePlus": "oneplus.svg", "Meizu": "meizu.png", "Lenovo": "lenovo.png",
        "REDMI": "redmi.svg", "POCO": "poco.svg",
        "Samsung": "samsung.svg", "Huawei": "huawei.png"
    ]
    private static let images: [String: NSImage] = files.reduce(into: [:]) { result, item in
        guard let root = Bundle.main.resourceURL,
              let image = NSImage(contentsOf: root.appendingPathComponent("BrandLogos").appendingPathComponent(item.value)) else { return }
        result[item.key] = image
    }
    private static let backgrounds: [String: NSColor] = {
        var colors = [
            "OPPO": NSColor(srgbRed: 4/255, green: 106/255, blue: 56/255, alpha: 1),
            "OnePlus": NSColor(srgbRed: 245/255, green: 5/255, blue: 20/255, alpha: 1),
            "realme": NSColor(srgbRed: 1, green: 201/255, blue: 21/255, alpha: 1),
            "iQOO": NSColor(srgbRed: 1, green: 183/255, blue: 0, alpha: 1),
            "REDMI": NSColor(srgbRed: 230/255, green: 0, blue: 66/255, alpha: 1),
            "POCO": NSColor(srgbRed: 1, green: 212/255, blue: 0, alpha: 1),
            "vivo": NSColor(srgbRed: 65/255, green: 95/255, blue: 1, alpha: 1)
        ]
        // Match the orange embedded in the unchanged official Xiaomi artwork.
        if let url = Bundle.main.resourceURL?.appendingPathComponent("BrandLogos/xiaomi.png"),
           let data = try? Data(contentsOf: url),
           let bitmap = NSBitmapImageRep(data: data),
           let color = bitmap.colorAt(x: bitmap.pixelsWide / 2, y: bitmap.pixelsHigh / 8)?.usingColorSpace(.sRGB) {
            colors["Xiaomi"] = color
        }
        return colors
    }()
    // Fill the transparent squircle corners from the original orange artwork
    // in the same drawing context, then let the settings tile apply its mask.
    static let xiaomiAccount: NSImage? = {
        guard let logo = image(for: "Xiaomi") else { return nil }
        let size = logo.size
        let sample = NSRect(x: size.width / 2, y: size.height / 8, width: 1, height: 1)
        return NSImage(size: size, flipped: false) { bounds in
            logo.draw(in: bounds, from: sample, operation: .copy, fraction: 1)
            logo.draw(in: bounds)
            return true
        }
    }()

    private static func key(_ brand: String) -> String {
        // Accept different capitalizations of an explicit vendor field only.
        files.keys.first { $0.caseInsensitiveCompare(brand) == .orderedSame } ?? brand
    }
    static func background(for brand: String) -> NSColor? { backgrounds[key(brand)] }
    static func usesWhiteLogo(for brand: String) -> Bool { ["OPPO", "vivo", "OnePlus", "REDMI"].contains(key(brand)) }
    static func image(for brand: String) -> NSImage? { images[key(brand)] }
}
