import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

@main
struct RenderIcon {
    static func main() throws {
        let output = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
        let colorSpace = CGColorSpace(name: CGColorSpace.sRGB)!
        for side in [16, 32, 128, 256, 512] {
            for scale in [1, 2] {
                let pixels = side * scale
                let context = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8,
                                        bytesPerRow: 0, space: colorSpace,
                                        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
                let edge = CGFloat(pixels)
                let rect = CGRect(x: edge * 0.045, y: edge * 0.045, width: edge * 0.91, height: edge * 0.91)
                let shape = CGPath(roundedRect: rect, cornerWidth: edge * 0.20,
                                   cornerHeight: edge * 0.20, transform: nil)
                context.addPath(shape)
                context.clip()
                let colors = [CGColor(gray: 0.12, alpha: 1), CGColor(gray: 0.27, alpha: 1)] as CFArray
                let gradient = CGGradient(colorsSpace: nil, colors: colors, locations: [0, 1])!
                context.drawLinearGradient(gradient, start: CGPoint(x: 0, y: 0),
                                           end: CGPoint(x: edge, y: edge), options: [])
                IconArtwork.drawGlyph(in: context, bounds: rect.insetBy(dx: edge * 0.15, dy: edge * 0.15),
                                      color: CGColor(gray: 0.96, alpha: 1))

                let suffix = scale == 1 ? "" : "@2x"
                let file = output.appendingPathComponent("icon_\(side)x\(side)\(suffix).png")
                let png = CGImageDestinationCreateWithURL(file as CFURL, UTType.png.identifier as CFString, 1, nil)!
                CGImageDestinationAddImage(png, context.makeImage()!, nil)
                guard CGImageDestinationFinalize(png) else { throw CocoaError(.fileWriteUnknown) }
            }
        }
    }
}
