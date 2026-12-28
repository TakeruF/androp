// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

// macOS draws the actual icons and localized names. Keep them out of the
// background and report the very same coordinates to the DMG packager.
import AppKit

let output = URL(fileURLWithPath: CommandLine.arguments[1])
let version = CommandLine.arguments[2]
let architecture = CommandLine.arguments[3]
// Finder's stored window height includes its title bar. Reserve room for
// that bar plus a full text line below the last instruction.
let size = NSSize(width: 640, height: 408)
let appX = 149
let iconY = 177
let ink = NSColor(srgbRed: 0.145, green: 0.156, blue: 0.16, alpha: 1)
let teal = NSColor(srgbRed: 0.05, green: 0.59, blue: 0.62, alpha: 1)

func text(_ label: String, top: CGFloat, font: NSFont, color: NSColor) {
    let run = NSAttributedString(string: label, attributes: [.font: font, .foregroundColor: color])
    let rect = NSRect(x: round((size.width - run.size().width) / 2),
                      y: round(size.height - top - run.size().height / 2),
                      width: ceil(run.size().width), height: ceil(run.size().height))
    precondition(rect.minX > 16 && rect.minY > 32)
    run.draw(at: rect.origin)
}

// The beta page's teal flight path condensed into the gap between the icons.
func flight(_ context: CGContext) {
    context.saveGState()
    defer { context.restoreGState() }
    context.translateBy(x: 0, y: size.height)
    context.scaleBy(x: 1, y: -1)
    let route = CGMutablePath()
    route.move(to: CGPoint(x: 214, y: 177))
    route.addCurve(to: CGPoint(x: 298, y: 185),
                   control1: CGPoint(x: 242, y: 148), control2: CGPoint(x: 274, y: 212))
    route.addCurve(to: CGPoint(x: 281, y: 167),
                   control1: CGPoint(x: 317, y: 164), control2: CGPoint(x: 287, y: 149))
    route.addCurve(to: CGPoint(x: 355, y: 174),
                   control1: CGPoint(x: 268, y: 202), control2: CGPoint(x: 328, y: 198))
    route.addCurve(to: CGPoint(x: 385, y: 166),
                   control1: CGPoint(x: 366, y: 165), control2: CGPoint(x: 375, y: 165))
    context.saveGState()
    context.addPath(route.copy(dashingWithPhase: 0, lengths: [4, 6]))
    context.setLineWidth(2.2)
    context.setLineCap(.round)
    context.replacePathWithStrokedPath()
    context.clip()
    let tones = [0.16, 0.68, 0.94].map { teal.withAlphaComponent($0).cgColor }
    let fade = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                          colors: tones as CFArray, locations: [0, 0.32, 1])!
    context.drawLinearGradient(fade, start: CGPoint(x: 212, y: 0),
                               end: CGPoint(x: 400, y: 0), options: [.drawsAfterEndLocation])
    context.restoreGState()

    // Aim the centre of the white fold at Finder's Applications icon.
    let tail = CGPoint(x: 396, y: 166)
    let target = CGPoint(x: size.width - CGFloat(appX), y: CGFloat(iconY))
    let heading = atan2(target.y - tail.y, target.x - tail.x)
    let crease = atan2(CGFloat(2 - 22.5), CGFloat(43 - 17))
    context.translateBy(x: tail.x, y: tail.y)
    context.rotate(by: heading - crease)
    context.translateBy(x: -17, y: -22.5)
    func fold(_ color: NSColor, _ points: [(CGFloat, CGFloat)]) {
        context.setFillColor(color.cgColor)
        context.beginPath()
        context.addLines(between: points.map { CGPoint(x: $0.0, y: $0.1) })
        context.closePath()
        context.fillPath()
    }
    fold(teal, [(1,14), (43,2), (30,41), (20,24)])
    fold(.white.withAlphaComponent(0.92), [(20,24), (43,2), (14,21)])
    fold(NSColor(srgbRed: 0.02, green: 0.41, blue: 0.46, alpha: 1), [(14,21), (20,24), (15,33)])
}

for scale in [1, 2] {
    let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width) * scale,
        pixelsHigh: Int(size.height) * scale, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
        isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    bitmap.size = size
    NSGraphicsContext.saveGraphicsState()
    let surface = NSGraphicsContext(bitmapImageRep: bitmap)!
    NSGraphicsContext.current = surface
    NSColor(white: 0.99, alpha: 1).setFill()
    NSRect(origin: .zero, size: size).fill()
    text("anDrop", top: 41, font: .systemFont(ofSize: 24, weight: .bold), color: ink)
    text("\(version)    ·    \(architecture)", top: 70, font: .systemFont(ofSize: 13, weight: .medium),
         color: ink.withAlphaComponent(0.69))
    NSColor(srgbRed: 0.941, green: 0.952, blue: 0.954, alpha: 1).setFill()
    NSBezierPath(roundedRect: NSRect(x: 32, y: size.height - 276, width: size.width - 64, height: 174),
                 xRadius: 22, yRadius: 22).fill()
    flight(surface.cgContext)
    text("Drag anDrop to Applications", top: 313, font: .systemFont(ofSize: 15, weight: .semibold), color: ink)
    text("将 anDrop 拖入「应用程序」文件夹", top: 338, font: .systemFont(ofSize: 13),
         color: ink.withAlphaComponent(0.78))
    NSGraphicsContext.restoreGraphicsState()
    let file = output.appendingPathComponent(scale == 1 ? "install.png" : "install@2x.png")
    try bitmap.representation(using: .png, properties: [:])!.write(to: file)
}
let layout = ["width": Int(size.width), "height": Int(size.height), "iconY": iconY, "appX": appX]
try JSONSerialization.data(withJSONObject: layout).write(to: output.appendingPathComponent("layout.json"))
