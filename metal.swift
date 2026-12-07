import Metal
let devices = MTLCopyAllDevices()
if devices.isEmpty {
    print("No Metal device exposed. Hardware Metal runtime is unavailable.")
}
for device in devices {
    print("Metal device: \(device.name), registry ID: \(device.registryID)")
}
