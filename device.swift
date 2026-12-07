// Match the desktop Metal GPU family check in PS6's apple_platform_utils.mm.
import Metal
for device in MTLCopyAllDevices() {
    print("Enumerated: \(device.name), mac1=\(device.supportsFamily(.mac1)), mac2=\(device.supportsFamily(.mac2))")
}
if let device = MTLCreateSystemDefaultDevice() {
    print("Default: \(device.name), mac2=\(device.supportsFamily(.mac2))")
} else {
    print("No default Metal device")
}
