import AppKit

// Vector artwork rendered locally at each requested icon resolution.
let folder = URL(fileURLWithPath: CommandLine.arguments[1])
for size in [16,32,128,256,512] {
    for scale in [1,2] {
        let px = size * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:px,pixelsHigh:px,bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
        let ctx = NSGraphicsContext(bitmapImageRep:bitmap)!
        NSGraphicsContext.current = ctx
        ctx.cgContext.scaleBy(x:CGFloat(px)/100,y:CGFloat(px)/100)
        let tile = NSBezierPath(roundedRect:NSRect(x:6,y:6,width:88,height:88),xRadius:21,yRadius:21)
        NSGradient(starting:NSColor(srgbRed:0.035,green:0.27,blue:0.32,alpha:1),ending:NSColor(srgbRed:0.09,green:0.76,blue:0.64,alpha:1))!.draw(in:tile,angle:60)
        NSColor.white.setStroke()
        let check = NSBezierPath()
        check.lineWidth = 9; check.lineCapStyle = .round; check.lineJoinStyle = .round
        check.move(to:NSPoint(x:27,y:50)); check.line(to:NSPoint(x:44,y:33)); check.line(to:NSPoint(x:74,y:66)); check.stroke()
        NSGraphicsContext.current = nil
        let suffix = scale == 2 ? "@2x" : ""
        try bitmap.representation(using:.png,properties:[:])!.write(to:folder.appendingPathComponent("icon_\(size)x\(size)\(suffix).png"))
    }
}
