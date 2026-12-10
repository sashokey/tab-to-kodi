import AppKit
import CoreGraphics

enum IconArtwork {
    static func menuImage() -> NSImage {
        let image = NSImage(size: NSSize(width: 19, height: 19), flipped: false) { bounds in
            guard let context = NSGraphicsContext.current?.cgContext else { return false }
            drawGlyph(in: context, bounds: bounds, color: NSColor.black.cgColor)
            return true
        }
        image.isTemplate = true
        return image
    }

    static func drawGlyph(in context: CGContext, bounds: CGRect, color: CGColor) {
        context.saveGState()
        defer { context.restoreGState() }
        context.translateBy(x: bounds.minX, y: bounds.minY)
        context.scaleBy(x: bounds.width / 100, y: bounds.height / 100)
        context.setStrokeColor(color)
        context.setLineWidth(6)
        context.setLineJoin(.round)
        context.setLineCap(.round)

        context.move(to: CGPoint(x: 18, y: 27))
        context.addLine(to: CGPoint(x: 10, y: 27))
        context.addLine(to: CGPoint(x: 10, y: 78))
        context.addLine(to: CGPoint(x: 73, y: 78))
        context.addLine(to: CGPoint(x: 73, y: 70))
        context.strokePath()

        context.addPath(CGPath(roundedRect: CGRect(x: 26, y: 19, width: 64, height: 44),
                               cornerWidth: 7, cornerHeight: 7, transform: nil))
        context.strokePath()

        context.move(to: CGPoint(x: 44, y: 41))
        context.addLine(to: CGPoint(x: 72, y: 41))
        context.move(to: CGPoint(x: 62, y: 50))
        context.addLine(to: CGPoint(x: 72, y: 41))
        context.addLine(to: CGPoint(x: 62, y: 32))
        context.strokePath()
    }
}
