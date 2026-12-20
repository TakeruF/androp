// SPDX-License-Identifier: GPL-3.0-only
import CoreWLAN
import Foundation

// Only the disposable group created by P2P Lab. Never log the SSID or password.
struct TestGroup: Decodable {
    let ssid: String
    let psk: String
}

func associate() -> Int32 {
    guard let group = try? JSONDecoder().decode(TestGroup.self, from: FileHandle.standardInput.readDataToEndOfFile()),
          group.ssid.wholeMatch(of: /DIRECT-AB-[0-9a-f]{10}/) != nil,
          group.psk.wholeMatch(of: /[a-f0-9]{24}/) != nil,
          let wifi = CWWiFiClient.shared().interface(), wifi.powerOn() else { return 2 }
    let id = Data(group.ssid.utf8)
    do {
        let matches = try wifi.scanForNetworks(withSSID: id)
        guard matches.count == 1, let groupNetwork = matches.first,
              groupNetwork.ssidData == id else {
            print("no_unique_visible_group")
            return 3
        }
        try wifi.associate(to: groupNetwork, password: group.psk)
        print("association_requested")
        return 0
    } catch {
        print("CoreWLAN_error_\((error as NSError).code)")
        return 4
    }
}
exit(associate())
